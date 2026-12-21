"""ウィンドウの下に置く操作の履歴 (タイムライン)。Fusion 360 の画面下の履歴にならう。

読込・位置合わせ・結合 #n・書き出し (STL / DICOM)・復元の節目を左から順に並べる。
同じ Fixed / Moving を続けて動かしている間の位置合わせは 1 つにまとめる。
位置合わせの印を押すとその値に戻し ([元に戻す] で取り消せる。組が今と違えば戻さない)、
読込・結合の印は一覧でその行を選ぶ。左の 4 つのボタンで最初・前・次・最後の印へ移る。

記録は元コードの完了時の処理 (``_on_load_done`` など) をインスタンスの上で包んで行う。
履歴はセッションのマニフェストの settings に入れ (環境設定の QSettings には入れない)、
そのセッションを復元したときだけ戻る。必要な部品が無ければ何も付けずに None を返す。
"""
from __future__ import annotations

import datetime
import logging
import math
import re
from pathlib import Path

from PyQt5 import QtCore, QtGui, QtWidgets

from mac_style import (ACCENT, BORDER_STRONG, BUTTON_HOVER, CARD, CARD_BORDER, TEXT,
                       TEXT_DISABLED, TEXT_MUTED)

log = logging.getLogger("head3Dv1")

KIND_LOAD, KIND_ALIGN, KIND_MERGE, KIND_EXPORT, KIND_RESTORE = (
    "load", "align", "merge", "export", "restore")
KINDS = (KIND_LOAD, KIND_ALIGN, KIND_MERGE, KIND_EXPORT, KIND_RESTORE)

SETTINGS_KEY = "mac_timeline"          # セッションの settings に足すキー
FORMAT_VERSION = 1
MAX_EVENTS = 300                       # これを超えたら古いものから捨てる
LABEL_CHARS = 10                       # 読込の印に出すシリーズ名の長さ
TRANSFORM_KEYS = ("tx", "ty", "tz", "rx", "ry", "rz")
KIND_COLORS = {KIND_LOAD: "#8fb3d9", KIND_ALIGN: "#5b9bd5", KIND_MERGE: "#e0a458",
               KIND_EXPORT: "#7fd4a0", KIND_RESTORE: "#b9a3d9"}
BAR_HEIGHT = 30                        # 開いているときの高さ
COLLAPSED_HEIGHT = 20                  # 畳んだときの高さ
ICON_PX = 14
COLLAPSED_SETTING = "timeline/collapsed"
STALE_NOTE = "\n(今の Fixed / Moving では戻せません)"

# 行の鍵。今の鍵はブラウザの行の目印 (mac:)。uid: と title: は古いセッションの鍵、
# none: は復元時に行を確かめられなかった古い結合の印 (どの行にも当たらない)
KEY_ROW, KEY_DICOM, KEY_TITLE, KEY_NONE = "mac:", "uid:", "title:", "none:"


# ---------------------------------------------------------------------------
# 履歴の中身 (Qt に依存しない)
# ---------------------------------------------------------------------------
def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def elide(text: str, limit: int = LABEL_CHARS) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def merge_number(title: str, fallback: int) -> int:
    """「結合結果 #3 (3 シリーズ)」から 3 を取り出す。無ければ fallback。"""
    m = re.search(r"#(\d+)", str(title or ""))
    try:
        return int(m.group(1)) if m else int(fallback)
    except ValueError:                     # 桁が多すぎる数字は int にできない
        return int(fallback)


def clean_values(values) -> dict | None:
    """移動・回転の 6 つの値を有限な float の dict にそろえる。足りなければ None。"""
    if not isinstance(values, dict):
        return None
    try:
        vals = {k: float(values[k]) for k in TRANSFORM_KEYS}
    except (KeyError, TypeError, ValueError, OverflowError):   # 10**400 は float にできない
        return None
    return vals if all(math.isfinite(v) for v in vals.values()) else None


def clean_numbers(raw, n: int) -> list | None:
    """長さ n の有限な数の並び (初期配置の 4x4 や回転の中心) にそろえる。"""
    try:
        flat = [float(v) for v in raw]
    except (TypeError, ValueError, OverflowError):
        return None
    if len(flat) != n or not all(math.isfinite(v) for v in flat):
        return None
    return [round(v, 6) for v in flat]


def entry_key(entry) -> str:
    """一覧の行の鍵。表示名は重なり、結合結果の名前は使い回されるので、ブラウザが行ごとに
    付ける消えない目印 (meta の mac_uid、セッションと一緒に残る) を使う。"""
    from series_browser import entry_uid
    return KEY_ROW + entry_uid(entry)


def key_matches(entry, key: str, allow_title: bool = False) -> bool:
    """行 entry が鍵 key の指す行か。古い鍵は DICOM の SeriesInstanceUID なら認め、
    表示名は allow_title (一覧で選ぶだけの読込の印) のときだけ認める。"""
    if entry is None or not key:
        return False
    if key.startswith(KEY_ROW):
        return entry_key(entry) == key
    if key.startswith(KEY_DICOM):
        ref = getattr(entry, "dicom_ref", None)
        uid = ref.get("series_uid") if isinstance(ref, dict) else None
        return bool(uid) and KEY_DICOM + str(uid) == key
    return allow_title and key.startswith(KEY_TITLE) \
        and KEY_TITLE + str(getattr(entry, "title", "")) == key


def same_pair(event: dict, fixed: str, moving: str, fixed_key: str = "",
              moving_key: str = "") -> bool:
    """印の Fixed / Moving が今の組 (鍵) と同じか。鍵を持たない古い印は同じにしない。"""
    if "moving_key" not in event \
            or (event.get("fixed_key", ""), event["moving_key"]) != (fixed_key, moving_key):
        return False
    # 鍵の無い記録どうし (行を持たない呼び出し) は名前で比べる
    return bool(moving_key) or (event.get("fixed"), event.get("moving")) == (fixed, moving)


def describe_values(v: dict) -> str:
    """元コードの RigidTransform.describe と同じ書式。"""
    return (f"移動 ({v['tx']:+.2f}, {v['ty']:+.2f}, {v['tz']:+.2f}) mm\n"
            f"回転 ({v['rx']:+.2f}, {v['ry']:+.2f}, {v['rz']:+.2f})°")


class History:
    """節目の並び (JSON に書ける dict ``{"kind", "time", ...}``) と、いまの位置 current。"""

    def __init__(self):
        self.events: list[dict] = []
        self.current = -1
        self.revision = 0               # 印を足すたびに増える (描き直しの判定用)
        # 前の位置合わせの印へ戻った後、まだ動かしていない (読込・結合の印を押しても消さない)
        self.align_jump = False

    def _append(self, event: dict) -> int:
        event.setdefault("time", _now())
        self.align_jump = False
        self.revision += 1
        self.events.append(event)
        del self.events[:-MAX_EVENTS]
        self.current = len(self.events) - 1
        return self.current

    def add_load(self, title: str, key: str = "") -> int:
        event = {"kind": KIND_LOAD, "title": str(title)}
        if key:
            event["key"] = str(key)
        return self._append(event)

    def record_transform(self, values: dict, fixed: str, moving: str,
                         fixed_key: str = "", moving_key: str = "",
                         base=None, center=None) -> int:
        """Moving を動かした。同じ組を続けて動かしている間は最後の印を書き換える。

        前の位置合わせの印へ戻ってから動かしたとき (戻る前の状態を消さない) と、
        初期配置 (base) が変わったとき (値の意味が変わる) は新しい印にする。
        """
        vals = clean_values(values)
        if vals is None:
            return self.current
        last = self.events[-1] if self.events else None
        base = clean_numbers(base, 16) if base is not None else None
        center = clean_numbers(center, 3) if center is not None else None
        if (last is not None and not self.align_jump and last["kind"] == KIND_ALIGN
                and same_pair(last, fixed, moving, fixed_key, moving_key)
                and last.get("base") == base):
            last["values"] = vals
            if center is not None:
                last["center"] = center
            last["steps"] = int(last.get("steps", 1)) + 1
            last["time"] = _now()
            self.current = len(self.events) - 1
            return self.current
        # 鍵は Fixed が無い (空) ときも書く (空なら「Fixed 無し」の組)
        event = {"kind": KIND_ALIGN, "values": vals, "steps": 1,
                 "fixed": str(fixed), "moving": str(moving),
                 "fixed_key": str(fixed_key), "moving_key": str(moving_key)}
        if base is not None:
            event["base"] = base
        if center is not None:
            event["center"] = center
        return self._append(event)

    def add_merge(self, title: str, fixed: str = "", moving: str = "",
                  values: dict | None = None, note: str = "", key: str = "") -> int:
        """結合した。key は結合結果の行の鍵 (名前は使い回されるので鍵で指す)。"""
        n = sum(1 for e in self.events if e["kind"] == KIND_MERGE) + 1
        event = {"kind": KIND_MERGE, "title": str(title), "number": merge_number(title, n),
                 "fixed": str(fixed), "moving": str(moving), "note": str(note)}
        if key:
            event["key"] = str(key)
        vals = clean_values(values)
        if vals is not None:
            event["values"] = vals
        return self._append(event)

    def add_export(self, fmt: str, path: str, target: str = "") -> int:
        return self._append({"kind": KIND_EXPORT, "format": str(fmt),
                             "path": str(path), "target": str(target)})

    def add_restore(self, saved_at: str = "", folder: str = "") -> int:
        """復元した。復元が続くだけなら (閉じて開き直した) 1 つにまとめる。"""
        last = self.events[-1] if self.events else None
        if last is not None and last["kind"] == KIND_RESTORE:
            last.update(saved_at=str(saved_at), folder=str(folder), time=_now())
            self.current = len(self.events) - 1
            return self.current
        return self._append({"kind": KIND_RESTORE, "saved_at": str(saved_at),
                             "folder": str(folder)})

    def move_to(self, index: int) -> bool:
        if not 0 <= index < len(self.events):
            return False
        self.current = index
        if self.events[index]["kind"] == KIND_ALIGN:
            self.align_jump = index < len(self.events) - 1
        return True

    def clear(self):
        self.events.clear()
        self.current = -1
        self.align_jump = False
        self.revision += 1

    def to_dict(self) -> dict:
        """セッションに書く形 (別スレッドへ渡せるよう複製する)。"""
        events = [{k: type(v)(v) if isinstance(v, (dict, list)) else v for k, v in e.items()}
                  for e in self.events]
        return {"version": FORMAT_VERSION, "current": self.current, "events": events}

    @classmethod
    def from_dict(cls, data) -> "History":
        """セッションから戻す。壊れた項目は捨て、読めるものだけ戻す。"""
        history = cls()
        try:
            version = int(data.get("version", 0)) if isinstance(data, dict) else 0
        except (TypeError, ValueError, OverflowError):   # 1e999 は int にできない
            version = 0
        raw = data.get("events") if version == FORMAT_VERSION else None
        if not isinstance(raw, list):
            return history
        history.events = [e for e in map(_clean_event, raw[-MAX_EVENTS:]) if e is not None]
        last = len(history.events) - 1
        try:
            current = int(data.get("current", last))
        except (TypeError, ValueError, OverflowError):
            current = last
        history.current = min(max(current, 0), last) if history.events else -1
        return history


NUMERIC_FIELDS = ("steps", "number")
LIST_FIELDS = {"base": 16, "center": 3}


def _clean_event(item) -> dict | None:
    """手で編集されたマニフェストでも落ちないよう 1 項目を検める (文字の欄は文字にそろえる)。"""
    if not isinstance(item, dict) or item.get("kind") not in KINDS:
        return None
    event = {str(k): str(v) for k, v in item.items()
             if k not in ("values", *NUMERIC_FIELDS, *LIST_FIELDS)
             and v is not None and not isinstance(v, (dict, list))}
    event["time"] = str(item.get("time", ""))
    for k, n in LIST_FIELDS.items():
        nums = clean_numbers(item[k], n) if k in item else None
        if nums is not None:
            event[k] = nums
    vals = clean_values(item.get("values"))
    if item["kind"] == KIND_ALIGN:
        if vals is None:
            return None
        event["values"] = vals
        try:
            event["steps"] = max(1, int(item.get("steps", 1)))
        except (TypeError, ValueError, OverflowError):
            event["steps"] = 1
    elif vals is not None:
        event["values"] = vals
    if item["kind"] == KIND_MERGE:
        try:
            event["number"] = int(item.get("number", 0))
        except (TypeError, ValueError, OverflowError):
            event["number"] = merge_number(event.get("title", ""), 0)
    return event


def event_label(event: dict) -> str:
    """印の横に出す短い名前。"""
    kind = event["kind"]
    if kind == KIND_LOAD:
        return elide(event.get("title", "読込"))
    if kind == KIND_MERGE:
        return f"結合 #{event.get('number', '')}"
    if kind == KIND_EXPORT:
        return str(event.get("format", "書出し"))
    return "位置合わせ" if kind == KIND_ALIGN else "復元"


def event_tooltip(event: dict) -> str:
    """印のツールチップ (画面に出さない詳しいこと)。"""
    kind, get = event["kind"], event.get
    if kind == KIND_LOAD:
        lines = [f"読込: {get('title', '')}", "クリックで一覧のこのシリーズを選ぶ"]
    elif kind == KIND_ALIGN:
        lines = [f"位置合わせ ({int(get('steps', 1))} 回の操作)", f"Fixed: {get('fixed', '')}",
                 f"Moving: {get('moving', '')}", describe_values(event["values"]),
                 "クリックでこの位置に戻す ([元に戻す] で取り消せる)"]
    elif kind == KIND_MERGE:
        lines = [get("title", "結合")]
        if get("fixed") or get("moving"):
            lines.append(f"Fixed: {get('fixed', '')} / Moving: {get('moving', '')}")
        if isinstance(get("values"), dict):
            lines.append(describe_values(event["values"]))
        lines += [get("note")] if get("note") else []
        lines.append("クリックで一覧のこの結合結果を選ぶ")
    elif kind == KIND_EXPORT:
        path = get("path", "")
        lines = [f"{get('format', '')} を書き出し: {Path(path).name if path else ''}"]
        lines += [f"対象: {event['target']}"] if get("target") else []
        lines += [path] if path else []
    else:
        lines = ["セッションを復元"]
        lines += [f"保存: {event['saved_at']}"] if get("saved_at") else []
        lines += [event["folder"]] if get("folder") else []
    try:
        lines.insert(1, datetime.datetime.fromisoformat(get("time", "")).strftime("%m/%d %H:%M"))
    except (TypeError, ValueError):
        pass
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# アイコン (画像ファイルを持たず、その場で描く)
# ---------------------------------------------------------------------------
def _poly(*points) -> QtGui.QPolygonF:
    return QtGui.QPolygonF([QtCore.QPointF(*p) for p in points])


def _canvas(px: int, scale: float):
    pix = QtGui.QPixmap(px, px)
    pix.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pix)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.scale(scale, scale)
    return pix, p


def _icon_pixmap(kind: str, color: str, px: int = ICON_PX, scale: int = 2) -> QtGui.QPixmap:
    pix, p = _canvas(px * scale, scale * px / 14.0)      # 14x14 の座標で描く
    c = QtGui.QColor(color)
    p.setPen(QtGui.QPen(c, 1.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
    fill = QtGui.QColor(c)
    if kind == KIND_LOAD:                                # 重なった断面 (CT のスライス)
        fill.setAlpha(70)
        p.setBrush(fill)
        for dy in (8.0, 5.0, 2.0):
            p.drawPolygon(_poly((4, dy), (13, dy), (10, dy + 4), (1, dy + 4)))
    elif kind == KIND_ALIGN:                             # 4 方向の矢印 (動かす)
        p.drawLine(QtCore.QPointF(7, 1.5), QtCore.QPointF(7, 12.5))
        p.drawLine(QtCore.QPointF(1.5, 7), QtCore.QPointF(12.5, 7))
        for pts in (((5, 3.5), (7, 1.5), (9, 3.5)), ((5, 10.5), (7, 12.5), (9, 10.5)),
                    ((3.5, 5), (1.5, 7), (3.5, 9)), ((10.5, 5), (12.5, 7), (10.5, 9))):
            p.drawPolyline(_poly(*pts))
    elif kind == KIND_MERGE:                             # 重なった 2 つの丸 (結合)
        fill.setAlpha(80)
        p.setBrush(fill)
        p.drawEllipse(QtCore.QRectF(1, 3, 8, 8))
        p.drawEllipse(QtCore.QRectF(5, 3, 8, 8))
    elif kind == KIND_EXPORT:                            # 箱から出る矢印 (書き出し)
        p.drawPolyline(_poly((5, 4), (2, 4), (2, 12), (10, 12), (10, 9)))
        p.drawLine(QtCore.QPointF(6, 8), QtCore.QPointF(12.5, 1.5))
        p.drawPolyline(_poly((8, 1.5), (12.5, 1.5), (12.5, 6)))
    elif kind == KIND_RESTORE:                           # 戻る矢印付きの円 (復元)
        p.drawArc(QtCore.QRectF(2, 2, 10, 10), 100 * 16, 290 * 16)
        p.drawPolyline(_poly((1.5, 1.5), (5.5, 2.2), (3.6, 5.8)))
        p.drawPolyline(_poly((7, 4.5), (7, 7), (9, 8.2)))
    p.end()
    pix.setDevicePixelRatio(scale)
    return pix


def kind_icon(kind: str, enabled_color: str | None = None) -> QtGui.QIcon:
    """種類のアイコン。押せない状態 (古い印) は灰色で描く。"""
    icon = QtGui.QIcon()
    icon.addPixmap(_icon_pixmap(kind, enabled_color or KIND_COLORS[kind]), QtGui.QIcon.Normal)
    icon.addPixmap(_icon_pixmap(kind, TEXT_DISABLED), QtGui.QIcon.Disabled)
    return icon


NAV_SHAPES = ("first", "prev", "next", "last")
NAV_TIPS = {"first": "最初の印へ", "prev": "前の印へ", "next": "次の印へ", "last": "最後の印へ"}


def nav_icon(shape: str, color: str = TEXT_MUTED) -> QtGui.QIcon:
    """再生ボタン風の三角 (最初・前・次・最後)。"""
    icon = QtGui.QIcon()
    for mode, col in ((QtGui.QIcon.Normal, color), (QtGui.QIcon.Active, TEXT),
                      (QtGui.QIcon.Disabled, TEXT_DISABLED)):
        pix, p = _canvas(24, 2)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(col))
        p.drawPolygon(_poly((9, 2.5), (9, 9.5), (3.5, 6)) if shape in ("first", "prev")
                      else _poly((3, 2.5), (3, 9.5), (8.5, 6)))
        if shape in ("first", "last"):
            p.drawRect(QtCore.QRectF(2 if shape == "first" else 8.6, 2.5, 1.4, 7))
        p.end()
        pix.setDevicePixelRatio(2)
        icon.addPixmap(pix, mode)
    return icon


def chevron_icon(collapsed: bool, color: str = TEXT_MUTED) -> QtGui.QIcon:
    """畳む / 開くの印 (開いているときは下向き、畳んでいるときは上向き)。"""
    pix, p = _canvas(24, 2)
    p.setPen(QtGui.QPen(QtGui.QColor(color), 1.4, QtCore.Qt.SolidLine,
                        QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
    p.drawPolyline(_poly((3, 7.5), (6, 4.5), (9, 7.5)) if collapsed
                   else _poly((3, 4.5), (6, 7.5), (9, 4.5)))
    p.end()
    pix.setDevicePixelRatio(2)
    return QtGui.QIcon(pix)


# ---------------------------------------------------------------------------
# 画面の部品
# ---------------------------------------------------------------------------
BAR_QSS = f"""
QFrame#timelineBar {{ background:{CARD}; border:none; border-top:1px solid {CARD_BORDER}; }}
QFrame#timelineBar QWidget#timelineRow, QFrame#timelineBar QScrollArea,
QFrame#timelineBar QScrollArea > QWidget > QWidget {{ background:transparent; border:none; }}
QFrame#timelineBar QLabel {{ background:transparent; color:{TEXT_MUTED}; font-size:11px; }}
QFrame#timelineBar QLabel#timelineEmpty {{ color:{TEXT_DISABLED}; }}
QFrame#timelineBar QFrame#timelineLink {{ background:{BORDER_STRONG}; border:none; }}
QToolButton[timelineMarker="true"] {{
    background:transparent; border:1px solid transparent; border-radius:5px;
    padding:1px 6px 1px 4px; color:{TEXT}; font-size:11px; }}
QToolButton[timelineMarker="true"]:hover {{ background:{BUTTON_HOVER}; border-color:{BORDER_STRONG}; }}
QToolButton[timelineMarker="true"]:checked {{
    background:#203044; border-color:{ACCENT}; color:#ffffff; }}
QToolButton[timelineMarker="true"][stale="true"] {{ color:{TEXT_DISABLED}; }}
QToolButton[timelineNav="true"] {{
    background:transparent; border:1px solid transparent; border-radius:4px; padding:1px; }}
QToolButton[timelineNav="true"]:hover:enabled {{ background:{BUTTON_HOVER}; border-color:{BORDER_STRONG}; }}
"""


class _HScrollArea(QtWidgets.QScrollArea):
    """縦のホイールでも横に送れるスクロール領域 (スクロールバーは出さない)。"""

    def wheelEvent(self, event):                               # noqa: N802
        bar = self.horizontalScrollBar()
        delta = event.angleDelta()
        step = delta.x() if abs(delta.x()) > abs(delta.y()) else delta.y()
        if bar.maximum() > 0 and step:
            bar.setValue(bar.value() - step)
            event.accept()
            return
        super().wheelEvent(event)


def _tool(icon, tip, nav=False) -> QtWidgets.QToolButton:
    b = QtWidgets.QToolButton()
    b.setIcon(icon)
    b.setIconSize(QtCore.QSize(12, 12))
    b.setToolTip(tip)
    b.setAutoRaise(True)
    b.setFocusPolicy(QtCore.Qt.NoFocus)
    b.setFixedSize(20, 20)
    b.setProperty("timelineNav", nav)
    return b


class _Marker(QtWidgets.QToolButton):
    """印。held は押してから離すまで (外へ動かして沈みが戻っても) 立っている。"""
    held = False
    item = None                                      # いま表している履歴の項目

    def mousePressEvent(self, e):                                # noqa: N802
        self.held = self.held or e.button() == QtCore.Qt.LeftButton
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):                              # noqa: N802
        if e.button() == QtCore.Qt.LeftButton:
            self.held = False
        super().mouseReleaseEvent(e)


class TimelineBar(QtWidgets.QFrame):
    """印の並びを描く帯。中身 (History) と押したときの処理は持ち主が決める。"""

    marker_clicked = QtCore.pyqtSignal(int)          # 印の番号
    clear_requested = QtCore.pyqtSignal()
    collapsed_changed = QtCore.pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("timelineBar")
        self.setStyleSheet(BAR_QSS)
        self.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
        self._buttons: list[QtWidgets.QToolButton] = []
        self._links: list[QtWidgets.QFrame] = []     # 印と印をつなぐ線 (i 番目は印 i+1 の前)
        self._icons: dict = {}                       # (種類, 古い印か) -> QIcon
        self._chevrons = (chevron_icon(False), chevron_icon(True))
        self._collapsed = False
        self._count = 0

        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(6, 0, 6, 0)
        row.setSpacing(2)
        self.toggle = _tool(self._chevrons[0], "履歴を畳む", nav=True)
        self.toggle.clicked.connect(lambda: self.set_collapsed(not self._collapsed))
        row.addWidget(self.toggle)
        self.title = QtWidgets.QLabel("履歴")
        self.title.setToolTip("操作の履歴。印を押すとその時点へ戻る / そのシリーズを選ぶ\n"
                              "右クリックで履歴を消す")
        row.addWidget(self.title)
        row.addSpacing(6)
        self.nav = {shape: _tool(nav_icon(shape), NAV_TIPS[shape], nav=True)
                    for shape in NAV_SHAPES}
        for b in self.nav.values():
            row.addWidget(b)
        row.addSpacing(6)

        self.scroll = _HScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.scroll.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                                  QtWidgets.QSizePolicy.Preferred)
        self.scroll.setMinimumWidth(0)
        self.row_widget = QtWidgets.QWidget()
        self.row_widget.setObjectName("timelineRow")
        self.markers = QtWidgets.QHBoxLayout(self.row_widget)
        self.markers.setContentsMargins(0, 0, 0, 0)
        self.markers.setSpacing(0)
        self.empty = QtWidgets.QLabel("読み込み・位置合わせ・結合・書き出しがここに並ぶ")
        self.empty.setObjectName("timelineEmpty")
        self.markers.addWidget(self.empty)
        self.markers.addStretch(1)
        self.scroll.setWidget(self.row_widget)
        row.addWidget(self.scroll, 1)
        self.count_label = QtWidgets.QLabel("")        # 畳んでいる間だけ、右に件数を出す
        row.addWidget(self.count_label, 1)

        self.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self._apply_collapsed()

    def _context_menu(self, pos):
        menu = QtWidgets.QMenu(self)
        clear = menu.addAction("履歴を消す")
        clear.setEnabled(self._count > 0)
        toggle = menu.addAction("開く" if self._collapsed else "畳む")
        chosen = menu.exec_(self.mapToGlobal(pos))
        if chosen is clear:
            self.clear_requested.emit()
        elif chosen is toggle:
            self.set_collapsed(not self._collapsed)

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    def set_collapsed(self, collapsed: bool):
        collapsed = bool(collapsed)
        if collapsed != self._collapsed:
            self._collapsed = collapsed
            self._apply_collapsed()
            self.collapsed_changed.emit(collapsed)

    def _apply_collapsed(self):
        c = self._collapsed
        for b in self.nav.values():
            b.setVisible(not c)
        self.scroll.setVisible(not c)
        self.count_label.setVisible(c)
        self.toggle.setIcon(self._chevrons[c])
        self.toggle.setToolTip("履歴を開く" if c else "履歴を畳む")
        self.setFixedHeight(COLLAPSED_HEIGHT if c else BAR_HEIGHT)

    def _icon(self, kind: str, stale: bool) -> QtGui.QIcon:
        key = (kind, stale)
        if key not in self._icons:
            self._icons[key] = kind_icon(kind, TEXT_DISABLED if stale else None)
        return self._icons[key]

    def _marker(self, n: int) -> _Marker:
        b = _Marker()
        b.setProperty("timelineMarker", True)
        b.setCheckable(True)
        b.setAutoRaise(True)
        b.setFocusPolicy(QtCore.Qt.NoFocus)
        b.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        b.setIconSize(QtCore.QSize(ICON_PX, ICON_PX))
        b.setFixedHeight(22)
        b.clicked.connect(lambda _=False: self.marker_clicked.emit(n))
        b.look = None
        return b

    @staticmethod
    def _drop(widget):
        if isinstance(widget, _Marker):
            # 削除前に離しても同じ番号の新しい印を選ばない
            widget.clicked.disconnect()
            widget.held = False
        # 消えるまでの間に古い印が描かれないよう、すぐに外してから消す
        widget.hide()
        widget.setParent(None)
        widget.deleteLater()

    def set_events(self, events: list, current: int, stale: set | None = None):
        """印を並べ直す。stale は「今は戻せない」印の番号。

        印の部品は作り直さずに使い回し、変わった所だけ書き換える (履歴が長くても速い)。
        ただし押している印の中身が替わったら、その印だけ作り直して押しを取り消す。
        """
        stale = stale or set()
        n = len(events)
        while len(self._buttons) > n:
            self._drop(self._buttons.pop())
            if len(self._links) > max(0, len(self._buttons) - 1):
                self._drop(self._links.pop())
        for i in range(len(self._buttons), n):
            at = self.markers.count() - 1                # 右の伸びる余白の前に足す
            if i:
                link = QtWidgets.QFrame()
                link.setObjectName("timelineLink")
                link.setFixedSize(10, 1)
                self.markers.insertWidget(at, link, 0, QtCore.Qt.AlignVCenter)
                self._links.append(link)
                at += 1
            self._buttons.append(self._marker(i))
            self.markers.insertWidget(at, self._buttons[-1], 0, QtCore.Qt.AlignVCenter)
        for i, (b, event) in enumerate(zip(self._buttons, events)):
            if b.held and b.item is not event:
                fresh = self._marker(i)
                self.markers.insertWidget(self.markers.indexOf(b), fresh, 0,
                                          QtCore.Qt.AlignVCenter)
                self._drop(b)
                self._buttons[i] = b = fresh
            b.item = event
            kind, old = event["kind"], i in stale
            tip = event_tooltip(event) + (STALE_NOTE if old and kind == KIND_ALIGN else "")
            look = (kind, old, event_label(event))
            if look != b.look:
                if b.look is not None and b.look[:2] != look[:2]:
                    b.setProperty("timelineKind", kind)
                    b.setProperty("stale", old)
                    b.style().unpolish(b)                # スタイルシートの [stale] を読み直す
                    b.style().polish(b)
                else:
                    b.setProperty("timelineKind", kind)
                    b.setProperty("stale", old)
                b.setIcon(self._icon(kind, old))
                b.setText(look[2])
                b.look = look
            if b.toolTip() != tip:
                b.setToolTip(tip)
        self._count = n
        self.empty.setVisible(not events)
        self.count_label.setText(f"{n} 件" if events else "")
        self._show_current(current, reveal_later=True)

    def set_current(self, current: int):
        self._show_current(current)

    def _show_current(self, current: int, reveal_later: bool = False):
        for i, b in enumerate(self._buttons):
            b.setChecked(i == current)
        n = len(self._buttons)
        for shape, on in (("first", current > 0), ("prev", current > 0),
                          ("next", 0 <= current < n - 1), ("last", 0 <= current < n - 1)):
            self.nav[shape].setEnabled(on)
        if 0 <= current < n:
            target = self._buttons[current]
            if reveal_later:
                QtCore.QTimer.singleShot(0, lambda: self._reveal(target))
            else:
                self._reveal(target)

    def _reveal(self, button):
        try:
            self.scroll.ensureWidgetVisible(button, 24, 0)
        except RuntimeError:            # 消えた印
            pass

    def buttons(self) -> list:
        return list(self._buttons)


# ---------------------------------------------------------------------------
# ウィンドウへの取り付け
# ---------------------------------------------------------------------------
def merge_note(info) -> str:
    """結合の印に添える継ぎ目と重なり (結合結果の info / meta から作る)。"""
    if not isinstance(info, dict) or "seam_axis" not in info or "overlap_mm" not in info:
        return ""
    try:
        return f"継ぎ目 {info['seam_axis']} 軸 / 重複 {float(info['overlap_mm']):.1f} mm"
    except (TypeError, ValueError, OverflowError):
        return ""


def _legacy_merge_matches(event: dict, entry) -> bool:
    """行の鍵を持たない古い結合の印が、この結合結果の行のものと言えるか。

    名前は使い回されるので、ブラウザが記録した元の組 (mac_sources) が印の Fixed / Moving と
    同じで、継ぎ目と重なりも同じときだけ認める。記録が無い行は認めない。
    """
    from series_browser import sources_of
    if not getattr(entry, "merged", False) or entry.title != event.get("title", ""):
        return False
    fixed, moving = event.get("fixed", ""), event.get("moving", "")
    return bool(fixed and moving) \
        and [s["title"] for s in sources_of(entry)] == [fixed, moving] \
        and merge_note(getattr(entry, "meta", None)) == event.get("note", "")


def resolve_legacy_merges(history: History, entries) -> None:
    """古いセッションの結合の印に、復元した一覧の行の鍵を付ける (復元のときに 1 回だけ)。

    印から見て当てはまる行が 1 つだけで、その行から見ても当てはまる古い印が 1 つだけの
    ときだけ鍵を付け、ほかは KEY_NONE (戻せない) にする。行は == ではなく同じ物かで比べる
    (SeriesEntry の == はボリュームの配列まで比べて例外になる)。
    """
    legacy = [e for e in history.events if e["kind"] == KIND_MERGE and not e.get("key")]
    rows = [e for e in entries if getattr(e, "merged", False)]
    found = {id(ev): [r for r in rows if _legacy_merge_matches(ev, r)] for ev in legacy}
    for event in legacy:
        rows_for = found[id(event)]
        unique = len(rows_for) == 1 and sum(
            1 for other in legacy if any(r is rows_for[0] for r in found[id(other)])) == 1
        event["key"] = entry_key(rows_for[0]) if unique else KEY_NONE


def _title(entry) -> str:
    return getattr(entry, "title", "") if entry else ""


class Timeline(QtCore.QObject):
    """履歴を記録し、帯に描き、印が押されたら元コードの処理へつなぐ。"""

    # 利用者の操作で履歴を変えた (題名の未保存の印が聞く)。復元では出さない
    session_changed = QtCore.pyqtSignal()

    def __init__(self, window, bar: TimelineBar, settings=None):
        super().__init__(bar)
        self.window = window
        self.bar = bar
        self.history = History()
        self._settings = settings
        self._applying = False          # 自分で変換を戻している最中 (記録しない)
        self._exclude_from_settings = False
        self._export_target = ""        # 書き出しを始めたときの対象
        self._keys = None               # stale_indexes の間だけ、行の鍵を覚えておく

        activate = _guarded(self.activate, "activate")
        bar.marker_clicked.connect(activate)
        bar.clear_requested.connect(_guarded(self.clear, "clear"))
        bar.collapsed_changed.connect(_guarded(self._save_collapsed, "collapsed"))
        bar.nav["first"].clicked.connect(lambda: activate(0))
        bar.nav["prev"].clicked.connect(lambda: activate(self.history.current - 1))
        bar.nav["next"].clicked.connect(lambda: activate(self.history.current + 1))
        bar.nav["last"].clicked.connect(lambda: activate(len(self.history.events) - 1))
        if settings is not None:
            bar.set_collapsed(str(settings.value(COLLAPSED_SETTING, "false")).lower()
                              in ("true", "1"))
        self.refresh()

    # -- 今の状態 -------------------------------------------------------------
    def _roles(self):
        from app.ui.series_panel import ROLE_FIXED, ROLE_MOVING
        panel = self.window.series_panel
        return panel.by_role(ROLE_FIXED), panel.by_role(ROLE_MOVING)

    def _role_titles(self) -> tuple[str, str]:
        fixed, moving = self._roles()
        return _title(fixed), _title(moving)

    def _pair(self) -> tuple[str, str, str, str]:
        """今の (Fixed 名, Moving 名, Fixed 鍵, Moving 鍵)。"""
        fixed, moving = self._roles()
        return (_title(fixed), _title(moving),
                entry_key(fixed) if fixed else "", entry_key(moving) if moving else "")

    def _matches_pair(self, event: dict, roles=None) -> bool:
        """印の Fixed / Moving が今の組の行そのものか (行の鍵で比べる)。"""
        fixed, moving = roles or self._roles()
        if moving is None or self._find_entry("", key=event.get("moving_key", ""))[1] \
                is not moving:
            return False
        if fixed is None:
            return not event.get("fixed_key") and not event.get("fixed")
        return self._find_entry("", key=event.get("fixed_key", ""))[1] is fixed

    def _key_of(self, entry) -> str:
        if self._keys is None:
            return entry_key(entry)
        key = self._keys.get(id(entry))
        if key is None:
            key = self._keys[id(entry)] = entry_key(entry)
        return key

    def _find_entry(self, title: str, merged: bool | None = None, key: str = "",
                    allow_title: bool = False):
        """鍵 key の指す (番号, 行)。鍵が無ければ allow_title のときだけ名前で探す。

        古い鍵 (DICOM の UID、名前) で同じものの行が複数あれば、読み込み済みの行が
        1 つだけのときだけそれを返す。見つからなければ (-1, None)。
        """
        found = []
        row_key = key.startswith(KEY_ROW)
        for i, e in enumerate(self.window.series_panel.entries):
            if merged is not None and bool(e.merged) != merged:
                continue
            if row_key:
                if self._key_of(e) == key:
                    return i, e
            elif key_matches(e, key, allow_title) if key else (allow_title and e.title == title):
                found.append((i, e))
        if len(found) > 1:
            found = [(i, e) for i, e in found if getattr(e, "volume", None) is not None]
        return found[0] if len(found) == 1 else (-1, None)

    def _find_event_entry(self, event: dict):
        """印 (読込・結合) の指す行。結合の印は行の鍵でしか探さない。"""
        if event["kind"] == KIND_MERGE:
            return self._find_entry("", merged=True, key=event.get("key", ""))
        return self._find_entry(event.get("title", ""), key=event.get("key", ""),
                                allow_title=True)

    def _busy(self) -> bool:
        return bool(getattr(getattr(self.window, "runner", None), "busy", False))

    def stale_indexes(self) -> set:
        """今は押しても何もできない印。"""
        roles = self._roles()
        self._keys = {}
        try:
            return {i for i, e in enumerate(self.history.events)
                    if (e["kind"] == KIND_ALIGN and not self._matches_pair(e, roles))
                    or (e["kind"] in (KIND_MERGE, KIND_LOAD)
                        and self._find_event_entry(e)[1] is None)}
        finally:
            self._keys = None

    def refresh(self):
        self.bar.set_events(self.history.events, self.history.current, self.stale_indexes())

    def refresh_soon(self):
        """一覧の変更が済んでから印の状態を描き直す。"""
        QtCore.QTimer.singleShot(0, _guarded(self.refresh, "refresh"))

    # -- 記録 -----------------------------------------------------------------
    def _added(self):
        self.refresh()
        self.session_changed.emit()

    def on_series_loaded(self, title: str, key: str = ""):
        self.history.add_load(title, key)
        self._added()

    def on_transform_changed(self):
        if self._applying or _gizmo_live(self.window):
            return                          # 移動ハンドルのドラッグ途中 (離したときに 1 回記録する)
        fixed, moving, fk, mk = self._pair()
        if not moving:
            return
        before = (self.history.revision, self.history.current)
        t = self.window.align_panel.transform
        self.history.record_transform(t.values(), fixed, moving, fk, mk,
                                      base=_flat(getattr(t, "base", None)),
                                      center=_flat(getattr(t, "center", None)))
        self.session_changed.emit()
        if (self.history.revision, self.history.current) != before:
            self.refresh()
        elif self.bar.buttons():           # 最後の印を書き換えただけ: ツールチップだけ直す
            self.bar.buttons()[-1].setToolTip(event_tooltip(self.history.events[-1]))

    def on_merged(self, title: str, fixed: str, moving: str, values: dict, note: str,
                  key: str = ""):
        self.history.add_merge(title, fixed, moving, values, note, key=key)
        self._added()

    def on_exported(self, fmt: str, path: str, target: str):
        self.history.add_export(fmt, path, target)
        self._added()

    def on_session_loaded(self, data: dict):
        """復元した。保存されていた履歴に入れ替える (利用者の変更ではないので知らせない)。"""
        history = History.from_dict((data.get("settings") or {}).get(SETTINGS_KEY))
        try:
            resolve_legacy_merges(history, self.window.series_panel.entries)
        except Exception:                              # noqa: BLE001
            # 確かめられない古い結合の印は「戻せない」にして、復元そのものは続ける
            log.exception("timeline: could not match old merge markers")
            for event in history.events:
                if event["kind"] == KIND_MERGE and not event.get("key"):
                    event["key"] = KEY_NONE
        self.history = history
        self.history.add_restore(data.get("saved_at", ""), data.get("folder", ""))
        self.refresh()

    def clear(self):
        had_events = bool(self.history.events)
        self.history.clear()
        self.refresh()
        if had_events:
            self.session_changed.emit()

    def to_settings(self) -> dict | None:
        if self._exclude_from_settings or not self.history.events:
            return None
        return self.history.to_dict()

    def _save_collapsed(self, collapsed: bool):
        if self._settings is not None:
            self._settings.setValue(COLLAPSED_SETTING, bool(collapsed))

    # -- 印を押したとき ---------------------------------------------------------
    def activate(self, index: int):
        if not self.history.move_to(index):
            return
        event = self.history.events[index]
        message = ""
        if event["kind"] == KIND_ALIGN:
            message = self._restore_transform(event)
        elif event["kind"] in (KIND_MERGE, KIND_LOAD):
            message = self._select(event)
        self.bar.set_current(self.history.current)
        if message and hasattr(self.window, "statusBar"):
            self.window.statusBar().showMessage(message, 5000)

    def _restore_transform(self, event: dict) -> str:
        if not self._matches_pair(event):
            return "この位置合わせは別の Fixed / Moving の組のものなので戻せません"
        if self._busy():
            return "処理中のため戻せません"
        if getattr(self.window, "preview_mode", False):
            return "プレビュー中は戻せません。[位置合わせ] タブに切り替えてください"
        panel = self.window.align_panel
        target = clean_values(event.get("values"))
        if target is None:
            return ""
        t = panel.transform
        base_now = clean_numbers(_flat(getattr(t, "base", None)) or [], 16)
        if event.get("base") is not None and base_now is not None \
                and not _close(event["base"], base_now):
            return "初期配置が変わったため、この位置合わせには戻せません"
        center_now = _flat(getattr(t, "center", None))
        if event.get("center") is not None and center_now is not None:
            target = clean_values(adjust_for_center(target, event["center"], center_now))
            if target is None:             # 中心が極端で、合わせ直した値が有限にならない
                return "この位置合わせには戻せません"
        if clean_values(t.values()) == target:
            return "この位置合わせの状態です"
        # 元コードのリセットと同じ道筋: 元に戻すの履歴に積んでから値を変え、通知する
        self._applying = True
        try:
            panel.undo_stack.push(t.values())
            t.set_values(**target)
            if hasattr(panel, "_refresh_values"):
                panel._refresh_values()
            if hasattr(panel, "_emit"):
                panel._emit()
            else:
                panel.transform_changed.emit()
        finally:
            self._applying = False
        return "位置合わせをこの時点の値に戻しました ([元に戻す] で取り消せます)"

    def _select(self, event: dict) -> str:
        title = event.get("title", "")
        # 処理中に選び直すと、元コードのプレビューの切り替えが実行中の処理を止めてしまう
        if self._busy():
            return "処理中のため選べません"
        index, entry = self._find_event_entry(event)
        if entry is None:
            return f"一覧に「{title}」が見つかりません"
        lst = getattr(self.window.series_panel, "list", None)
        if hasattr(lst, "setCurrentRow"):
            lst.setCurrentRow(index)
        return f"{title} を選びました"


def _flat(value) -> list | None:
    """numpy の配列やタプルを平らな list にする。読めなければ None。"""
    if value is None:
        return None
    try:
        import numpy as np
        return [float(v) for v in np.asarray(value, float).ravel()]
    except (TypeError, ValueError, OverflowError):
        return None


def _close(a, b, tol: float = 1e-4) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


def adjust_for_center(values: dict, old_center, new_center) -> dict:
    """回転の中心が c から c' に変わっても同じ行列になるよう移動を直す。

    元コードの行列は T(t) * (c - R c) * R なので t' = t + (I - R)(c - c')。
    """
    import numpy as np
    from app.core.transform import RigidTransform
    old, new = np.asarray(old_center, float), np.asarray(new_center, float)
    if old.shape != (3,) or new.shape != (3,):
        return dict(values)
    # 極端な中心では比べるだけでも桁があふれる。有限でない結果は呼ぶ側で断る
    with np.errstate(over="ignore", invalid="ignore"):
        if np.allclose(old, new):
            return dict(values)
        r = RigidTransform(**{k: values[k] for k in ("rx", "ry", "rz")}).rotation()
        t = np.array([values["tx"], values["ty"], values["tz"]], float) + (np.eye(3) - r) @ (old - new)
    return {**values, "tx": float(t[0]), "ty": float(t[1]), "tz": float(t[2])}


def _insert_above_progress(window, bar: QtWidgets.QWidget) -> bool:
    """進捗の行 (window.progress) の上、区切り線があればその上に帯を入れる。"""
    progress = getattr(window, "progress", None)
    parent = progress.parentWidget() if isinstance(progress, QtWidgets.QWidget) else None
    layout = parent.layout() if parent is not None else None
    index = layout.indexOf(progress) if isinstance(layout, QtWidgets.QBoxLayout) else -1
    if index < 0:
        return False
    above = layout.itemAt(index - 1).widget() if index > 0 else None
    if isinstance(above, QtWidgets.QFrame) and above.frameShape() == QtWidgets.QFrame.HLine:
        index -= 1
    layout.insertWidget(index, bar)
    return True


def _guarded(fn, what: str):
    """Qt のシグナルから呼ぶ関数の例外をログに出して止める (PyQt5 はアプリごと落とす)。"""
    def guarded(*args):
        try:
            return fn(*args)
        except Exception:                                      # noqa: BLE001
            log.exception("履歴の帯の処理に失敗しました (%s)", what)
            return None
    return guarded


def _gizmo_live(window) -> bool:
    """移動ハンドルがドラッグ途中の値を流している最中か。"""
    return bool(getattr(getattr(window, "move_gizmo", None), "live_update", False))


def _wrap(window, name: str, after, before=None):
    """window.<name> を包み、元の処理のあとで after(before(*引数) の値, *引数) を呼ぶ。

    元コードは ``self._start(worker, self._on_load_done, …)`` のように呼ぶたびに属性を
    引くので、インスタンスに置いた包みが使われる。
    """
    original = getattr(window, name)

    def wrapped(*args, **kwargs):
        prepared = None
        if before is not None:
            try:
                prepared = before(*args)
            except Exception:                                  # noqa: BLE001
                log.exception("履歴の記録の準備に失敗しました (%s)", name)
        result = original(*args, **kwargs)
        try:
            after(prepared, *args)
        except Exception:                                      # noqa: BLE001
            log.exception("履歴の記録に失敗しました (%s)", name)
        return result

    setattr(window, name, wrapped)


REQUIRED = ("series_panel", "align_panel", "progress", "_on_load_done", "_on_merge_done",
            "_on_export_done", "_on_export_dicom_done", "_on_session_loaded",
            "_collect_settings", "_save_settings")


def install_timeline(window) -> Timeline | None:
    """ウィンドウの下に履歴の帯を付け、元コードの節目を記録する。"""
    missing = [n for n in REQUIRED if not hasattr(window, n)]
    align = getattr(window, "align_panel", None)
    if missing or not hasattr(align, "transform_changed") or not hasattr(align, "undo_stack") \
            or not hasattr(getattr(window, "series_panel", None), "entries"):
        log.warning("ウィンドウの構成が想定と異なるため、履歴の帯を付けません: %s", missing)
        return None
    bar = TimelineBar()
    if not _insert_above_progress(window, bar):
        log.warning("進捗の行が見つからないため、履歴の帯を付けません")
        bar.deleteLater()
        return None
    settings = window._qsettings() if hasattr(window, "_qsettings") else None
    timeline = Timeline(window, bar, settings=settings)

    # 位置合わせ (ユーザーの操作でだけ出るシグナル)。移動ハンドルのドラッグは離したときに 1 回
    align.transform_changed.connect(_guarded(timeline.on_transform_changed, "transform"))
    gizmo = getattr(window, "move_gizmo", None)
    if gizmo is not None and hasattr(gizmo, "commit_listeners"):
        gizmo.commit_listeners.append(_guarded(timeline.on_transform_changed, "gizmo commit"))
    # 一覧が変わったら「戻せる / 戻せない」を描き直す
    for sig in ("roles_changed", "remove_requested"):
        if hasattr(window.series_panel, sig):
            getattr(window.series_panel, sig).connect(lambda *_: timeline.refresh_soon())

    def loaded(_before, volume):
        entry = next((e for e in window.series_panel.entries
                      if volume is not None and e.volume is volume), None)
        if entry is not None:
            timeline.on_series_loaded(entry.title, entry_key(entry))
    _wrap(window, "_on_load_done", loaded)

    # 結合: 元の処理が変換を 0 に戻すので、その前の値と組を覚えておく
    def merged(before, result):
        entry = next((e for e in reversed(window.series_panel.entries) if e.merged), None)
        if result is None or before is None or entry is None:
            return
        info = result.get("info", {}) if isinstance(result, dict) else {}
        fixed, moving, values = before
        timeline.on_merged(entry.title, fixed, moving, values, merge_note(info),
                           key=entry_key(entry))
    _wrap(window, "_on_merge_done", merged, before=lambda *_: (
        *timeline._role_titles(), dict(window.align_panel.transform.values())))

    # 書き出しの対象は終わったときではなく始めたときのもの (途中で表示を切り替えると
    # _export_target が別のシリーズを指す)。元コードは self._start(ExportWorker(…), …) で始める
    def target_title():
        target = window._export_target() if hasattr(window, "_export_target") else None
        return target.title if target is not None else ""

    def started(before, *_args):
        if before is not None:
            timeline._export_target = before
    if hasattr(window, "_start"):
        # 処理中で断られる書き出しは、動いている書き出しの対象を上書きしない
        _wrap(window, "_start", started, before=lambda worker=None, *_a: (
            target_title() if type(worker).__name__ in ("ExportWorker", "ExportDicomWorker")
            and not timeline._busy() else None))

    def take_target():
        title = timeline._export_target or target_title()
        timeline._export_target = ""
        return title

    _wrap(window, "_on_export_done", lambda _b, stats: stats and timeline.on_exported(
        "STL", str(stats.get("path", "")), take_target()))
    _wrap(window, "_on_export_dicom_done", lambda _b, info: info and timeline.on_exported(
        "DICOM", str(info.get("folder", "")), take_target()))
    # 復元: 保存しておいた履歴に入れ替え、復元の印を足す
    _wrap(window, "_on_session_loaded",
          lambda _b, data: data and timeline.on_session_loaded(data))

    # 保存: settings に履歴を足す。環境設定 (QSettings) には入れない
    collect, save_settings = window._collect_settings, window._save_settings

    def collect_with_timeline(*args, **kwargs):
        data = collect(*args, **kwargs)
        extra = timeline.to_settings()
        if extra is not None and isinstance(data, dict):
            data[SETTINGS_KEY] = extra
        return data

    def save_settings_without_timeline(*args, **kwargs):
        timeline._exclude_from_settings = True
        try:
            return save_settings(*args, **kwargs)
        finally:
            timeline._exclude_from_settings = False
    window._collect_settings = collect_with_timeline
    window._save_settings = save_settings_without_timeline

    # 題名の未保存の印に、履歴の変更を知らせる (題名は先に付いている)
    if hasattr(getattr(window, "document_title", None), "watch"):
        window.document_title.watch(timeline.session_changed)
    window.timeline_bar = bar
    return timeline
