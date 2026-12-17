"""ウィンドウの下に置く操作の履歴 (タイムライン)。Fusion 360 の画面下の履歴にならったもの。

このアプリの作業は「読み込む → 位置合わせ → 結合 → (次の位置合わせ → 結合 …) → 書き出す」
と順に進むので、その節目を左から順に小さなアイコンと短い名前で並べる。

- 読込: シリーズを読み込んだ
- 位置合わせ: Moving を動かした。1 回の調整ごとに増やすと並びが埋まるので、
  同じ Fixed / Moving の組を続けて動かしている間は 1 つにまとめ、最後の値を持つ
- 結合 #n: 結合した
- STL / DICOM: 書き出した (ファイル名はツールチップ)
- 復元: セッションを復元した

印を押したときの動き
- 位置合わせ: その時点の移動・回転に戻す。元コードの位置合わせパネルと同じ道筋
  (元に戻すの履歴に積んでから値を変える) を通すので、[元に戻す] で取り消せる。
  Fixed / Moving の組が今と違う印は戻せない (別のデータに古い値が効いてしまうため)
- 結合・読込: シリーズ一覧でそのシリーズを選ぶ。結合をやり直すことはしない
- 左の再生ボタン風の 4 つで、最初・前・次・最後の印へ順に移れる

記録は元コードのシグナルと完了時の処理 (``_on_load_done`` など) を、ウィンドウの
インスタンスの上で包んで行う。元コードには手を入れない。

履歴はセッションのマニフェスト (session.json) の settings の中に入れて保存する。
元コードの ``_collect_settings`` を包んでキーを 1 つ足すだけなので、明示保存でも
終了時の自動保存でも同じように書かれ、そのセッションを復元したときだけ戻る。
別のセッションの履歴が混ざることはない。起動時の環境設定 (QSettings) には入れない。

元コードの作りが変わって必要な部品が見つからなければ、何も付けずに None を返す。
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

# 印の色 (種類ごと)
KIND_COLORS = {
    KIND_LOAD: "#8fb3d9",
    KIND_ALIGN: "#5b9bd5",
    KIND_MERGE: "#e0a458",
    KIND_EXPORT: "#7fd4a0",
    KIND_RESTORE: "#b9a3d9",
}

BAR_HEIGHT = 30                        # 開いているときの高さ
COLLAPSED_HEIGHT = 20                  # 畳んだときの高さ
ICON_PX = 14
COLLAPSED_SETTING = "timeline/collapsed"


# ---------------------------------------------------------------------------
# 履歴の中身 (Qt に依存しない)
# ---------------------------------------------------------------------------
def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def elide(text: str, limit: int = LABEL_CHARS) -> str:
    """長い名前を末尾を省いて短くする。"""
    text = str(text or "")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def merge_number(title: str, fallback: int) -> int:
    """「結合結果 #3 (3 シリーズ)」から 3 を取り出す。無ければ fallback。"""
    m = re.search(r"#(\d+)", str(title or ""))
    if m:
        try:
            return int(m.group(1))
        except ValueError:                 # 桁が多すぎる数字は int にできない
            pass
    return int(fallback)


def clean_values(values) -> dict | None:
    """移動・回転の 6 つの値を float の dict にそろえる。足りなければ None。"""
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


KEY_ROW = "mac:"          # 行の目印 (ブラウザの mac_uid)。今の鍵はすべてこれ
KEY_DICOM = "uid:"        # 古い鍵: DICOM の SeriesInstanceUID
KEY_TITLE = "title:"      # 古い鍵: 表示名
KEY_NONE = "none:"        # 復元時に行を確かめられなかった古い結合の印 (どの行にも当たらない)


def entry_key(entry) -> str:
    """一覧の行を見分ける鍵。ブラウザが行ごとに付ける消えない目印 (meta の mac_uid) を使う。

    表示名は同じ名前のシリーズがありうるうえ、結合結果の名前 (結合結果 #n) は
    消した後の結合で使い回されるので、名前では行を見分けられない。目印は
    meta に入るのでセッションと一緒に保存・復元される。
    """
    from series_browser import entry_uid
    return KEY_ROW + entry_uid(entry)


def key_matches(entry, key: str, allow_title: bool = False) -> bool:
    """行 entry が鍵 key の指す行か。

    今の鍵 (mac:) は目印で比べる。古いセッションの鍵は、それだけで同じデータと
    言えるものだけ認める: DICOM の SeriesInstanceUID (同じシリーズの読み直し) は認め、
    表示名は allow_title (一覧で選ぶだけの読込の印) のときだけ認める。
    """
    if entry is None or not key:
        return False
    if key.startswith(KEY_ROW):
        return entry_key(entry) == key
    if key.startswith(KEY_DICOM):
        ref = getattr(entry, "dicom_ref", None)
        uid = ref.get("series_uid") if isinstance(ref, dict) else None
        return bool(uid) and KEY_DICOM + str(uid) == key
    if key.startswith(KEY_TITLE) and allow_title:
        return KEY_TITLE + str(getattr(entry, "title", "")) == key
    return False


def same_pair(event: dict, fixed: str, moving: str, fixed_key: str = "",
              moving_key: str = "") -> bool:
    """印の Fixed / Moving が今の組 (鍵) と同じか。続けて動かしているかの判定に使う。

    鍵を持たない古い印は、名前が同じでも同じ組とは言えないので同じにしない。
    """
    if "moving_key" not in event:
        return False
    if (event.get("fixed_key", ""), event["moving_key"]) != (fixed_key, moving_key):
        return False
    if not moving_key:          # 鍵の無い記録どうし (行を持たない呼び出し) は名前で比べる
        return (event.get("fixed"), event.get("moving")) == (fixed, moving)
    return True


def describe_values(values: dict) -> str:
    """ツールチップに出す移動・回転 (元コードの RigidTransform.describe と同じ書式)。"""
    v = values
    return (f"移動 ({v['tx']:+.2f}, {v['ty']:+.2f}, {v['tz']:+.2f}) mm\n"
            f"回転 ({v['rx']:+.2f}, {v['ry']:+.2f}, {v['rz']:+.2f})°")


class History:
    """節目の並びと、いまどこにいるか (current)。

    ``events`` の各要素は JSON にそのまま書ける dict
    ``{"kind", "time", ...種類ごとの値}``。
    """

    def __init__(self):
        self.events: list[dict] = []
        self.current = -1
        self.revision = 0               # 印を足すたびに増える (描き直しの判定用)
        # 前の位置合わせの印へ戻った後、まだ動かしていない。読込や結合の印を押しても
        # (一覧で選んだだけなので) 消さない
        self.align_jump = False

    # -- 追加 ---------------------------------------------------------------
    def _append(self, event: dict) -> int:
        event.setdefault("time", _now())
        self.align_jump = False
        self.revision += 1
        self.events.append(event)
        if len(self.events) > MAX_EVENTS:
            del self.events[:len(self.events) - MAX_EVENTS]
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
        """Moving を動かした。続けて同じ組を動かしている間は最後の印を書き換える。

        「続けて」とは、最後の印が同じ組の位置合わせで、しかも前の位置合わせの
        印へ戻っていないこと。前の位置合わせの印へ戻ってから動かしたときは、
        最後の印を書き換えずに新しい印を足す (戻る前の状態を消さないため)。
        読込や結合の印を押した (一覧で選んだだけ) のは、戻ったことにしない。
        初期配置 (base) が変わったら、同じ組でも新しい印にする (値の意味が変わるため)。
        """
        vals = clean_values(values)
        if vals is None:
            return self.current
        last = self.events[-1] if self.events else None
        base = clean_numbers(base, 16) if base is not None else None
        center = clean_numbers(center, 3) if center is not None else None
        if (last is not None and not self.align_jump
                and last["kind"] == KIND_ALIGN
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
        """結合した。key は結合結果の行の鍵 (entry_key)。名前は使い回されるので鍵で指す。"""
        n = sum(1 for e in self.events if e["kind"] == KIND_MERGE) + 1
        event = {"kind": KIND_MERGE, "title": str(title),
                 "number": merge_number(title, n),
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
        """復元した。復元が続くだけなら (何もせずに閉じて開き直した) 1 つにまとめる。"""
        last = self.events[-1] if self.events else None
        if last is not None and last["kind"] == KIND_RESTORE:
            last.update(saved_at=str(saved_at), folder=str(folder), time=_now())
            self.current = len(self.events) - 1
            return self.current
        return self._append({"kind": KIND_RESTORE, "saved_at": str(saved_at),
                             "folder": str(folder)})

    # -- 移動 ---------------------------------------------------------------
    def move_to(self, index: int) -> bool:
        if 0 <= index < len(self.events):
            self.current = index
            if self.events[index]["kind"] == KIND_ALIGN:
                self.align_jump = index < len(self.events) - 1
            return True
        return False

    def clear(self):
        self.events.clear()
        self.current = -1
        self.align_jump = False
        self.revision += 1

    # -- 保存と復元 ---------------------------------------------------------
    def to_dict(self) -> dict:
        """セッションに書く形。呼び出し側が別スレッドへ渡しても良いよう複製を返す。"""
        events = []
        for e in self.events:
            copy = dict(e)
            for k, v in copy.items():
                if isinstance(v, (dict, list)):
                    copy[k] = type(v)(v)
            events.append(copy)
        return {"version": FORMAT_VERSION, "current": self.current, "events": events}

    @classmethod
    def from_dict(cls, data) -> "History":
        """セッションから戻す。壊れた項目は捨て、読めるものだけ戻す。"""
        history = cls()
        try:
            version = int(data.get("version", 0)) if isinstance(data, dict) else 0
        except (TypeError, ValueError, OverflowError):   # 1e999 は int にできない
            version = 0
        if version != FORMAT_VERSION:
            return history
        raw = data.get("events")
        if not isinstance(raw, list):
            return history
        for item in raw[-MAX_EVENTS:]:
            event = _clean_event(item)
            if event is not None:
                history.events.append(event)
        try:
            current = int(data.get("current", len(history.events) - 1))
        except (TypeError, ValueError, OverflowError):
            current = len(history.events) - 1
        if not history.events:
            history.current = -1
        else:
            history.current = min(max(current, 0), len(history.events) - 1)
        return history


NUMERIC_FIELDS = ("steps", "number")
LIST_FIELDS = {"base": 16, "center": 3}


def _clean_event(item) -> dict | None:
    """手で編集されたマニフェストでも落ちないよう、1 項目を検める。

    文字の欄はすべて文字にそろえ (数が入っていても描くときに落ちないように)、
    数の欄 (steps, number) だけ数として読む。
    """
    if not isinstance(item, dict) or item.get("kind") not in KINDS:
        return None
    event = {str(k): str(v) for k, v in item.items()
             if k not in ("values", *NUMERIC_FIELDS, *LIST_FIELDS)
             and v is not None and not isinstance(v, (dict, list))}
    event["time"] = str(item.get("time", ""))
    for k, n in LIST_FIELDS.items():
        if k in item:
            nums = clean_numbers(item.get(k), n)
            if nums is not None:
                event[k] = nums
    if item["kind"] == KIND_ALIGN:
        vals = clean_values(item.get("values"))
        if vals is None:
            return None
        event["values"] = vals
        try:
            event["steps"] = max(1, int(item.get("steps", 1)))
        except (TypeError, ValueError, OverflowError):
            event["steps"] = 1
    elif "values" in item:
        vals = clean_values(item.get("values"))
        if vals is not None:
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
    if kind == KIND_ALIGN:
        return "位置合わせ"
    if kind == KIND_MERGE:
        return f"結合 #{event.get('number', '')}"
    if kind == KIND_EXPORT:
        return str(event.get("format", "書出し"))
    return "復元"


def _time_text(event: dict) -> str:
    raw = event.get("time", "")
    try:
        return datetime.datetime.fromisoformat(raw).strftime("%m/%d %H:%M")
    except (TypeError, ValueError):
        return ""


def event_tooltip(event: dict) -> str:
    """印のツールチップ。画面に出さない詳しいことはここに書く。"""
    kind = event["kind"]
    lines = []
    if kind == KIND_LOAD:
        lines = [f"読込: {event.get('title', '')}", "クリックで一覧のこのシリーズを選ぶ"]
    elif kind == KIND_ALIGN:
        steps = int(event.get("steps", 1))
        lines = [f"位置合わせ ({steps} 回の操作)",
                 f"Fixed: {event.get('fixed', '')}",
                 f"Moving: {event.get('moving', '')}",
                 describe_values(event["values"]),
                 "クリックでこの位置に戻す ([元に戻す] で取り消せる)"]
    elif kind == KIND_MERGE:
        lines = [event.get("title", "結合")]
        if event.get("fixed") or event.get("moving"):
            lines.append(f"Fixed: {event.get('fixed', '')} / Moving: {event.get('moving', '')}")
        if isinstance(event.get("values"), dict):
            lines.append(describe_values(event["values"]))
        if event.get("note"):
            lines.append(event["note"])
        lines.append("クリックで一覧のこの結合結果を選ぶ")
    elif kind == KIND_EXPORT:
        path = event.get("path", "")
        lines = [f"{event.get('format', '')} を書き出し: {Path(path).name if path else ''}"]
        if event.get("target"):
            lines.append(f"対象: {event['target']}")
        if path:
            lines.append(path)
    else:
        lines = ["セッションを復元"]
        if event.get("saved_at"):
            lines.append(f"保存: {event['saved_at']}")
        if event.get("folder"):
            lines.append(event["folder"])
    when = _time_text(event)
    if when:
        lines.insert(1, when)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# アイコン (画像ファイルを持たず、その場で描く)
# ---------------------------------------------------------------------------
def _icon_pixmap(kind: str, color: str, px: int = ICON_PX, scale: int = 2) -> QtGui.QPixmap:
    pix = QtGui.QPixmap(px * scale, px * scale)
    pix.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pix)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.scale(scale * px / 14.0, scale * px / 14.0)      # 14x14 の座標で描く
    c = QtGui.QColor(color)
    pen = QtGui.QPen(c, 1.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(QtCore.Qt.NoBrush)
    if kind == KIND_LOAD:
        # 重なった断面 (CT のスライス)
        fill = QtGui.QColor(c)
        fill.setAlpha(70)
        for dy in (8.0, 5.0, 2.0):
            poly = QtGui.QPolygonF([QtCore.QPointF(4, dy), QtCore.QPointF(13, dy),
                                    QtCore.QPointF(10, dy + 4), QtCore.QPointF(1, dy + 4)])
            p.setBrush(fill)
            p.drawPolygon(poly)
    elif kind == KIND_ALIGN:
        # 4 方向の矢印 (動かす)
        p.drawLine(QtCore.QPointF(7, 1.5), QtCore.QPointF(7, 12.5))
        p.drawLine(QtCore.QPointF(1.5, 7), QtCore.QPointF(12.5, 7))
        for a, b, d in (((5, 3.5), (7, 1.5), (9, 3.5)), ((5, 10.5), (7, 12.5), (9, 10.5)),
                        ((3.5, 5), (1.5, 7), (3.5, 9)), ((10.5, 5), (12.5, 7), (10.5, 9))):
            p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(*a), QtCore.QPointF(*b),
                                            QtCore.QPointF(*d)]))
    elif kind == KIND_MERGE:
        # 重なった 2 つの丸 (結合)
        fill = QtGui.QColor(c)
        fill.setAlpha(80)
        p.setBrush(fill)
        p.drawEllipse(QtCore.QRectF(1, 3, 8, 8))
        p.drawEllipse(QtCore.QRectF(5, 3, 8, 8))
    elif kind == KIND_EXPORT:
        # 箱から出る矢印 (書き出し)
        p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(5, 4), QtCore.QPointF(2, 4),
                                        QtCore.QPointF(2, 12), QtCore.QPointF(10, 12),
                                        QtCore.QPointF(10, 9)]))
        p.drawLine(QtCore.QPointF(6, 8), QtCore.QPointF(12.5, 1.5))
        p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(8, 1.5), QtCore.QPointF(12.5, 1.5),
                                        QtCore.QPointF(12.5, 6)]))
    elif kind == KIND_RESTORE:
        # 戻る矢印付きの円 (復元)
        p.drawArc(QtCore.QRectF(2, 2, 10, 10), 100 * 16, 290 * 16)
        p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(1.5, 1.5), QtCore.QPointF(5.5, 2.2),
                                        QtCore.QPointF(3.6, 5.8)]))
        p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(7, 4.5), QtCore.QPointF(7, 7),
                                        QtCore.QPointF(9, 8.2)]))
    p.end()
    pix.setDevicePixelRatio(scale)
    return pix


def kind_icon(kind: str, enabled_color: str | None = None) -> QtGui.QIcon:
    """種類のアイコン。押せない状態 (古い印) は灰色で描く。"""
    icon = QtGui.QIcon()
    icon.addPixmap(_icon_pixmap(kind, enabled_color or KIND_COLORS[kind]),
                   QtGui.QIcon.Normal)
    icon.addPixmap(_icon_pixmap(kind, TEXT_DISABLED), QtGui.QIcon.Disabled)
    return icon


NAV_SHAPES = ("first", "prev", "next", "last")


def nav_icon(shape: str, color: str = TEXT_MUTED) -> QtGui.QIcon:
    """再生ボタン風の三角 (最初・前・次・最後)。"""
    icon = QtGui.QIcon()
    for mode, col in ((QtGui.QIcon.Normal, color), (QtGui.QIcon.Active, TEXT),
                      (QtGui.QIcon.Disabled, TEXT_DISABLED)):
        pix = QtGui.QPixmap(24, 24)
        pix.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(pix)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.scale(2, 2)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(col))
        left = shape in ("first", "prev")
        tri = ([QtCore.QPointF(9, 2.5), QtCore.QPointF(9, 9.5), QtCore.QPointF(3.5, 6)]
               if left else
               [QtCore.QPointF(3, 2.5), QtCore.QPointF(3, 9.5), QtCore.QPointF(8.5, 6)])
        p.drawPolygon(QtGui.QPolygonF(tri))
        if shape == "first":
            p.drawRect(QtCore.QRectF(2, 2.5, 1.4, 7))
        elif shape == "last":
            p.drawRect(QtCore.QRectF(8.6, 2.5, 1.4, 7))
        p.end()
        pix.setDevicePixelRatio(2)
        icon.addPixmap(pix, mode)
    return icon


def chevron_icon(collapsed: bool, color: str = TEXT_MUTED) -> QtGui.QIcon:
    """畳む / 開くの印 (開いているときは下向き、畳んでいるときは上向き)。"""
    pix = QtGui.QPixmap(24, 24)
    pix.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pix)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.scale(2, 2)
    p.setPen(QtGui.QPen(QtGui.QColor(color), 1.4, QtCore.Qt.SolidLine,
                        QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
    pts = ([(3, 7.5), (6, 4.5), (9, 7.5)] if collapsed else [(3, 4.5), (6, 7.5), (9, 4.5)])
    p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(*a) for a in pts]))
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
        self._collapsed = False
        self._count = 0

        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(6, 0, 6, 0)
        row.setSpacing(2)

        self.toggle = self._tool(chevron_icon(False), "履歴を畳む")
        self.toggle.setProperty("timelineNav", True)
        self.toggle.clicked.connect(lambda: self.set_collapsed(not self._collapsed))
        row.addWidget(self.toggle)

        self.title = QtWidgets.QLabel("履歴")
        self.title.setToolTip("操作の履歴。印を押すとその時点へ戻る / そのシリーズを選ぶ\n"
                              "右クリックで履歴を消す")
        row.addWidget(self.title)
        row.addSpacing(6)

        self.nav = {}
        tips = {"first": "最初の印へ", "prev": "前の印へ", "next": "次の印へ",
                "last": "最後の印へ"}
        for shape in NAV_SHAPES:
            b = self._tool(nav_icon(shape), tips[shape])
            b.setProperty("timelineNav", True)
            self.nav[shape] = b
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

        # 畳んでいる間だけ、右の空いた所に件数を出す
        self.count_label = QtWidgets.QLabel("")
        row.addWidget(self.count_label, 1)

        self.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self._apply_collapsed()

    # ------------------------------------------------------------------
    def _tool(self, icon, tip) -> QtWidgets.QToolButton:
        b = QtWidgets.QToolButton()
        b.setIcon(icon)
        b.setIconSize(QtCore.QSize(12, 12))
        b.setToolTip(tip)
        b.setAutoRaise(True)
        b.setFocusPolicy(QtCore.Qt.NoFocus)
        b.setFixedSize(20, 20)
        return b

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

    # ------------------------------------------------------------------
    @property
    def collapsed(self) -> bool:
        return self._collapsed

    def set_collapsed(self, collapsed: bool):
        collapsed = bool(collapsed)
        if collapsed == self._collapsed:
            return
        self._collapsed = collapsed
        self._apply_collapsed()
        self.collapsed_changed.emit(collapsed)

    def _apply_collapsed(self):
        c = self._collapsed
        for b in self.nav.values():
            b.setVisible(not c)
        self.scroll.setVisible(not c)
        self.count_label.setVisible(c)
        self.toggle.setIcon(chevron_icon(c))
        self.toggle.setToolTip("履歴を開く" if c else "履歴を畳む")
        self.setFixedHeight(COLLAPSED_HEIGHT if c else BAR_HEIGHT)

    # ------------------------------------------------------------------
    def set_events(self, events: list, current: int, stale: set | None = None):
        """印を作り直す。stale は「今は戻せない」印の番号。"""
        stale = stale or set()
        self._buttons = []
        while self.markers.count():
            item = self.markers.takeAt(0)
            w = item.widget()
            if w is not None and w is not self.empty:
                # 消えるまでの間に古い印が描かれないよう、すぐに外してから消す
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._count = len(events)
        self.empty.setVisible(not events)
        if not events:
            self.markers.addWidget(self.empty)
        for i, event in enumerate(events):
            if i:
                link = QtWidgets.QFrame()
                link.setObjectName("timelineLink")
                link.setFixedSize(10, 1)
                self.markers.addWidget(link, 0, QtCore.Qt.AlignVCenter)
            b = QtWidgets.QToolButton()
            b.setProperty("timelineMarker", True)
            b.setProperty("timelineKind", event["kind"])
            b.setProperty("stale", i in stale)
            b.setCheckable(True)
            b.setChecked(i == current)
            b.setAutoRaise(True)
            b.setFocusPolicy(QtCore.Qt.NoFocus)
            b.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
            b.setIcon(kind_icon(event["kind"],
                                TEXT_DISABLED if i in stale else None))
            b.setIconSize(QtCore.QSize(ICON_PX, ICON_PX))
            b.setText(event_label(event))
            b.setToolTip(event_tooltip(event) + ("\n(今の Fixed / Moving では戻せません)"
                                                 if i in stale and event["kind"] == KIND_ALIGN
                                                 else ""))
            b.setFixedHeight(22)
            b.clicked.connect(lambda _=False, n=i: self.marker_clicked.emit(n))
            self.markers.addWidget(b, 0, QtCore.Qt.AlignVCenter)
            self._buttons.append(b)
        self.markers.addStretch(1)
        self.count_label.setText(f"{len(events)} 件" if events else "")
        self.nav["first"].setEnabled(current > 0)
        self.nav["prev"].setEnabled(current > 0)
        self.nav["next"].setEnabled(0 <= current < len(events) - 1)
        self.nav["last"].setEnabled(0 <= current < len(events) - 1)
        if 0 <= current < len(self._buttons):
            target = self._buttons[current]
            QtCore.QTimer.singleShot(0, lambda: self._reveal(target))

    def set_current(self, current: int):
        for i, b in enumerate(self._buttons):
            b.setChecked(i == current)
        n = len(self._buttons)
        self.nav["first"].setEnabled(current > 0)
        self.nav["prev"].setEnabled(current > 0)
        self.nav["next"].setEnabled(0 <= current < n - 1)
        self.nav["last"].setEnabled(0 <= current < n - 1)
        if 0 <= current < n:
            self._reveal(self._buttons[current])

    def _reveal(self, button):
        try:
            self.scroll.ensureWidgetVisible(button, 24, 0)
        except RuntimeError:            # 作り直しで消えた印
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
    """行の鍵を持たない (古いセッションの) 結合の印が、この結合結果の行のものと言えるか。

    名前 (結合結果 #n) は使い回されるので、名前に加えて、ブラウザが結合結果に
    記録した元の組 (mac_sources の名前) が印の Fixed / Moving と同じで、
    継ぎ目と重なりも同じときだけ認める。元の記録が無い行は確かめられないので認めない。
    """
    from series_browser import sources_of
    if not getattr(entry, "merged", False) or entry.title != event.get("title", ""):
        return False
    fixed, moving = event.get("fixed", ""), event.get("moving", "")
    if not fixed or not moving:
        return False
    if [s["title"] for s in sources_of(entry)] != [fixed, moving]:
        return False
    return merge_note(getattr(entry, "meta", None)) == event.get("note", "")


def resolve_legacy_merges(history: History, entries) -> None:
    """古いセッションの結合の印に、復元した一覧の行の鍵を付ける (復元のときに 1 回だけ)。

    印から見て当てはまる行が 1 つだけで、その行から見ても当てはまる古い印が
    1 つだけのときにその鍵を付ける。それ以外は KEY_NONE にして「戻せない」にする。
    同じ記録の結合結果が 2 つあって片方が消されていると、どちらの印が残った行の
    ものか分からないので、どちらにも付けない。後で同じ名前の結合結果ができても、
    古い印はそれを指さない。
    """
    legacy = [e for e in history.events if e["kind"] == KIND_MERGE and not e.get("key")]
    rows = [e for e in entries if getattr(e, "merged", False)]
    found = {id(ev): [r for r in rows if _legacy_merge_matches(ev, r)] for ev in legacy}
    for event in legacy:
        rows_for = found[id(event)]
        # 行は値ではなく同じ物かで比べる (SeriesEntry の == はボリュームの配列まで比べて
        # 例外になる)
        if len(rows_for) == 1 and sum(
                1 for other in legacy
                if any(r is rows_for[0] for r in found[id(other)])) == 1:
            event["key"] = entry_key(rows_for[0])
        else:
            event["key"] = KEY_NONE


class Timeline(QtCore.QObject):
    """履歴を記録し、帯に描き、印が押されたら元コードの処理へつなぐ。"""

    # セッションに保存される履歴を利用者の操作で変えた (印を足した、消した)。
    # 題名の未保存の印 (window_title.py) がこれを聞く。復元では出さない
    session_changed = QtCore.pyqtSignal()

    def __init__(self, window, bar: TimelineBar, settings=None):
        super().__init__(bar)
        self.window = window
        self.bar = bar
        self.history = History()
        self._settings = settings
        self._applying = False          # 自分で変換を戻している最中 (記録しない)
        self._exclude_from_settings = False
        self._export_target = ""        # 書き出しを始めたときの対象 (終わったときに使う)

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

    def _matches_pair(self, event: dict) -> bool:
        """印の Fixed / Moving が今の組の行そのものか (名前ではなく行の鍵で比べる)。"""
        fixed, moving = self._roles()
        if moving is None or not self._is_keyed_row(moving, event.get("moving_key", "")):
            return False
        if fixed is None:
            return not event.get("fixed_key") and not event.get("fixed")
        return self._is_keyed_row(fixed, event.get("fixed_key", ""))

    def _is_keyed_row(self, entry, key: str) -> bool:
        """行 entry が鍵 key の指すただ 1 つの行か。古い DICOM の鍵は、同じシリーズの
        行が一覧に 2 つあるとどちらのものか分からないので認めない。"""
        index, found = self._find_entry("", key=key)
        return found is entry

    def _find_entry(self, title: str, merged: bool | None = None, key: str = "",
                    allow_title: bool = False):
        """鍵 key の指す行。鍵が無ければ、allow_title のときだけ名前で探す。

        古い鍵 (DICOM の SeriesInstanceUID、名前) は同じものの行が複数ありうる。
        そのときは読み込み済みの行が 1 つだけならそれ、そうでなければ見つからない扱い。
        """
        found = []
        for i, e in enumerate(self.window.series_panel.entries):
            if merged is not None and bool(e.merged) != merged:
                continue
            if key_matches(e, key, allow_title=allow_title) if key \
                    else (allow_title and e.title == title):
                if key.startswith(KEY_ROW):
                    return i, e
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
        runner = getattr(self.window, "runner", None)
        return bool(getattr(runner, "busy", False))

    def stale_indexes(self) -> set:
        """今は押しても何もできない印。"""
        stale = set()
        for i, e in enumerate(self.history.events):
            if e["kind"] == KIND_ALIGN:
                if not self._matches_pair(e):
                    stale.add(i)
            elif e["kind"] in (KIND_MERGE, KIND_LOAD):
                if self._find_event_entry(e)[1] is None:
                    stale.add(i)
        return stale

    def refresh(self):
        self.bar.set_events(self.history.events, self.history.current, self.stale_indexes())

    def refresh_soon(self):
        """一覧の変更が済んでから印の状態を描き直す。"""
        QtCore.QTimer.singleShot(0, _guarded(self.refresh, "refresh"))

    # -- 記録 -----------------------------------------------------------------
    def on_series_loaded(self, title: str, key: str = ""):
        self.history.add_load(title, key)
        self.refresh()
        self.session_changed.emit()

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
        if (self.history.revision, self.history.current) == before:
            # 最後の印を書き換えただけ: 作り直さずツールチップだけ更新する
            buttons = self.bar.buttons()
            if buttons:
                buttons[-1].setToolTip(event_tooltip(self.history.events[-1]))
            return
        self.refresh()

    def on_merged(self, title: str, fixed: str, moving: str, values: dict, note: str,
                  key: str = ""):
        self.history.add_merge(title, fixed, moving, values, note, key=key)
        self.refresh()
        self.session_changed.emit()

    def on_exported(self, fmt: str, path: str, target: str):
        self.history.add_export(fmt, path, target)
        self.refresh()
        self.session_changed.emit()

    def on_session_loaded(self, data: dict):
        """復元した。保存されていた履歴に入れ替える (利用者の変更ではないので知らせない)。"""
        settings = data.get("settings") or {}
        history = History.from_dict(settings.get(SETTINGS_KEY))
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

    # -- 保存 -----------------------------------------------------------------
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
        kind = event["kind"]
        message = ""
        if kind == KIND_ALIGN:
            message = self._restore_transform(event)
        elif kind in (KIND_MERGE, KIND_LOAD):
            message = self._select(event)
        self.bar.set_current(self.history.current)
        if message:
            self._status(message)

    def _status(self, message: str):
        bar = self.window.statusBar() if hasattr(self.window, "statusBar") else None
        if bar is not None:
            bar.showMessage(message, 5000)

    def _restore_transform(self, event: dict) -> str:
        w = self.window
        if not self._matches_pair(event):
            return "この位置合わせは別の Fixed / Moving の組のものなので戻せません"
        if self._busy():
            return "処理中のため戻せません"
        if getattr(w, "preview_mode", False):
            return "プレビュー中は戻せません。[位置合わせ] タブに切り替えてください"
        panel = w.align_panel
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
        if clean_values(panel.transform.values()) == target:
            return "この位置合わせの状態です"
        # 元コードのリセットと同じ道筋: 元に戻すの履歴に積んでから値を変え、通知する
        self._applying = True
        try:
            panel.undo_stack.push(panel.transform.values())
            panel.transform.set_values(**target)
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
        panel = self.window.series_panel
        lst = getattr(panel, "list", None)
        if lst is not None and hasattr(lst, "setCurrentRow"):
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
    """回転の中心が変わっても同じ位置になるよう、移動の値を直す。

    元コードの行列は T(t) * (c - R c) * R。中心 c が c' に変わったとき、
    t' = t + (I - R)(c - c') とすれば同じ行列になる。
    """
    import numpy as np
    from app.core.transform import RigidTransform
    old = np.asarray(old_center, float)
    new = np.asarray(new_center, float)
    if old.shape != (3,) or new.shape != (3,):
        return dict(values)
    # 極端な中心では比べるだけでも桁があふれる。有限でない結果は呼ぶ側で断る
    with np.errstate(over="ignore", invalid="ignore"):
        if np.allclose(old, new):
            return dict(values)
        r = RigidTransform(**{k: values[k] for k in ("rx", "ry", "rz")}).rotation()
        t = np.array([values["tx"], values["ty"], values["tz"]], float) + (np.eye(3) - r) @ (old - new)
    out = dict(values)
    out.update(tx=float(t[0]), ty=float(t[1]), tz=float(t[2]))
    return out


def _insert_above_progress(window, bar: QtWidgets.QWidget) -> bool:
    """進捗の行 (window.progress) の上、区切り線があればその上に帯を入れる。"""
    progress = getattr(window, "progress", None)
    parent = progress.parentWidget() if isinstance(progress, QtWidgets.QWidget) else None
    layout = parent.layout() if parent is not None else None
    if not isinstance(layout, QtWidgets.QBoxLayout):
        return False
    index = layout.indexOf(progress)
    if index < 0:
        return False
    above = layout.itemAt(index - 1).widget() if index > 0 else None
    if isinstance(above, QtWidgets.QFrame) and above.frameShape() == QtWidgets.QFrame.HLine:
        index -= 1
    layout.insertWidget(index, bar)
    return True


def _guarded(fn, what: str):
    """Qt のシグナルから呼ぶ関数を包み、例外をログに出して止める。

    PyQt5 はスロットで起きた例外を受け止めずにアプリごと落とす (qFatal) ので、
    履歴の帯の不具合で作業中のアプリが落ちないようにする。
    """
    def guarded(*args):
        try:
            return fn(*args)
        except Exception:                                      # noqa: BLE001
            log.exception("履歴の帯の処理に失敗しました (%s)", what)
            return None
    return guarded


def _gizmo_live(window) -> bool:
    """移動ハンドルがドラッグ途中の値を流している最中か。"""
    gizmo = getattr(window, "move_gizmo", None)
    return bool(getattr(gizmo, "live_update", False))


def _title(entry) -> str:
    return getattr(entry, "title", "") if entry else ""


def _wrap(window, name: str, after):
    """window.<name> を包む。元の処理のあとで after(元の戻り値, *引数) を呼ぶ。

    元コードは ``self._start(worker, self._on_load_done, …)`` のように、呼ぶたびに
    属性を引くので、インスタンスに置いた包みがそのまま使われる。
    """
    original = getattr(window, name)

    def wrapped(*args, **kwargs):
        before = None
        if hasattr(after, "before"):
            try:
                before = after.before(*args)
            except Exception:                                  # noqa: BLE001
                log.exception("履歴の記録の準備に失敗しました (%s)", name)
        result = original(*args, **kwargs)
        try:
            after(before, *args)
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

    # 位置合わせ (ユーザーの操作でだけ出るシグナル)
    align.transform_changed.connect(_guarded(timeline.on_transform_changed, "transform"))
    gizmo = getattr(window, "move_gizmo", None)
    if gizmo is not None and hasattr(gizmo, "commit_listeners"):
        # 移動ハンドルのドラッグは離したときに 1 回だけ記録する (途中の値と取り消しは記録しない)
        gizmo.commit_listeners.append(_guarded(timeline.on_transform_changed, "gizmo commit"))
    # 一覧が変わったら「戻せる / 戻せない」を描き直す
    panel = window.series_panel
    for sig in ("roles_changed", "remove_requested"):
        if hasattr(panel, sig):
            getattr(panel, sig).connect(lambda *_: timeline.refresh_soon())

    # 読込
    def loaded(_before, volume):
        if volume is None:
            return
        for e in window.series_panel.entries:
            if e.volume is volume:
                timeline.on_series_loaded(e.title, entry_key(e))
                return
    _wrap(window, "_on_load_done", loaded)

    # 結合: 元の処理が変換を 0 に戻すので、その前の値と組を覚えておく
    def merged(before, result):
        if result is None or before is None:
            return
        entries = window.series_panel.entries
        entry = next((e for e in reversed(entries) if e.merged), None)
        if entry is None:
            return
        info = result.get("info", {}) if isinstance(result, dict) else {}
        fixed, moving, values = before
        # 結合結果の名前は消した後の結合で使い回されるので、行の鍵で指す
        timeline.on_merged(entry.title, fixed, moving, values, merge_note(info),
                           key=entry_key(entry))
    merged.before = lambda *_: (*timeline._role_titles(),
                                dict(window.align_panel.transform.values()))
    _wrap(window, "_on_merge_done", merged)

    # 書き出し: 対象は終わったときではなく、始めたときのもの (途中で表示を
    # 切り替えると _export_target が別のシリーズを指すため)。元コードは書き出しを
    # self._start(ExportWorker(…), …) で始めるので、そこで対象を覚える
    def target_title():
        target = window._export_target() if hasattr(window, "_export_target") else None
        return target.title if target is not None else ""

    def started(before, *_args):
        if before is not None:
            timeline._export_target = before
    # 処理中で断られる書き出しは、動いている書き出しの対象を上書きしない
    started.before = lambda worker=None, *_a: (
        target_title()
        if type(worker).__name__ in ("ExportWorker", "ExportDicomWorker")
        and not timeline._busy() else None)
    if hasattr(window, "_start"):
        _wrap(window, "_start", started)

    def take_target():
        title = timeline._export_target or target_title()
        timeline._export_target = ""
        return title

    def exported_stl(_before, stats):
        if stats:
            timeline.on_exported("STL", str(stats.get("path", "")), take_target())
    _wrap(window, "_on_export_done", exported_stl)

    def exported_dicom(_before, info):
        if info:
            timeline.on_exported("DICOM", str(info.get("folder", "")), take_target())
    _wrap(window, "_on_export_dicom_done", exported_dicom)

    # セッションの復元: 保存しておいた履歴に入れ替え、復元の印を足す
    def restored(_before, data):
        if data:
            timeline.on_session_loaded(data)
    _wrap(window, "_on_session_loaded", restored)

    # セッションの保存: settings に履歴を足す。環境設定 (QSettings) には入れない
    collect = window._collect_settings

    def collect_with_timeline(*args, **kwargs):
        data = collect(*args, **kwargs)
        extra = timeline.to_settings()
        if extra is not None and isinstance(data, dict):
            data[SETTINGS_KEY] = extra
        return data
    window._collect_settings = collect_with_timeline

    save_settings = window._save_settings

    def save_settings_without_timeline(*args, **kwargs):
        timeline._exclude_from_settings = True
        try:
            return save_settings(*args, **kwargs)
        finally:
            timeline._exclude_from_settings = False
    window._save_settings = save_settings_without_timeline

    # 題名の未保存の印に、履歴の変更を知らせる (題名は先に付いている)
    document_title = getattr(window, "document_title", None)
    if hasattr(document_title, "watch"):
        document_title.watch(timeline.session_changed)

    window.timeline_bar = bar
    return timeline
