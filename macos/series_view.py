"""シリーズ一覧の見出し・表示の切替・サムネイル (元コードの SeriesPanel はそのまま使う)。

リストは結合結果が元を含む木 (series_browser.py)、サムネイルは 3D を斜め前から見た絵のカード。
選択・役割・削除は元コードの行番号のまま扱う。サムネイルは numpy だけで別スレッドで描く
(VTK の描画をスレッドで行うと macOS で落ちうる)。
"""
from __future__ import annotations

import itertools
import logging
import math
import weakref
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait as wait_jobs

import numpy as np
from PyQt5 import QtCore, QtGui, QtWidgets

from mac_style import (BG, BORDER as BORDER_HEX, BORDER_STRONG, BUTTON, HOVER, SELECTION as SELECTED,
                       TEXT as TEXT_HEX, TEXT_MUTED as MUTED, VIEW, make_icon)

log = logging.getLogger("head3Dv1")

MODE_LIST, MODE_THUMBS = "list", "thumbs"
SETTINGS_KEY = "mac/series_view_mode"

THUMB_PX = 160            # 描くサムネイルの最大辺 (ピクセル)
THUMB_SAMPLES = 150       # 間引いたボリュームの最大辺 (ボクセル)
VIEW_YAW_DEG = 30.0       # 正面から患者の右側へ回り込む角度
VIEW_PITCH_DEG = 12.0     # 少し上から見下ろす角度
CACHE_SIZE = 24
THRESHOLD_SETTLE_MS = 500  # HU 閾値のスライダーが止まってから描き直すまで
SLAB = 16                 # 間引いたボリュームを k 方向にこの枚数ずつ扱う (キャッシュに収まる)

ROW_HEIGHT = 44
CARD_MIN_WIDTH = 104
CARD_HEIGHT = 128         # 名前が 1 行のときのカードの高さ
CARD_THUMB_HEIGHT = 85
MAX_LINES = 8             # これを超える長さだけは最後の行を省略する

# 色 (mac_style と同じ系統)
TEXT = QtGui.QColor(TEXT_HEX)
TEXT_MUTED = QtGui.QColor(MUTED)
TEXT_FAINT = QtGui.QColor("#8a8a90")
CARD_BG = QtGui.QColor("#262628")
LIST_BG = QtGui.QColor(BG)         # 一覧の地 (mac_style の QListWidget)
THUMB_BG = QtGui.QColor(VIEW)
HOVER_BG = QtGui.QColor(HOVER)
SELECTION = QtGui.QColor(SELECTED)
SELECTION_BORDER = QtGui.QColor("#8f8f96")
BORDER = QtGui.QColor(BORDER_HEX)
WHITE = QtGui.QColor("#ffffff")

# 札はどれも同じ灰色にし、文字で見分ける (色を付けるとシリーズの表示色と紛らわしい)
BADGE_BG = QtGui.QColor(BORDER_STRONG)
BADGE_FG = QtGui.QColor(TEXT_HEX)
BADGES = {"fixed": "Fixed", "moving": "Moving", "merged": "結合", "preview": "表示中"}


# ---------------------------------------------------------------------------
# サムネイル (numpy で陰影付きの投影図を作る)
# ---------------------------------------------------------------------------
def _view_rotation(yaw_deg: float, pitch_deg: float) -> np.ndarray:
    """患者座標 (LPS) を「画面の右・奥・上」に回す行列 (回さなければ 3D ビューの「前」)。"""
    yaw, pitch = math.radians(yaw_deg), math.radians(pitch_deg)
    rz = np.array([[math.cos(yaw), -math.sin(yaw), 0.0],
                   [math.sin(yaw), math.cos(yaw), 0.0],
                   [0.0, 0.0, 1.0]])
    rx = np.array([[1.0, 0.0, 0.0],
                   [0.0, math.cos(pitch), -math.sin(pitch)],
                   [0.0, math.sin(pitch), math.cos(pitch)]])
    return rx @ rz


def _project(array, step: int, matrix: np.ndarray, threshold: float):
    """間引いたボクセルのうち閾値以上のものを (右, 奥, 上) に写した点 (N x 3, float32)。"""
    sub = array[::step, ::step, ::step]
    ny, nx = np.int32(sub.shape[1]), np.int32(sub.shape[2])
    parts = []
    for k0 in range(0, sub.shape[0], SLAB):
        # 3 次元の nonzero より、1 次元の番号を割って戻す方が速い
        flat = np.flatnonzero(np.asarray(sub[k0:k0 + SLAB]) >= threshold).astype(np.int32)
        if flat.size:
            rest, i = np.divmod(flat, nx)
            k, j = np.divmod(rest, ny)
            ijk = np.empty((flat.size, 3), np.float32)
            ijk[:, 0], ijk[:, 1], ijk[:, 2] = i, j, k + k0
            ijk *= step
            parts.append(ijk @ matrix)
    return np.concatenate(parts) if parts else None


def render_shade(array, spacing, direction, threshold: float,
                 size: int = THUMB_PX, samples: int = THUMB_SAMPLES,
                 yaw: float = VIEW_YAW_DEG, pitch: float = VIEW_PITCH_DEG):
    """閾値以上の部分を斜め前から見た陰影 (0..1) と、写っている所の印を返す。

    array は (nz, ny, nx) の HU。写るものが無ければ None。
    """
    step = max(1, math.ceil(max(array.shape) / samples))
    to_world = np.asarray(direction, float) @ np.diag([float(s) for s in spacing])
    pts = _project(array, step, (_view_rotation(yaw, pitch) @ to_world).T.astype(np.float32),
                   threshold)
    if pts is None:
        return None
    u, depth, v = pts[:, 0].astype(np.float64), pts[:, 1], pts[:, 2].astype(np.float64)

    umin, umax = float(u.min()), float(u.max())
    vmin, vmax = float(v.min()), float(v.max())
    voxel = step * min(float(s) for s in spacing)
    # 1 ピクセルを間引いたボクセルより少し大きくして、点の隙間を穴にしない
    pixel = max((max(umax - umin, vmax - vmin) or 1.0) / (size - 1), voxel * 1.05)
    # 奥行きの傾き (np.gradient) は 2 ピクセル以上ないと取れないので、最小 3 にする
    width = max(int((umax - umin) / pixel) + 1, 3)
    height = max(int((vmax - vmin) / pixel) + 1, 3)
    # u, v はここでしか使わないので、その場で列・行の番号にする (範囲の外には出ない)
    u -= umin
    u /= pixel
    v = np.subtract(vmax, v, out=v)
    v /= pixel
    col = np.clip(u.astype(np.int64), 0, width - 1)
    row = np.clip(v.astype(np.int64), 0, height - 1)

    zbuf = np.full(height * width, np.inf, dtype=np.float32)
    np.minimum.at(zbuf, row * width + col, depth)
    zbuf = zbuf.reshape(height, width)

    # 投影の小さな抜けを周りの最も手前の値で埋める
    from scipy import ndimage
    holes = ~np.isfinite(zbuf)
    if holes.any():
        zbuf = np.where(holes, ndimage.minimum_filter(zbuf, size=3), zbuf)
    mask = np.isfinite(zbuf)
    if not mask.any():
        return None

    near, far = float(zbuf[mask].min()), float(zbuf[mask].max())
    # 間引いたボクセルの段々が縞にならないよう、写っている所の奥行きだけをならす
    weight = ndimage.gaussian_filter(mask.astype(np.float32), 1.0)
    summed = ndimage.gaussian_filter(np.where(mask, zbuf, 0.0).astype(np.float32), 1.0)
    # float32 の丸めで near / far をはみ出すと、奥行きが一定の面で黒い点になる
    smooth = np.clip(summed / np.maximum(weight, 1e-6), near, far)
    z = np.where(mask, smooth, far + 3 * pixel)
    grow, gcol = np.gradient(z)
    nxs, nys = gcol / pixel, -grow / pixel           # 面の向き (画面の右・上・手前)
    norm = np.sqrt(nxs * nxs + nys * nys + 1.0)
    light = np.array([-0.45, 0.55, 1.0])
    light /= np.linalg.norm(light)
    lambert = np.clip((nxs * light[0] + nys * light[1] + light[2]) / norm, 0.0, 1.0)
    cue = 1.0 - 0.35 * (z - near) / max(far - near, 1e-6)
    shade = np.clip((0.22 + 0.78 * lambert) * cue, 0.0, 1.0).astype(np.float32)
    return shade, mask


def tint(shade_mask, color) -> QtGui.QImage:
    """陰影に表示色を付けた画像 (背景は透明。縁は半透明にしてギザギザを和らげる)。"""
    from scipy import ndimage
    shade, mask = shade_mask
    alpha = np.clip(ndimage.gaussian_filter(mask.astype(np.float32), 0.7) * 2.0 - 0.5, 0.0, 1.0)
    shade = np.where(mask, shade, ndimage.grey_dilation(np.where(mask, shade, 0.0), size=3))
    rgb = np.asarray(color, np.float32).reshape(1, 1, 3)
    lit = shade[..., None]
    pixels = rgb * lit + (1.0 - rgb) * np.clip(lit - 0.85, 0.0, 1.0) * 1.2   # 明るい所は白へ
    out = np.zeros(shade.shape + (4,), np.uint8)
    out[..., :3] = np.clip(pixels * 255.0, 0, 255).astype(np.uint8)
    out[..., 3] = np.round(alpha * 255.0).astype(np.uint8)
    out = np.ascontiguousarray(out)
    h, w = shade.shape
    return QtGui.QImage(out.data, w, h, 4 * w, QtGui.QImage.Format_RGBA8888).copy()


class _Relay(QtCore.QObject):
    done = QtCore.pyqtSignal(object, object, object)    # 頼みごとの番号, key, (shade, mask) | None
    stopped = QtCore.pyqtSignal()


# Qt のスレッドプールは持ち主と一緒に消すとき、GIL を握ったまま仕事を待って固まる。
# Python のスレッド 1 本 (重い処理の邪魔をしない) で作り、消えない中継から返す
_POOL = _QUIT_HOOK = None
_RELAY = _Relay()
_TOKENS = itertools.count()


def _executor() -> ThreadPoolExecutor:
    global _POOL, _QUIT_HOOK
    if _POOL is None:
        _POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="thumbnail")
    app = QtCore.QCoreApplication.instance()
    if app is not None and _QUIT_HOOK is not app:
        app.aboutToQuit.connect(_shutdown)          # 終わるときは残りを作らない
        _QUIT_HOOK = app
    return _POOL


def _shutdown():
    """待っている仕事を取り消して止める (いま作っている 1 枚だけは終わるまで動く)。"""
    global _POOL
    pool, _POOL = _POOL, None
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)
        _RELAY.stopped.emit()


def _cancel(jobs):
    for job in list(jobs):
        job.cancel()


def _make_shade(token, key, volume, threshold):
    try:
        result = render_shade(volume.array, volume.spacing, volume.direction, threshold)
    except Exception:                               # noqa: BLE001
        log.exception("サムネイルを作れませんでした")
        result = None
    _RELAY.done.emit(token, key, result)


class ThumbnailCache(QtCore.QObject):
    """ボリュームごとの陰影を別スレッドで作って覚えておく。"""
    updated = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._jobs: set = set()                         # 作りかけ (wait 用)
        _RELAY.done.connect(self._on_relay)             # 消えると Qt が切る
        _RELAY.stopped.connect(self._drop_cancelled)
        # 消えたら待っている分は作らない (destroyed はごみ集めの最中に呼ばれると落ちる)
        weakref.finalize(self, _cancel, self._jobs)
        self._shades: OrderedDict = OrderedDict()       # key -> (volume, result)
        self._images: OrderedDict = OrderedDict()       # (key, color) -> QImage
        self._pending: dict = {}                        # key -> (volume, job, 番号) (計算中)

    def image(self, volume, threshold, color) -> QtGui.QImage | None:
        """出来ていれば画像を返す。まだなら作り始めて None を返す。"""
        key = (id(volume), int(threshold))
        hit = self._shades.get(key)
        if hit is None or hit[0] is not volume:          # id の使い回しに備える
            if key not in self._pending:
                token = next(_TOKENS)                   # 結果をこの頼みごとだけに結び付ける
                job = _executor().submit(_make_shade, token, key, volume, threshold)
                self._pending[key] = (volume, job, token)
                self._jobs.add(job)
                job.add_done_callback(self._jobs.discard)
            return None
        self._shades.move_to_end(key)
        if hit[1] is None:
            return QtGui.QImage()                       # 閾値以上の部分が無い
        ikey = (key, tuple(round(float(c), 3) for c in color))
        img = self._images.get(ikey)
        if img is None:
            img = self._images[ikey] = tint(hit[1], color)
            while len(self._images) > CACHE_SIZE * 3:
                self._images.popitem(last=False)
        return img

    def _drop(self, keep):
        for ikey in [k for k in self._images if not keep(k[0])]:
            del self._images[ikey]

    def forget_except(self, volumes):
        """一覧から消えたボリュームの分を捨てる (memmap を掴み続けないように)。

        計算中のものも忘れる。終わって戻ってきても _on_relay が捨てる。
        """
        keep = {id(v) for v in volumes if v is not None}
        for store in (self._shades, self._pending):
            for key in [k for k, v in store.items() if id(v[0]) not in keep]:
                del store[key]
        self._drop(lambda key: key[0] in keep)

    def _drop_cancelled(self):
        # 取り消した分は完了の通知が来ない。次にまた頼めるようにする
        for key in [k for k, v in self._pending.items() if v[1].cancelled()]:
            del self._pending[key]

    def _on_relay(self, token, key, result):
        # 別の cache の分、計算中に一覧から消えた分、消えたボリュームの id を
        # 使い回した新しいボリュームを頼み直した後に届いた前の分は捨てる
        pending = self._pending.get(key)
        if pending is not None and pending[2] == token:
            self._on_done(key, result)

    def _on_done(self, key, result):
        volume = self._pending.pop(key)[0]
        self._drop(lambda k: k != key)      # id の使い回しで残った前の色付き画像
        self._shades[key] = (volume, result)
        self._shades.move_to_end(key)
        while len(self._shades) > CACHE_SIZE:
            old, _ = self._shades.popitem(last=False)
            self._drop(lambda k, old=old: k != old)
        self.updated.emit()

    def wait(self, msecs: int = 30_000) -> bool:
        return not wait_jobs(list(self._jobs), msecs / 1000).not_done


# ---------------------------------------------------------------------------
# 描き方 (series_browser.py でも使う)
# ---------------------------------------------------------------------------
def compact_bytes(nbytes) -> str:
    """メモリ量を短く (「750.0 KB」ではなく「750 KB」)。"""
    try:
        from app.core.memory import human
        return human(int(nbytes)).replace(".0 ", " ")
    except Exception:                                          # noqa: BLE001
        return ""


def compact_spacing(spacing) -> str:
    """ボクセルの大きさ。等方なら 1 つだけ (「0.5 mm」)、違えば「0.5×0.5×1 mm」。"""
    sp = [float(s) for s in spacing]
    if max(sp) - min(sp) < 1e-3:
        return f"{sp[0]:.3g} mm"
    return "×".join(f"{s:.3g}" for s in sp) + " mm"


def entry_status(entry) -> str:
    """2 行目の説明: ボクセルの大きさとメモリ (詳しい値はツールチップ)。"""
    vol = getattr(entry, "volume", None)
    if vol is not None:
        size = compact_bytes(getattr(vol, "nbytes", 0))
        return compact_spacing(vol.spacing) + (f" · {size}" if size else "")
    nbytes = getattr(getattr(entry, "info", None), "nbytes", None)
    size = compact_bytes(nbytes) if nbytes else ""
    return f"未読込 · 約 {size}" if size else "未読込"


def _small_font(base: QtGui.QFont) -> QtGui.QFont:
    """2 行目や札に使う、ひと回り小さい字。"""
    small = QtGui.QFont(base)
    if base.pointSizeF() > 0:
        small.setPointSizeF(max(base.pointSizeF() - 1.5, 8.0))
    else:
        small.setPixelSize(max(base.pixelSize() - 1, 9))
    return small


def bold_font(base: QtGui.QFont, bold: bool) -> QtGui.QFont:
    font = QtGui.QFont(base)
    if bold:
        font.setWeight(QtGui.QFont.DemiBold)
    return font


def _rounded(painter, rect, radius, fill=None, pen=None):
    painter.setPen(pen if pen is not None else QtCore.Qt.NoPen)
    painter.setBrush(fill if fill is not None else QtCore.Qt.NoBrush)
    painter.drawRoundedRect(QtCore.QRectF(rect), radius, radius)


def font_key(font: QtGui.QFont) -> tuple:
    """字の並びを変えるものを全部含む鍵 (QFont.key() には字間や幅などが入らない)。"""
    return (font.key(), tuple(font.families()), font.family(),
            font.letterSpacingType(), font.letterSpacing(), font.wordSpacing(),
            font.stretch(), font.capitalization(), font.kerning(), font.hintingPreference(),
            font.styleStrategy())


_WRAPPED: dict = {}


def wrap_text(text: str, font: QtGui.QFont, width: int, max_lines: int = MAX_LINES) -> list:
    """text を width に収まるように折り返した行のリスト (日本語はどこでも折り返す)。

    max_lines 行を超えるときだけ、最後の行を省略記号で終える。同じ折り返しは覚えておく
    (一覧を描くたびに全部の行で測ると重い)。
    """
    width = max(int(width), 1)
    key = (text, font_key(font), width, max_lines)
    lines = _WRAPPED.get(key)
    if lines is None:
        if len(_WRAPPED) > 4096:
            _WRAPPED.clear()
        lines = _WRAPPED[key] = _wrap(text, font, width, max_lines)
    return list(lines)


def _wrap(text, font, width, max_lines) -> tuple:
    layout = QtGui.QTextLayout(text, font)
    option = QtGui.QTextOption()
    option.setWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    spans = []
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        spans.append((line.textStart(), line.textLength()))
    layout.endLayout()
    utf16 = text.encode("utf-16-le")        # QTextLayout の位置は UTF-16 の単位

    def piece(start, length=None):
        end = len(utf16) if length is None else 2 * (start + length)
        return utf16[2 * start:end].decode("utf-16-le", errors="replace")

    lines = [piece(a, n).rstrip() for a, n in spans] or [""]
    if len(lines) > max_lines:
        lines = lines[:max_lines - 1] + [QtGui.QFontMetrics(font).elidedText(
            piece(spans[max_lines - 1][0]), QtCore.Qt.ElideRight, width)]
    return tuple(lines)


def _draw_lines(painter, lines, font, x, y, width):
    """1 行ずつ上から描く。最後の行の下端の y を返す。"""
    painter.setFont(font)
    step = QtGui.QFontMetrics(font).lineSpacing()
    for line in lines:
        painter.drawText(QtCore.QRect(x, y, width, step),
                         QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, line)
        y += step
    return y


def _badge_width(text, font) -> int:
    return QtGui.QFontMetrics(font).horizontalAdvance(text) + 10


def _badge(painter, text, x, y, font) -> QtCore.QRect:
    """左上を (x, y) にした札を描き、その矩形を返す。"""
    rect = QtCore.QRect(x, y, _badge_width(text, font), QtGui.QFontMetrics(font).height() + 2)
    _rounded(painter, rect, rect.height() / 2, fill=BADGE_BG)
    painter.setFont(font)
    painter.setPen(BADGE_FG)
    painter.drawText(rect, QtCore.Qt.AlignCenter, text)
    return rect


def _centered_text(p, rect, font, color, text):
    p.setFont(font)
    p.setPen(color)
    p.drawText(rect, QtCore.Qt.AlignCenter, text)


class SeriesDelegate(QtWidgets.QStyledItemDelegate):
    """サムネイルのカード (リスト表示では元コードの一覧は隠れ、木が描く)。"""

    def __init__(self, view: "SeriesView"):
        super().__init__(view.list)
        self.view = view
        self._pixmaps: dict = {}    # 見た目 -> カードの絵

    def sizeHint(self, option, index):                     # noqa: N802
        if self.view.mode == MODE_THUMBS:
            # 全部のカードの名前を測るので、_update_grid で測った格子を使う
            grid = self.view.list.gridSize()
            return grid if grid.isValid() else self.view.card_size()
        return QtCore.QSize(self.view.list.viewport().width() or 200, ROW_HEIGHT)

    def paint(self, painter, option, index):
        view = self.view
        entry = view.panel.entry(index.row())
        if entry is None or view.mode != MODE_THUMBS:
            return super().paint(painter, option, index)
        # カードの絵を覚えておき、見た目が同じならそのまま貼る
        rect = option.rect
        img = view.thumbnail(entry) if entry.volume is not None else None
        dpr = painter.device().devicePixelRatioF()
        flags = (bool(option.state & QtWidgets.QStyle.State_Selected),
                 bool(option.state & QtWidgets.QStyle.State_MouseOver))
        key = (str(entry.title), entry.volume is not None, img is None or img.cacheKey(),
               entry.role if entry.role in BADGES else "", bool(entry.merged),
               view.is_previewed(entry), tuple(view.color(entry)), flags,
               font_key(view.list.font()), rect.width(), rect.height(), dpr)
        pixmap = self._pixmaps.get(key)
        if pixmap is None:
            if len(self._pixmaps) > 120:
                self._pixmaps.clear()
            pixmap = QtGui.QPixmap(QtCore.QSize(round(rect.width() * dpr),
                                                round(rect.height() * dpr)))
            pixmap.setDevicePixelRatio(dpr)
            pixmap.fill(LIST_BG)
            p = QtGui.QPainter(pixmap)
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            self._paint_card(p, QtCore.QRect(0, 0, rect.width(), rect.height()), entry, img,
                             *flags)
            p.end()
            self._pixmaps[key] = pixmap
        painter.drawPixmap(rect.topLeft(), pixmap)

    @staticmethod
    def card_name_width(card_width: int) -> int:
        # カードの余白 3 + 色見本の左 7 + 色見本 10 + 間 6、右は余白 3 + 6
        return card_width - 35

    def _paint_card(self, p, rect, entry, img, selected, hover):
        r = rect.adjusted(3, 3, -3, -3)
        _rounded(p, r, 7, fill=SELECTION if selected else (HOVER_BG if hover else CARD_BG),
                 pen=QtGui.QPen(SELECTION_BORDER if selected else BORDER, 2 if selected else 1))
        thumb = QtCore.QRect(r.left() + 5, r.top() + 5, r.width() - 10, CARD_THUMB_HEIGHT)
        _rounded(p, thumb, 5, fill=THUMB_BG)
        base = QtGui.QFont(self.view.list.font())
        small = _small_font(base)
        loaded = entry.volume is not None
        if not loaded:
            _centered_text(p, thumb, small, TEXT_MUTED, "未読込")
        elif img is None:
            _centered_text(p, thumb, small, TEXT_FAINT, "描画中")
        elif img.isNull():
            _centered_text(p, thumb, small, TEXT_FAINT, "なし")
        else:
            area = thumb.adjusted(4, 4, -4, -4)
            target = QtCore.QRect(QtCore.QPoint(0, 0),
                                  img.size().scaled(area.size(), QtCore.Qt.KeepAspectRatio))
            target.moveCenter(area.center())
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            p.drawImage(target, img)

        if entry.role in BADGES:
            _badge(p, BADGES[entry.role], thumb.left() + 4, thumb.top() + 4, small)
        if entry.merged:
            w = _badge_width(BADGES["merged"], small)
            _badge(p, BADGES["merged"], thumb.right() - 4 - w, thumb.top() + 4, small)
        if self.view.is_previewed(entry):
            _badge(p, BADGES["preview"], thumb.left() + 4,
                   thumb.bottom() - 4 - QtGui.QFontMetrics(small).height() - 2, small)

        # 名前 (色見本付き)。入りきらなければ折り返す
        name_font = bold_font(base, loaded)
        step = QtGui.QFontMetrics(name_font).lineSpacing()
        top = thumb.bottom() + 4 + max(0, (20 - step) // 2)
        sw = QtCore.QRect(r.left() + 7, top + (step - 10) // 2, 10, 10)
        qcolor = QtGui.QColor.fromRgbF(*self.view.color(entry))
        if loaded:
            _rounded(p, sw, 2, fill=qcolor)
        else:
            _rounded(p, sw.adjusted(1, 1, -1, -1), 2, pen=QtGui.QPen(qcolor, 1.5))
        p.setPen(WHITE if selected else (TEXT if loaded else TEXT_MUTED))
        width = self.card_name_width(rect.width())
        _draw_lines(p, wrap_text(entry.title, name_font, width), name_font,
                    sw.right() + 7, top, width)


# ---------------------------------------------------------------------------
# 一覧への取り付け
# ---------------------------------------------------------------------------
HEADER_QSS = """
QLabel#browserTitle { font-size:15px; font-weight:600; }
QLabel#browserCount { color:%(MUTED)s; font-size:13px; }
QToolButton[segment] { padding:2px 7px; }
QToolButton#browserAdd {
    background:transparent; border:1px solid transparent; border-radius:6px; padding:2px 5px; }
QToolButton#browserAdd:hover { background:%(BUTTON)s; }
QToolButton#browserAdd:pressed { background:%(HOVER)s; }
""" % {"MUTED": MUTED, "BUTTON": BUTTON, "HOVER": HOVER}


def header_icon(shape: str) -> QtGui.QIcon:
    """見出しのボタンの絵 (list: 横線 / grid: 4 つの四角 / plus: +)。オンのときは白。"""
    def paint(p, color):
        pen = QtGui.QPen(color, 1.5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap)
        p.setPen(pen)
        if shape == "list":
            for y in (3.5, 7, 10.5):
                p.drawPoint(QtCore.QPointF(2.5, y))
                p.drawLine(QtCore.QPointF(5, y), QtCore.QPointF(12, y))
        elif shape == "grid":
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(color)
            for x in (2, 8):
                for y in (2, 8):
                    p.drawRoundedRect(QtCore.QRectF(x, y, 4.5, 4.5), 1, 1)
        else:
            pen.setWidthF(1.7)
            p.setPen(pen)
            p.drawLine(QtCore.QPointF(7, 2.5), QtCore.QPointF(7, 11.5))
            p.drawLine(QtCore.QPointF(2.5, 7), QtCore.QPointF(11.5, 7))
    normal = QtGui.QIcon.Normal
    states = ([("#d2d2d6", normal, QtGui.QIcon.Off)] if shape == "plus" else
              [(MUTED, normal, QtGui.QIcon.Off), ("#ffffff", normal, QtGui.QIcon.On)])
    return make_icon(14, paint, states)


def _tool_button(icon, tip, name=None) -> QtWidgets.QToolButton:
    b = QtWidgets.QToolButton()
    b.setIcon(icon)
    b.setIconSize(QtCore.QSize(14, 14))
    b.setToolTip(tip)
    b.setAccessibleName(name or tip.split(":")[0])
    return b


class SeriesView(QtCore.QObject):
    """SeriesPanel の一覧に、表示の切替・描き方・ダブルクリック読込を足す。"""

    def __init__(self, panel, settings=None, color_fn=None):
        super().__init__(panel)
        from series_browser import BrowserTree
        self.panel = panel
        self.list: QtWidgets.QListWidget = panel.list
        self._threshold = 250
        self._threshold_fn = None
        self._threshold_timer = QtCore.QTimer(self)
        self._threshold_timer.setSingleShot(True)
        self._threshold_timer.setInterval(THRESHOLD_SETTLE_MS)
        self._threshold_timer.timeout.connect(self._take_threshold)
        self._color_fn = color_fn
        self._settings = settings
        self.mode = MODE_LIST
        self.cache = ThumbnailCache(self)
        self.cache.updated.connect(self.list.viewport().update)

        self.delegate = SeriesDelegate(self)
        self.list.setItemDelegate(self.delegate)
        self.list.setMouseTracking(True)
        self.list.viewport().setAttribute(QtCore.Qt.WA_Hover, True)
        # 名前が長い行だけ高くする。wordWrap を入れると幅が変わったときに高さを測り直す
        self.list.setUniformItemSizes(False)
        self.list.setWordWrap(True)
        self.list.setSpacing(0)
        self.list.setAlternatingRowColors(False)
        self.list.itemDoubleClicked.connect(lambda item: self._load_row(self.list.row(item)))
        self.list.viewport().installEventFilter(self)
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._remove_filter)

        # リスト表示は木で見せ、元コードの一覧は隠す。サムネイル表示は元コードの一覧を使う
        self.tree = BrowserTree(panel, settings=settings, color_fn=self.color,
                                is_previewed=self.is_previewed)
        self.tree.itemDoubleClicked.connect(self._on_tree_double_click)
        self.cache.updated.connect(self.tree.viewport().update)
        layout = panel.layout()
        layout.insertWidget(max(layout.indexOf(self.list), 0) + 1, self.tree, 1)

        self.empty_hint = QtWidgets.QLabel("シリーズがありません。\n＋ から DICOM フォルダを\n追加すると、ここに並びます。",
                                           self.tree.viewport())
        self.empty_hint.setAlignment(QtCore.Qt.AlignCenter)
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setStyleSheet(f"color:{MUTED}; background:transparent;")
        self.empty_hint.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.tree.viewport().installEventFilter(self)       # empty_hint を作った後で

        # 見出しを一覧の上に置き、枠の見出しと一覧の下の情報欄は隠す
        self.toggle = self._build_header()
        layout.insertWidget(0, self.toggle)
        if hasattr(panel, "setTitle"):
            panel.setTitle("")
            panel.setProperty("browserHeader", True)
            panel.setStyleSheet("QGroupBox[browserHeader=\"true\"] { margin-top:0px; }")
        if isinstance(getattr(panel, "detail", None), QtWidgets.QWidget):
            panel.detail.hide()

        # 元コードの refresh() のあとで、木・サムネイル・空の案内を更新する
        original_refresh = panel.refresh

        def refresh():
            original_refresh()
            self._after_refresh()

        panel.refresh = refresh
        saved = settings.value(SETTINGS_KEY, MODE_LIST) if settings is not None else MODE_LIST
        self.set_mode(saved if saved in (MODE_LIST, MODE_THUMBS) else MODE_LIST)
        self._after_refresh()

    # -- 見出し ----------------------------------------------------------------
    def _build_header(self) -> QtWidgets.QWidget:
        box = QtWidgets.QWidget()
        box.setObjectName("browserHeader")
        box.setStyleSheet(HEADER_QSS)
        row = QtWidgets.QHBoxLayout(box)
        row.setContentsMargins(0, 12, 0, 8)
        row.setSpacing(0)
        title = QtWidgets.QLabel("シリーズ")
        title.setObjectName("browserTitle")
        row.addWidget(title)
        row.addSpacing(6)
        self.count_label = QtWidgets.QLabel("")
        self.count_label.setObjectName("browserCount")
        row.addWidget(self.count_label)
        row.addStretch(1)
        self.mode_buttons = {}
        group = QtWidgets.QButtonGroup(box)
        for mode, shape, tip, side in (
                (MODE_LIST, "list", "リスト: 結合結果の下に元のシリーズを並べる", "left"),
                (MODE_THUMBS, "grid", "サムネイル: 読み込んだシリーズを 3D の絵で並べる",
                 "right")):
            b = self.mode_buttons[mode] = _tool_button(header_icon(shape), tip)
            b.setCheckable(True)
            b.setProperty("segment", side)
            b.clicked.connect(lambda _=False, m=mode: self.set_mode(m))
            group.addButton(b)
            row.addWidget(b)
        row.addSpacing(6)
        self.add_button = _tool_button(header_icon("plus"), "DICOM フォルダを追加…",
                                       "DICOM フォルダを追加")
        self.add_button.setObjectName("browserAdd")
        self.add_button.clicked.connect(self._request_add)
        row.addWidget(self.add_button)
        return box

    def _request_add(self):
        # 元コードの「追加」ボタンと同じ道を通す (ボタンに付いた処理もそのまま効く)
        button = getattr(self.panel, "add_btn", None)
        if isinstance(button, QtWidgets.QAbstractButton):
            button.click()
        else:
            self.panel.add_folder_requested.emit()

    def set_mode(self, mode: str):
        self.mode = mode
        self.mode_buttons[mode].setChecked(True)
        lst = self.list
        thumbs = mode == MODE_THUMBS
        lst.setViewMode(QtWidgets.QListView.IconMode if thumbs else QtWidgets.QListView.ListMode)
        lst.setMovement(QtWidgets.QListView.Static)      # 並べ替えはさせない
        lst.setWrapping(thumbs)
        if thumbs:
            lst.setResizeMode(QtWidgets.QListView.Adjust)
            lst.setTextElideMode(QtCore.Qt.ElideMiddle)
        else:
            lst.setGridSize(QtCore.QSize())
        lst.setVisible(thumbs)
        self.tree.setVisible(not thumbs)
        host = (lst if thumbs else self.tree).viewport()
        if self.empty_hint.parent() is not host:
            self.empty_hint.setParent(host)
        self._update_grid()
        if self._settings is not None:
            self._settings.setValue(SETTINGS_KEY, mode)
        lst.doItemsLayout()
        lst.viewport().update()
        self._show_empty_hint()

    def card_size(self) -> QtCore.QSize:
        # 縦のスクロールバーが出ても列の数が変わらないよう、その幅と少しの余りを空けておく
        bar = self.list.verticalScrollBar().sizeHint().width()
        full = self.list.maximumViewportSize().width() or 2 * CARD_MIN_WIDTH
        width = max(full - bar - 4, CARD_MIN_WIDTH)
        card_width = width // max(1, width // CARD_MIN_WIDTH)
        # 格子のカードは同じ高さなので、いちばん長い名前が折り返して入る高さにそろえる
        base = QtGui.QFont(self.list.font())
        name_width = SeriesDelegate.card_name_width(card_width)
        extra = 0
        for entry in self.panel.entries:
            font = bold_font(base, entry.volume is not None)
            lines = len(wrap_text(entry.title, font, name_width))
            extra = max(extra, (lines - 1) * QtGui.QFontMetrics(font).lineSpacing())
        return QtCore.QSize(card_width, CARD_HEIGHT + extra)

    def _update_grid(self):
        if self.mode == MODE_THUMBS:
            size = self.card_size()
            if self.list.gridSize() != size:
                self.list.setGridSize(size)

    def eventFilter(self, obj, event):                         # noqa: N802
        # 終了時や後片付けの最中にも呼ばれ、属性や部品が先に消えていることがある。
        # PyQt はここで例外が漏れるとプロセスを止めるので、ログに残して続ける
        try:
            if event.type() not in (QtCore.QEvent.Resize, QtCore.QEvent.FontChange):
                return False
            view_list, tree = getattr(self, "list", None), getattr(self, "tree", None)
            if view_list is not None and obj is view_list.viewport():
                self._update_grid()
                self._place_empty_hint()
            elif tree is not None and obj is tree.viewport():
                self._place_empty_hint()
        except RuntimeError:
            pass
        except Exception:                                      # noqa: BLE001
            log.exception("シリーズ一覧の大きさの変更を反映できませんでした")
        return False

    def _remove_filter(self):
        try:
            for view in (getattr(self, "list", None), getattr(self, "tree", None)):
                if view is not None:
                    view.viewport().removeEventFilter(self)
        except RuntimeError:
            pass
        except Exception:                                      # noqa: BLE001
            log.exception("シリーズ一覧のイベントフィルタを外せませんでした")

    def _place_empty_hint(self):
        host = self.empty_hint.parentWidget()
        if host is not None:
            self.empty_hint.setGeometry(host.rect().adjusted(12, 12, -12, -12))

    def _show_empty_hint(self):
        self.empty_hint.setVisible(self.list.count() == 0)
        self._place_empty_hint()

    # -- 元コードの一覧から読むもの --------------------------------------------
    def color(self, entry):
        if self._color_fn is not None:
            return self._color_fn(entry)
        from app.ui.series_panel import color_for_key
        return color_for_key(entry, self.panel.display_key(entry))

    def is_previewed(self, entry) -> bool:
        return entry is not None and entry is getattr(self.panel, "_preview_entry", None)

    def thumbnail(self, entry):
        return self.cache.image(entry.volume, self._threshold, self.color(entry))

    def watch_threshold(self, threshold_fn, changed_signal=None):
        """サムネイルの閾値を HU 閾値に合わせる (スライダーが止まってから描き直す)。"""
        self._threshold_fn = threshold_fn
        self._take_threshold()
        if changed_signal is not None:
            changed_signal.connect(lambda *_: self._threshold_timer.start())

    def _take_threshold(self):
        if self._threshold_fn is None:
            return
        value = int(self._threshold_fn())
        if value != self._threshold:
            self._threshold = value
            self.list.viewport().update()

    def _after_refresh(self):
        entries = self.panel.entries
        self.cache.forget_except([e.volume for e in entries])
        self.tree.rebuild()
        self._show_empty_hint()
        self._update_grid()       # 名前が変わるとカードの高さも変わる
        self.count_label.setText(str(len(entries)) if entries else "")
        # 追加は見出しの「+」と、読込の手順の大きなボタンから。一覧の上には重ねて出さない
        button = getattr(self.panel, "add_btn", None)
        if isinstance(button, QtWidgets.QWidget):
            button.hide()

    def _on_tree_double_click(self, item, _column=0):
        from series_browser import ROW_ROLE
        row = item.data(0, ROW_ROLE)
        if row is not None and row >= 0:
            self._load_row(int(row))

    def _load_row(self, row: int):
        entry = self.panel.entry(row)
        if entry is not None and entry.volume is None and entry.info is not None \
                and self.panel.load_btn.isEnabled():
            self.panel.load_requested.emit(row)
