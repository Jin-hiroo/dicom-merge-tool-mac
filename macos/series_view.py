"""シリーズ一覧を分かりやすくする (元コードの SeriesPanel はそのまま使う)。

元コードの一覧は「● ⧉ 名前  [Fixed]」の 1 行の文字だけで、読み込み済みかどうかや
役割が記号でしか分からなかった。

- 一覧の上に Fusion 360 のブラウザのような見出しを置く: 「シリーズ」と件数、
  表示の切替 (リスト / サムネイル。選んだ方は次回も使う)、フォルダを足す「+」。
  枠 (グループボックス) の見出しと、一覧の下の情報欄 (大きさ・メモリ) は隠す
  - リスト: 結合結果の下に元のシリーズを入れた木 (series_browser.py)。各行に
    3D の表示を切り替える目、色見本・名前・役割の札、その下にボクセルの大きさとメモリ
  - サムネイル: 読み込んだシリーズを 3D で斜め前から見た絵のカード
    (元コードの QListWidget の描き方だけを替える)
- 未読込の行はダブルクリックで読み込める
- 一覧が空のときは大きな「追加」ボタン (元コードのもの) を出し、「シリーズなし」と案内する
- 名前や状態は省略 (…) せず、入りきらなければ行を折り返して全部見せる

選択・役割・削除は元コードの一覧の行番号のまま扱う (木は元コードの一覧と選択を
同期するだけ) ので、元コードの処理には影響しない。

サムネイルは numpy だけで描く (VTK の描画をスレッドで行うと macOS で落ちうるため)。
ボリュームを間引いて閾値以上のボクセルを画面に投影し、奥行きから陰影を付ける。
計算は QThreadPool で行い、UI を止めない。
"""
from __future__ import annotations

import logging
import math
from collections import OrderedDict

import numpy as np
from PyQt5 import QtCore, QtGui, QtWidgets

log = logging.getLogger("head3Dv1")

MODE_LIST, MODE_THUMBS = "list", "thumbs"
SETTINGS_KEY = "mac/series_view_mode"

THUMB_PX = 160            # 描くサムネイルの最大辺 (ピクセル)
THUMB_SAMPLES = 150       # 間引いたボリュームの最大辺 (ボクセル)。512x512x600 で 0.4 秒ほど
VIEW_YAW_DEG = 30.0       # 正面から患者の右側へ回り込む角度
VIEW_PITCH_DEG = 12.0     # 少し上から見下ろす角度
CACHE_SIZE = 24
THRESHOLD_SETTLE_MS = 500  # HU 閾値のスライダーが止まってから描き直すまで

ROW_HEIGHT = 44           # 名前も状態も 1 行に収まるときの高さ (入らなければ伸ばす)
CARD_MIN_WIDTH = 104
CARD_HEIGHT = 128         # 名前が 1 行のときのカードの高さ
CARD_THUMB_HEIGHT = 85
MAX_LINES = 8             # これを超える長さだけは最後の行を省略する (元コードの名前は 40 字未満)

# 色 (mac_style と同じ)
TEXT = QtGui.QColor("#d6dbe5")
TEXT_MUTED = QtGui.QColor("#8b93a3")
TEXT_FAINT = QtGui.QColor("#6b7383")
CARD_BG = QtGui.QColor("#1e222a")
THUMB_BG = QtGui.QColor("#0e0f12")
HOVER_BG = QtGui.QColor("#242832")
SELECTION = QtGui.QColor("#2f5d8a")
SELECTION_BORDER = QtGui.QColor("#5b9bd5")
BORDER = QtGui.QColor("#2a2d35")

# 札はどれも同じ灰色にし、文字で見分ける。色を付けると、シリーズの表示色
# (色見本・サムネイルの色。3D で実際に描かれる色) と混ざって何の色か分からなくなる
BADGE_BG = QtGui.QColor("#3d4350")
BADGE_FG = QtGui.QColor("#e6eaf0")
# 札の文字。色はどれも BADGE_BG / BADGE_FG
BADGES = {"fixed": "Fixed", "moving": "Moving", "merged": "結合", "preview": "表示中"}


# ---------------------------------------------------------------------------
# サムネイル (numpy で陰影付きの投影図を作る)
# ---------------------------------------------------------------------------
def _view_rotation(yaw_deg: float, pitch_deg: float) -> np.ndarray:
    """患者座標 (LPS) を「画面の右・奥・上」に回す行列。

    回さなければ 3D ビューの「前 (A)」と同じ向き (右 = +x、奥 = +y、上 = +z) になる。
    """
    yaw, pitch = math.radians(yaw_deg), math.radians(pitch_deg)
    rz = np.array([[math.cos(yaw), -math.sin(yaw), 0.0],
                   [math.sin(yaw), math.cos(yaw), 0.0],
                   [0.0, 0.0, 1.0]])
    rx = np.array([[1.0, 0.0, 0.0],
                   [0.0, math.cos(pitch), -math.sin(pitch)],
                   [0.0, math.sin(pitch), math.cos(pitch)]])
    return rx @ rz


def render_shade(array, spacing, direction, threshold: float,
                 size: int = THUMB_PX, samples: int = THUMB_SAMPLES,
                 yaw: float = VIEW_YAW_DEG, pitch: float = VIEW_PITCH_DEG):
    """閾値以上の部分を斜め前から見た陰影 (0..1) と、写っている所の印を返す。

    array は (nz, ny, nx) の HU。写るものが無ければ None。
    """
    nz, ny, nx = array.shape
    step = max(1, math.ceil(max(nz, ny, nx) / samples))
    sub = np.asarray(array[::step, ::step, ::step])
    k, j, i = np.nonzero(sub >= threshold)
    if k.size == 0:
        return None
    ijk = np.stack([i, j, k], axis=1).astype(np.float32) * step
    to_world = np.asarray(direction, float) @ np.diag([float(s) for s in spacing])
    pts = ijk @ (_view_rotation(yaw, pitch) @ to_world).T.astype(np.float32)
    u, depth, v = pts[:, 0].astype(np.float64), pts[:, 1], pts[:, 2].astype(np.float64)

    umin, umax = float(u.min()), float(u.max())
    vmin, vmax = float(v.min()), float(v.max())
    voxel = step * min(float(s) for s in spacing)
    # 1 ピクセルを間引いたボクセルより少し大きくして、点の隙間を穴にしない
    pixel = max((max(umax - umin, vmax - vmin) or 1.0) / (size - 1), voxel * 1.05)
    # 奥行きの傾き (np.gradient) は 2 ピクセル以上ないと取れないので、最小 3 にする
    width = max(int((umax - umin) / pixel) + 1, 3)
    height = max(int((vmax - vmin) / pixel) + 1, 3)
    # 丸めの誤差で範囲の外や隣の行に入らないよう、念のため押さえる
    col = np.clip(((u - umin) / pixel).astype(np.int64), 0, width - 1)
    row = np.clip(((vmax - v) / pixel).astype(np.int64), 0, height - 1)

    zbuf = np.full(height * width, np.inf, dtype=np.float32)
    np.minimum.at(zbuf, row * width + col, depth)
    zbuf = zbuf.reshape(height, width)

    # 投影の小さな抜けを周りの最も手前の値で埋める
    from scipy import ndimage
    holes = ~np.isfinite(zbuf)
    if holes.any():
        filled = ndimage.minimum_filter(zbuf, size=3)
        zbuf = np.where(holes, filled, zbuf)
    mask = np.isfinite(zbuf)
    if not mask.any():
        return None

    near, far = float(zbuf[mask].min()), float(zbuf[mask].max())
    # 間引いたボクセルの段々がそのまま陰影の縞にならないよう、写っている所の
    # 奥行きだけを周りとならす (背景の値は混ぜない)
    weight = ndimage.gaussian_filter(mask.astype(np.float32), 1.0)
    summed = ndimage.gaussian_filter(np.where(mask, zbuf, 0.0).astype(np.float32), 1.0)
    # float32 の丸めで near / far を少しはみ出すと、奥行きが一定の面 (far == near) で
    # 下の陰り (cue) が大きく振れて黒い点になるので、元の範囲に押さえる
    smooth = np.clip(summed / np.maximum(weight, 1e-6), near, far)
    z = np.where(mask, smooth, far + 3 * pixel)
    grow, gcol = np.gradient(z)
    # 面の向き (画面の右・上・手前)。奥行きが右へ増えると面は右を向く
    nxs, nys = gcol / pixel, -grow / pixel
    norm = np.sqrt(nxs * nxs + nys * nys + 1.0)
    light = np.array([-0.45, 0.55, 1.0])
    light /= np.linalg.norm(light)
    lambert = np.clip((nxs * light[0] + nys * light[1] + light[2]) / norm, 0.0, 1.0)
    cue = 1.0 - 0.35 * (z - near) / max(far - near, 1e-6)
    shade = np.clip((0.22 + 0.78 * lambert) * cue, 0.0, 1.0).astype(np.float32)
    return shade, mask


def tint(shade_mask, color) -> QtGui.QImage:
    """陰影に表示色を付けた画像 (背景は透明)。"""
    from scipy import ndimage
    shade, mask = shade_mask
    # 輪郭のギザギザを和らげる: 縁を半透明にし、そのすぐ外は隣の色で塗る
    alpha = np.clip(ndimage.gaussian_filter(mask.astype(np.float32), 0.7) * 2.0 - 0.5, 0.0, 1.0)
    shade = np.where(mask, shade, ndimage.grey_dilation(np.where(mask, shade, 0.0), size=3))
    rgb = np.asarray(color, np.float32).reshape(1, 1, 3)
    lit = shade[..., None]
    # 明るい所はわずかに白へ寄せて光沢を出す
    pixels = rgb * lit + (1.0 - rgb) * np.clip(lit - 0.85, 0.0, 1.0) * 1.2
    out = np.zeros(shade.shape + (4,), np.uint8)
    out[..., :3] = np.clip(pixels * 255.0, 0, 255).astype(np.uint8)
    out[..., 3] = np.round(alpha * 255.0).astype(np.uint8)
    out = np.ascontiguousarray(out)
    h, w = shade.shape
    return QtGui.QImage(out.data, w, h, 4 * w, QtGui.QImage.Format_RGBA8888).copy()


class _JobSignals(QtCore.QObject):
    done = QtCore.pyqtSignal(object, object)        # key, (shade, mask) | None


class _ThumbJob(QtCore.QRunnable):
    def __init__(self, key, volume, threshold, signals):
        super().__init__()
        self.key, self.volume, self.threshold, self.signals = key, volume, threshold, signals

    def run(self):
        try:
            v = self.volume
            result = render_shade(v.array, v.spacing, v.direction, self.threshold)
        except Exception:                               # noqa: BLE001
            log.exception("サムネイルを作れませんでした")
            result = None
        self.signals.done.emit(self.key, result)


class ThumbnailCache(QtCore.QObject):
    """ボリュームごとの陰影を別スレッドで作って覚えておく。"""
    updated = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pool = QtCore.QThreadPool(self)
        self._pool.setMaxThreadCount(1)                 # 重い処理の邪魔をしない
        self._signals = _JobSignals(self)
        self._signals.done.connect(self._on_done)
        self._shades: OrderedDict = OrderedDict()       # key -> (volume, result)
        self._images: OrderedDict = OrderedDict()       # (key, color) -> QImage
        self._pending: dict = {}                        # key -> volume (計算中)

    @staticmethod
    def _key(volume, threshold):
        return (id(volume), int(threshold))

    def image(self, volume, threshold, color) -> QtGui.QImage | None:
        """出来ていれば画像を返す。まだなら作り始めて None を返す。"""
        key = self._key(volume, threshold)
        hit = self._shades.get(key)
        if hit is None or hit[0] is not volume:          # id の使い回しに備える
            if key not in self._pending:
                self._pending[key] = volume
                self._pool.start(_ThumbJob(key, volume, threshold, self._signals))
            return None
        self._shades.move_to_end(key)
        result = hit[1]
        if result is None:
            return QtGui.QImage()                       # 閾値以上の部分が無い
        ikey = (key, tuple(round(float(c), 3) for c in color))
        img = self._images.get(ikey)
        if img is None:
            img = tint(result, color)
            self._images[ikey] = img
            while len(self._images) > CACHE_SIZE * 3:
                self._images.popitem(last=False)
        return img

    def _drop_images(self, key):
        for ikey in [k for k in self._images if k[0] == key]:
            self._images.pop(ikey, None)

    def forget_except(self, volumes):
        """一覧から消えたボリュームの分を捨てる (memmap を掴み続けないように)。

        計算中のものも忘れる。終わって戻ってきても _on_done が捨てる。
        """
        keep = {id(v) for v in volumes if v is not None}
        for key in [k for k, (vol, _) in self._shades.items() if id(vol) not in keep]:
            self._shades.pop(key, None)
        for key in [k for k, vol in self._pending.items() if id(vol) not in keep]:
            self._pending.pop(key, None)
        for ikey in [k for k in self._images if k[0][0] not in keep]:
            self._images.pop(ikey, None)

    def _on_done(self, key, result):
        volume = self._pending.pop(key, None)
        if volume is None:                  # 計算中に一覧から消えた
            return
        # 同じ key (id の使い回し) で前のボリュームの色付き画像が残っていれば捨てる
        self._drop_images(key)
        self._shades[key] = (volume, result)
        self._shades.move_to_end(key)
        while len(self._shades) > CACHE_SIZE:
            old, _ = self._shades.popitem(last=False)
            self._drop_images(old)
        self.updated.emit()

    def wait(self, msecs: int = 30_000) -> bool:
        return self._pool.waitForDone(msecs)


# ---------------------------------------------------------------------------
# 描き方
# ---------------------------------------------------------------------------
def compact_bytes(nbytes) -> str:
    """メモリ量を短く (「750.0 KB」ではなく「750 KB」)。"""
    try:
        from app.core.memory import human
        text = human(int(nbytes))
    except Exception:                                          # noqa: BLE001
        return ""
    return text.replace(".0 ", " ")


def compact_spacing(spacing) -> str:
    """ボクセルの大きさ。等方なら 1 つだけ (「0.5 mm」)、違えば「0.5×0.5×1 mm」。"""
    sp = [float(s) for s in spacing]
    if max(sp) - min(sp) < 1e-3:
        return f"{sp[0]:.3g} mm"
    return "×".join(f"{s:.3g}" for s in sp) + " mm"


def entry_status(entry) -> str:
    """2 行目の説明: ボクセルの大きさとメモリ。一覧の下の情報欄の代わり。

    ボクセル数など詳しい値はツールチップ (元コードの detail()) に出す。
    """
    vol = getattr(entry, "volume", None)
    if vol is not None:
        size = compact_bytes(getattr(vol, "nbytes", 0))
        return compact_spacing(vol.spacing) + (f" · {size}" if size else "")
    info = getattr(entry, "info", None)
    nbytes = getattr(info, "nbytes", None) if info is not None else None
    if nbytes:
        size = compact_bytes(nbytes)
        return f"未読込 · 約 {size}" if size else "未読込"
    return "未読込"


def _small_font(base: QtGui.QFont) -> QtGui.QFont:
    """2 行目や札に使う、ひと回り小さい字。"""
    small = QtGui.QFont(base)
    if base.pointSizeF() > 0:
        small.setPointSizeF(max(base.pointSizeF() - 1.5, 8.0))
    else:
        small.setPixelSize(max(base.pixelSize() - 1, 9))
    return small


def _rounded(painter, rect, radius, fill=None, pen=None):
    painter.setPen(pen if pen is not None else QtCore.Qt.NoPen)
    painter.setBrush(fill if fill is not None else QtCore.Qt.NoBrush)
    painter.drawRoundedRect(QtCore.QRectF(rect), radius, radius)


def wrap_text(text: str, font: QtGui.QFont, width: int, max_lines: int = MAX_LINES) -> list:
    """text を width に収まるように折り返した行のリスト。

    日本語は単語の区切りが無いので、どこでも折り返せるようにする。
    max_lines 行を超えるときだけ、最後の行を省略記号で終える。
    """
    width = max(int(width), 1)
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
    # QTextLayout の位置は UTF-16 の単位なので、その単位で切り出す
    utf16 = text.encode("utf-16-le")

    def piece(start, length=None):
        end = len(utf16) if length is None else 2 * (start + length)
        return utf16[2 * start:end].decode("utf-16-le", errors="replace")

    lines = [piece(a, n).rstrip() for a, n in spans] or [""]
    if len(lines) > max_lines:
        rest = piece(spans[max_lines - 1][0])
        lines = lines[:max_lines - 1] + [QtGui.QFontMetrics(font).elidedText(
            rest, QtCore.Qt.ElideRight, width)]
    return lines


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
    fm = QtGui.QFontMetrics(font)
    rect = QtCore.QRect(x, y, _badge_width(text, font), fm.height() + 2)
    _rounded(painter, rect, rect.height() / 2, fill=BADGE_BG)
    painter.setFont(font)
    painter.setPen(BADGE_FG)
    painter.drawText(rect, QtCore.Qt.AlignCenter, text)
    return rect


class SeriesDelegate(QtWidgets.QStyledItemDelegate):
    def __init__(self, view: "SeriesView"):
        super().__init__(view.list)
        self.view = view

    def sizeHint(self, option, index):                     # noqa: N802
        if self.view.mode == MODE_THUMBS:
            # 全部のカードの名前を測るので、毎回ではなく _update_grid で測った格子を使う
            grid = self.view.list.gridSize()
            return grid if grid.isValid() else self.view.card_size()
        # リスト表示では元コードの一覧は隠れていて、木 (series_browser) が描く
        return QtCore.QSize(self.view.list.viewport().width() or 200, ROW_HEIGHT)

    def paint(self, painter, option, index):
        entry = self.view.entry(index.row())
        if entry is None or self.view.mode != MODE_THUMBS:
            return super().paint(painter, option, index)
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        selected = bool(option.state & QtWidgets.QStyle.State_Selected)
        hover = bool(option.state & QtWidgets.QStyle.State_MouseOver)
        self._paint_card(painter, option.rect, entry, selected, hover)
        painter.restore()

    # -- サムネイル ------------------------------------------------------------
    @staticmethod
    def card_name_font(entry, base: QtGui.QFont) -> QtGui.QFont:
        font = QtGui.QFont(base)
        if entry.volume is not None:
            font.setWeight(QtGui.QFont.DemiBold)
        return font

    @staticmethod
    def card_name_width(card_width: int) -> int:
        # カードの余白 3 + 色見本の左 7 + 色見本 10 + 間 6、右は余白 3 + 6
        return card_width - 3 - 7 - 10 - 6 - 3 - 6

    def _paint_card(self, p, rect, entry, selected, hover):
        r = rect.adjusted(3, 3, -3, -3)
        border = QtGui.QPen(SELECTION_BORDER if selected else BORDER, 2 if selected else 1)
        _rounded(p, r, 7, fill=SELECTION if selected else (HOVER_BG if hover else CARD_BG),
                 pen=border)
        thumb = QtCore.QRect(r.left() + 5, r.top() + 5, r.width() - 10, CARD_THUMB_HEIGHT)
        _rounded(p, thumb, 5, fill=THUMB_BG)

        color = self.view.color(entry)
        base = QtGui.QFont(self.view.list.font())
        small = _small_font(base)

        if entry.volume is None:
            p.setFont(small)
            p.setPen(TEXT_MUTED)
            p.drawText(thumb, QtCore.Qt.AlignCenter, "未読込")
        else:
            img = self.view.thumbnail(entry)
            if img is None:
                p.setFont(small)
                p.setPen(TEXT_FAINT)
                p.drawText(thumb, QtCore.Qt.AlignCenter, "描画中")
            elif img.isNull():
                p.setFont(small)
                p.setPen(TEXT_FAINT)
                p.drawText(thumb, QtCore.Qt.AlignCenter, "なし")
            else:
                area = thumb.adjusted(4, 4, -4, -4)
                scaled = img.size().scaled(area.size(), QtCore.Qt.KeepAspectRatio)
                target = QtCore.QRect(QtCore.QPoint(0, 0), scaled)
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
        name_font = self.card_name_font(entry, base)
        step = QtGui.QFontMetrics(name_font).lineSpacing()
        top = thumb.bottom() + 4 + max(0, (20 - step) // 2)
        sw = QtCore.QRect(r.left() + 7, top + (step - 10) // 2, 10, 10)
        qcolor = QtGui.QColor.fromRgbF(*color)
        if entry.volume is not None:
            _rounded(p, sw, 2, fill=qcolor)
        else:
            _rounded(p, sw.adjusted(1, 1, -1, -1), 2, pen=QtGui.QPen(qcolor, 1.5))
        p.setPen(QtGui.QColor("#ffffff") if selected else (TEXT if entry.volume is not None
                                                            else TEXT_MUTED))
        width = self.card_name_width(rect.width())
        _draw_lines(p, wrap_text(entry.title, name_font, width), name_font,
                    sw.right() + 7, top, width)


# ---------------------------------------------------------------------------
# 一覧への取り付け
# ---------------------------------------------------------------------------
HEADER_QSS = """
QLabel#browserTitle { color:#9aa3b2; font-size:11px; font-weight:700; letter-spacing:1px; }
QLabel#browserCount { color:#6b7383; font-size:11px; }
QToolButton[segment] { padding:2px 7px; }
QToolButton#browserAdd {
    background:transparent; border:1px solid transparent; border-radius:6px; padding:2px 5px; }
QToolButton#browserAdd:hover { background:#242832; border-color:#383d48; }
QToolButton#browserAdd:pressed { background:#1d2028; }
"""


def header_icon(shape: str) -> QtGui.QIcon:
    """見出しのボタンの絵 (list: 横線 / grid: 4 つの四角 / plus: +)。

    押していないときは薄い灰、押したとき (切替がオン) は白。
    """
    icon = QtGui.QIcon()
    states = [("#9aa3b2", QtGui.QIcon.Off), ("#ffffff", QtGui.QIcon.On)]
    if shape == "plus":
        states = [("#c3cad6", QtGui.QIcon.Off)]
    for color, state in states:
        for scale in (1, 2):
            size = 14 * scale
            pix = QtGui.QPixmap(size, size)
            pix.fill(QtCore.Qt.transparent)
            p = QtGui.QPainter(pix)
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.scale(scale, scale)
            pen = QtGui.QPen(QtGui.QColor(color), 1.5, QtCore.Qt.SolidLine,
                             QtCore.Qt.RoundCap)
            p.setPen(pen)
            if shape == "list":
                for y in (3.5, 7, 10.5):
                    p.drawPoint(QtCore.QPointF(2.5, y))
                    p.drawLine(QtCore.QPointF(5, y), QtCore.QPointF(12, y))
            elif shape == "grid":
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor(color))
                for x in (2, 8):
                    for y in (2, 8):
                        p.drawRoundedRect(QtCore.QRectF(x, y, 4.5, 4.5), 1, 1)
            else:
                pen.setWidthF(1.7)
                p.setPen(pen)
                p.drawLine(QtCore.QPointF(7, 2.5), QtCore.QPointF(7, 11.5))
                p.drawLine(QtCore.QPointF(2.5, 7), QtCore.QPointF(11.5, 7))
            p.end()
            pix.setDevicePixelRatio(scale)
            icon.addPixmap(pix, QtGui.QIcon.Normal, state)
    return icon


class SeriesView(QtCore.QObject):
    """SeriesPanel の一覧に、表示の切替・描き方・ダブルクリック読込を足す。"""

    def __init__(self, panel, settings=None, color_fn=None):
        super().__init__(panel)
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
        # 名前が長い行だけ折り返して高くするので、行の高さはそろえない。
        # wordWrap を入れると、一覧の幅が変わったときに Qt が行の高さを測り直す
        self.list.setUniformItemSizes(False)
        self.list.setWordWrap(True)
        self.list.setSpacing(0)
        self.list.itemDoubleClicked.connect(self._on_double_click)
        self.list.viewport().installEventFilter(self)
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._remove_filter)

        # リスト表示は木 (series_browser.BrowserTree) で見せ、元コードの一覧は隠す。
        # サムネイル表示は今までどおり元コードの一覧をカードで描く
        from series_browser import BrowserTree
        self.tree = BrowserTree(panel, settings=settings, color_fn=self.color,
                                is_previewed=self.is_previewed)
        self.tree.itemDoubleClicked.connect(self._on_tree_double_click)
        self.cache.updated.connect(self.tree.viewport().update)
        layout = panel.layout()
        layout.insertWidget(max(layout.indexOf(self.list), 0) + 1, self.tree, 1)

        self.empty_hint = QtWidgets.QLabel("シリーズなし", self.tree.viewport())
        self.empty_hint.setAlignment(QtCore.Qt.AlignCenter)
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setStyleSheet(
            "color:#6b7383; background:transparent; font-size:11px;")
        self.empty_hint.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.tree.viewport().installEventFilter(self)       # empty_hint を作った後で

        # 見出し (「シリーズ」・件数・表示の切替・追加) を一覧の上に置き、枠の見出しは消す
        self.toggle = self._build_header()
        layout.insertWidget(0, self.toggle)
        if hasattr(panel, "setTitle"):
            panel.setTitle("")
            panel.setProperty("browserHeader", True)
            # 見出しの分の上の余白を詰める (この枠だけ)
            panel.setStyleSheet("QGroupBox[browserHeader=\"true\"] { margin-top:0px; }")
        # 一覧の下の情報欄は、木の 2 行目とツールチップで足りるので隠す
        detail = getattr(panel, "detail", None)
        if isinstance(detail, QtWidgets.QWidget):
            detail.hide()

        # 元コードの refresh() のあとで、木を作り直し、消えた行のサムネイルを捨て、
        # 空の案内を更新する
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
        row.setContentsMargins(4, 0, 0, 2)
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
        group.setExclusive(True)
        for mode, shape, tip, side in (
                (MODE_LIST, "list", "リスト: 結合結果の下に元のシリーズを並べる", "left"),
                (MODE_THUMBS, "grid", "サムネイル: 読み込んだシリーズを 3D の絵で並べる",
                 "right")):
            b = QtWidgets.QToolButton()
            b.setIcon(header_icon(shape))
            b.setIconSize(QtCore.QSize(14, 14))
            b.setToolTip(tip)
            b.setAccessibleName(tip.split(":")[0])
            b.setCheckable(True)
            b.setProperty("segment", side)
            b.clicked.connect(lambda _=False, m=mode: self.set_mode(m))
            group.addButton(b)
            row.addWidget(b)
            self.mode_buttons[mode] = b
        row.addSpacing(6)
        self.add_button = QtWidgets.QToolButton()
        self.add_button.setObjectName("browserAdd")
        self.add_button.setIcon(header_icon("plus"))
        self.add_button.setIconSize(QtCore.QSize(14, 14))
        self.add_button.setToolTip("DICOM フォルダを追加…")
        self.add_button.setAccessibleName("DICOM フォルダを追加")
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
        if mode == MODE_THUMBS:
            lst.setViewMode(QtWidgets.QListView.IconMode)
            lst.setMovement(QtWidgets.QListView.Static)      # 並べ替えはさせない
            lst.setResizeMode(QtWidgets.QListView.Adjust)
            lst.setWrapping(True)
            lst.setAlternatingRowColors(False)
            lst.setTextElideMode(QtCore.Qt.ElideMiddle)
        else:
            lst.setViewMode(QtWidgets.QListView.ListMode)
            lst.setMovement(QtWidgets.QListView.Static)
            lst.setWrapping(False)
            lst.setGridSize(QtCore.QSize())
            lst.setAlternatingRowColors(False)
        thumbs = mode == MODE_THUMBS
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
        # 縦のスクロールバーが出ても列の数が変わらないよう、その幅をいつも空けておく。
        # ちょうどの幅だと QListView は次の行へ折り返すので、さらに少し余らせる
        bar = self.list.verticalScrollBar().sizeHint().width()
        full = self.list.maximumViewportSize().width() or 2 * CARD_MIN_WIDTH
        width = max(full - bar - 4, CARD_MIN_WIDTH)
        cols = max(1, width // CARD_MIN_WIDTH)
        card_width = width // cols
        # 格子のカードは同じ高さなので、いちばん長い名前が折り返して入る高さにそろえる
        base = QtGui.QFont(self.list.font())
        name_width = SeriesDelegate.card_name_width(card_width)
        extra = 0
        for entry in self.panel.entries:
            font = SeriesDelegate.card_name_font(entry, base)
            lines = len(wrap_text(entry.title, font, name_width))
            extra = max(extra, (lines - 1) * QtGui.QFontMetrics(font).lineSpacing())
        return QtCore.QSize(card_width, CARD_HEIGHT + extra)

    def _update_grid(self):
        if self.mode == MODE_THUMBS:
            size = self.card_size()
            if self.list.gridSize() != size:
                self.list.setGridSize(size)

    def eventFilter(self, obj, event):                         # noqa: N802
        # 終了時やガベージコレクションの後片付けの最中にも呼ばれる。そのとき Python 側の
        # 属性が先に消えていたり (getattr で None)、一覧やラベルが先に消えていたり
        # (RuntimeError) する。PyQt はここで例外が漏れるとプロセスを止めるので、
        # 後片付けによるものは黙って飛ばし、それ以外はログに残して続ける
        try:
            if event.type() not in (QtCore.QEvent.Resize, QtCore.QEvent.FontChange):
                return False
            view_list = getattr(self, "list", None)
            tree = getattr(self, "tree", None)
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
    def entry(self, row: int):
        return self.panel.entry(row)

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
        """サムネイルの閾値を HU 閾値に合わせる。

        スライダーを動かしている間は描き直さず、止まってから描き直す。
        """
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
        # 一覧が空のときだけ大きな「追加」ボタンを出す (最初の一歩)。
        # 1 件でもあれば見出しの「+」で足りる
        button = getattr(self.panel, "add_btn", None)
        if isinstance(button, QtWidgets.QWidget):
            button.setVisible(not entries)

    def _on_tree_double_click(self, item, _column=0):
        from series_browser import ROW_ROLE
        row = item.data(0, ROW_ROLE)
        if row is not None and row >= 0:
            self._load_row(int(row))

    def _on_double_click(self, item):
        self._load_row(self.list.row(item))

    def _load_row(self, row: int):
        entry = self.entry(row)
        if entry is not None and entry.volume is None and entry.info is not None \
                and self.panel.load_btn.isEnabled():
            self.panel.load_requested.emit(row)
