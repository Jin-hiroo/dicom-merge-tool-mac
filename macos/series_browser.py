"""シリーズ一覧を Fusion 360 の「ブラウザ」のような木にする (元コードの一覧はそのまま使う)。

元コードの一覧 (SeriesPanel.list, QListWidget) は読み込んだ順に平らに並ぶだけで、
結合結果がどのシリーズから作られたかは分からなかった。元コードは結合の元を
どこにも記録していない (結合結果の meta には継ぎ目や重なりの数値と source_count
だけが入る)。そこで次のようにする。

- 結合の元の記録
  結合が終わったとき (MainWindow._on_merge_done) に、その時点の Fixed / Moving を
  結合結果の ``entry.meta["mac_sources"]`` に書く。各行には消えない目印
  ``entry.meta["mac_uid"]`` を付けて、それで元を指す。元コードのセッション保存は
  meta を JSON にしてそのまま保存・復元するので (自動保存も明示保存も)、記録は
  再起動やセッション復元のあとも残る。
- 木の表示
  見えている一覧を、元コードの QListWidget の代わりに QTreeWidget (BrowserTree)
  にする。元コードの QListWidget は隠すだけで消さない。元コードは行番号
  (list.currentRow()) で選択・役割・削除を扱うので、木の各項目は元コードの行番号を
  持ち、木で選んだら元コードの一覧の同じ行を選ぶ (逆も同じ)。行と項目は 1 対 1。
  QListWidget のまま字下げだけで木に見せる案は採らなかった。元コードは結合結果を
  一覧の末尾に足すので、元シリーズ (上) と結合結果 (下) の順が木の順 (親が上) と
  逆になり、QListView は行の順を入れ替えて描けないため。
  サムネイル表示は今までどおり元コードの QListWidget (カード) を使う。
- 一覧から消した元シリーズは、結合結果の下に灰色の「削除済み」の項目として出す
  (選べない。元コードの行には対応しない)。同じシリーズを 2 回結合に使ったときは、
  最初の結合結果の下に置き、2 つめでは灰色の参照の項目にする。
- 各行の目のアイコンで 3D の表示を切り替える。元コードの表示切替は
  ツールバーのチェックボックス (show_fixed / show_moving) なので、目はその
  チェックの状態を描き、押すとそのチェックを切り替える (元コードのシグナルの
  流れのまま)。プレビューでは、表示中の 1 件の目でプレビューの面を隠す / 出す
  (元コードの viewer3d.set_visible を通す。別のシリーズを選ぶと元コードが
  新しい面を出すので、目もまた開く)。役割の無い行は 3D に出ないので、目は薄く
  描いて押せない。
- 色見本を押すと表示色のメニューを出す (元コードの「表示色…」ボタンと同じ
  候補・その他の色・既定に戻す)。選んだ色は元コードと同じく entry.color に入れ、
  color_changed を出すので、3D の面の色もメッシュを作り直さずに変わる。
- 2 行目にボクセルの大きさとメモリを薄い字で出し、詳しい値はツールチップに出す。
  そのため一覧の下の情報欄 (SeriesPanel.detail) は隠す。
- 畳んだ結合結果は QSettings に覚えておく (行の目印 mac_uid で)。
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field

from PyQt5 import QtCore, QtGui, QtWidgets

log = logging.getLogger("head3Dv1")

UID_KEY = "mac_uid"
SOURCES_KEY = "mac_sources"
COLLAPSED_KEY = "mac/browser_collapsed"

GHOST_REMOVED = "removed"        # 一覧から消された元
GHOST_ELSEWHERE = "elsewhere"    # 別の結合結果の下に置いた元

ROW_ROLE = QtCore.Qt.UserRole + 1
NODE_ROLE = QtCore.Qt.UserRole + 2

INDENT = 16             # 1 段の字下げ
CHEVRON_W = 14
EYE_W = 18
SWATCH = 10
ROW_HEIGHT = 40         # 名前と 2 行目が 1 行ずつのときの高さ
GHOST_HEIGHT = 24
MAX_DEPTH = 32          # これより深い結合の連なりは根に出す (行は必ずどこかに出す)
MAX_VISUAL_DEPTH = 6    # 字下げはここまで (狭い一覧で名前や目がはみ出さないように)
MAX_REMEMBERED = 500    # 畳んだ状態を覚える数の上限

# 色 (mac_style / series_view と同じ)
TEXT = QtGui.QColor("#d6dbe5")
TEXT_MUTED = QtGui.QColor("#8b93a3")
TEXT_FAINT = QtGui.QColor("#6b7383")
TEXT_GHOST = QtGui.QColor("#555c6a")
HOVER_BG = QtGui.QColor("#242832")
SELECTION = QtGui.QColor("#2f5d8a")
GUIDE = QtGui.QColor("#2c313b")

EYE_ON, EYE_OFF, EYE_NONE = "on", "off", "none"

# 一覧 (mac_style の QListWidget) と同じ枠。行の地や選択の色は BrowserDelegate が描く
TREE_QSS = """
QTreeWidget#seriesBrowser {
    background:#15181d; border:1px solid #2a2e37; border-radius:8px; padding:3px; outline:0; }
QTreeWidget#seriesBrowser::item { background:transparent; }
QTreeWidget#seriesBrowser::item:selected { background:transparent; }
QTreeWidget#seriesBrowser::branch { background:transparent; border-image:none; image:none; }
"""


# ---------------------------------------------------------------------------
# 結合の元の記録 (Qt を使わない部分)
# ---------------------------------------------------------------------------
def _meta(entry) -> dict | None:
    meta = getattr(entry, "meta", None)
    return meta if isinstance(meta, dict) else None


def entry_uid(entry) -> str:
    """行の目印。まだ無ければ付ける (meta に入るのでセッションと一緒に残る)。"""
    meta = _meta(entry)
    if meta is None:
        return f"obj-{id(entry)}"
    uid = meta.get(UID_KEY)
    if not isinstance(uid, str) or not uid:
        uid = uuid.uuid4().hex
        meta[UID_KEY] = uid
    return uid


def assign_uids(entries) -> list:
    """全行に目印を付け、重なっていれば後の方を付け直す。目印の列を返す。"""
    seen, uids = set(), []
    for entry in entries:
        uid = entry_uid(entry)
        if uid in seen:
            meta = _meta(entry)
            if meta is not None:
                meta.pop(UID_KEY, None)
                uid = entry_uid(entry)
        seen.add(uid)
        uids.append(uid)
    return uids


def sources_of(entry) -> list:
    """記録された結合の元 [{"uid", "title"}, …]。壊れた記録は飛ばす。"""
    meta = _meta(entry)
    raw = meta.get(SOURCES_KEY) if meta is not None else None
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if isinstance(item, dict) and isinstance(item.get("uid"), str) and item["uid"]:
            out.append({"uid": item["uid"], "title": str(item.get("title") or "")})
    return out


def record_sources(result, sources) -> bool:
    """結合結果 result に、元になったシリーズ sources を記録する。"""
    meta = _meta(result)
    if meta is None:
        return False
    rec = []
    for src in sources:
        if src is None or src is result:
            continue
        rec.append({"uid": entry_uid(src), "title": str(getattr(src, "title", ""))})
    if not rec:
        return False
    meta[SOURCES_KEY] = rec
    return True


@dataclass
class Node:
    """木の 1 項目。row が None なら元コードの行に対応しない灰色の項目。"""
    uid: str
    title: str
    row: int | None = None
    ghost: str = ""
    depth: int = 0
    children: list = field(default_factory=list)


def build_tree(entries) -> list:
    """一覧の行から木を作り、根の項目のリストを返す。

    - 結合結果の下に、記録された元を記録の順 (Fixed, Moving) に置く
    - 1 つの行は 1 か所にしか置かない。2 つ以上の結合結果が同じ元を持つときは、
      一覧で先にある結合結果の下に置き、ほかでは灰色の参照 (GHOST_ELSEWHERE) にする
    - 一覧に無い元は灰色の「削除済み」(GHOST_REMOVED) にする
    - 根は元コードの一覧の順に並べる
    """
    uids = assign_uids(entries)
    row_of = {uid: row for row, uid in enumerate(uids)}
    parent: dict[int, int] = {}
    kids: dict[int, list] = {}

    def is_ancestor(candidate: int, row: int) -> bool:
        seen = set()
        while row in parent and row not in seen:
            seen.add(row)
            row = parent[row]
            if row == candidate:
                return True
        return False

    for row, entry in enumerate(entries):
        for src in sources_of(entry):
            r = row_of.get(src["uid"])
            if r is None:
                kids.setdefault(row, []).append(("ghost", GHOST_REMOVED, src))
            elif r == row or r in parent or is_ancestor(r, row):
                kids.setdefault(row, []).append(("ghost", GHOST_ELSEWHERE, src))
            else:
                parent[r] = row
                kids.setdefault(row, []).append(("row", r, src))

    # 深すぎる行は親から外して根に出し、親の下には灰色の参照を残す。
    # parent は is_ancestor で輪にならないので、根からたどれば全部の行に届く
    queue = [(row, 0) for row in range(len(entries)) if row not in parent]
    while queue:
        row, depth = queue.pop()
        for i, (kind, value, src) in enumerate(kids.get(row, [])):
            if kind != "row":
                continue
            if depth + 1 > MAX_DEPTH:
                del parent[value]
                kids[row][i] = ("ghost", GHOST_ELSEWHERE, src)
                queue.append((value, 0))
            else:
                queue.append((value, depth + 1))

    def make(row: int, depth: int, path: frozenset) -> Node:
        node = Node(uid=uids[row], title=str(getattr(entries[row], "title", "")),
                    row=row, depth=depth)
        if row in path:
            return node
        for kind, value, src in kids.get(row, []):
            if kind == "row":
                node.children.append(make(value, depth + 1, path | {row}))
            else:
                title = src["title"]
                if value == GHOST_ELSEWHERE and src["uid"] in row_of:
                    title = str(getattr(entries[row_of[src["uid"]]], "title", title))
                node.children.append(Node(uid=src["uid"], title=title, ghost=value,
                                          depth=depth + 1))
        return node

    return [make(row, 0, frozenset()) for row in range(len(entries)) if row not in parent]


def iter_nodes(nodes):
    for node in nodes:
        yield node
        yield from iter_nodes(node.children)


# ---------------------------------------------------------------------------
# 描き方の部品
# ---------------------------------------------------------------------------
def row_geometry(rect: QtCore.QRect, depth: int) -> dict:
    """行の中の矢印・目・色見本の位置。描くときもクリックを判定するときも使う。

    swatch_hit は色見本を押せる範囲 (結合結果の 2 枚目も含め、小さな四角より
    少し広く取る。左は目の右端の次から、右は名前の手前まで)。
    """
    left = rect.left() + 4 + min(depth, MAX_VISUAL_DEPTH) * INDENT
    top = rect.top()
    chevron = QtCore.QRect(left, top + 4, CHEVRON_W, 20)
    eye = QtCore.QRect(chevron.right() + 1, top + 4, EYE_W, 20)
    swatch = QtCore.QRect(eye.right() + 5, top + 9, SWATCH, SWATCH)
    swatch_hit = QtCore.QRect(eye.right() + 1, top + 4, swatch.right() + 7 - eye.right(), 20)
    return {"chevron": chevron, "eye": eye, "swatch": swatch, "swatch_hit": swatch_hit,
            "text_left": swatch.right() + 8}


def draw_chevron(p: QtGui.QPainter, rect: QtCore.QRect, expanded: bool, color):
    c = QtCore.QPointF(rect.center()) + QtCore.QPointF(0.5, 0.5)
    pen = QtGui.QPen(color, 1.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap,
                     QtCore.Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(QtCore.Qt.NoBrush)
    s = 3.2
    if expanded:
        pts = [c + QtCore.QPointF(-s, -s / 2), c + QtCore.QPointF(0, s / 2),
               c + QtCore.QPointF(s, -s / 2)]
    else:
        pts = [c + QtCore.QPointF(-s / 2, -s), c + QtCore.QPointF(s / 2, 0),
               c + QtCore.QPointF(-s / 2, s)]
    p.drawPolyline(QtGui.QPolygonF(pts))


def draw_eye(p: QtGui.QPainter, rect: QtCore.QRect, state: str, color, hover=False):
    """目のアイコン。off は斜線付き。none (表示できない) は薄い点だけ。"""
    c = QtCore.QPointF(rect.center()) + QtCore.QPointF(0.5, 0.5)
    if state == EYE_NONE:
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(c, 1.3, 1.3)
        return
    if hover:
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(HOVER_BG.lighter(130))
        p.drawRoundedRect(QtCore.QRectF(rect).adjusted(1, 1, -1, -1), 4, 4)
    w, h = 6.5, 3.6
    path = QtGui.QPainterPath()
    path.moveTo(c + QtCore.QPointF(-w, 0))
    path.quadTo(c + QtCore.QPointF(0, -2 * h), c + QtCore.QPointF(w, 0))
    path.quadTo(c + QtCore.QPointF(0, 2 * h), c + QtCore.QPointF(-w, 0))
    p.setPen(QtGui.QPen(color, 1.3))
    p.setBrush(QtCore.Qt.NoBrush)
    p.drawPath(path)
    if state == EYE_ON:
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(c, 1.9, 1.9)
    else:
        p.setPen(QtGui.QPen(color, 1.3, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        p.drawLine(c + QtCore.QPointF(-w + 1, h + 1), c + QtCore.QPointF(w - 1, -h - 1))


def draw_swatch(p: QtGui.QPainter, rect: QtCore.QRect, color: QtGui.QColor,
                filled: bool, merged: bool):
    """色見本。結合結果は 2 枚重ねの形にする。"""
    def square(r, fill):
        p.setPen(QtCore.Qt.NoPen if fill else QtGui.QPen(color, 1.4))
        p.setBrush(color if fill else QtCore.Qt.NoBrush)
        rr = QtCore.QRectF(r) if fill else QtCore.QRectF(r).adjusted(0.7, 0.7, -0.7, -0.7)
        p.drawRoundedRect(rr, 2.5, 2.5)

    if merged:
        back = QtCore.QRect(rect.left() + 3, rect.top() - 3, rect.width(), rect.height())
        p.setPen(QtGui.QPen(color.darker(140) if filled else color, 1.2))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRoundedRect(QtCore.QRectF(back).adjusted(0.6, 0.6, -0.6, -0.6), 2.5, 2.5)
    square(rect, filled)


# ---------------------------------------------------------------------------
# 木の部品
# ---------------------------------------------------------------------------
class BrowserDelegate(QtWidgets.QStyledItemDelegate):
    def __init__(self, tree: "BrowserTree"):
        super().__init__(tree)
        self.tree = tree

    def sizeHint(self, option, index):                     # noqa: N802
        width = self.tree.viewport().width() or 220
        node = index.data(NODE_ROLE)
        if node is None or node.row is None:
            return QtCore.QSize(width, GHOST_HEIGHT)
        entry = self.tree.panel.entry(node.row)
        if entry is None:
            return QtCore.QSize(width, ROW_HEIGHT)
        return QtCore.QSize(width, self.layout(entry, node, QtCore.QRect(0, 0, width, 0))
                            ["height"])

    # 名前・札・2 行目の配置 (sizeHint と paint で同じものを使う)
    def layout(self, entry, node, rect) -> dict:
        from series_view import (BADGES, _badge_width, _small_font, entry_status,
                                 wrap_text)
        loaded = getattr(entry, "volume", None) is not None
        base = QtGui.QFont(self.tree.font())
        title_font = QtGui.QFont(base)
        title_font.setWeight(QtGui.QFont.DemiBold if loaded else QtGui.QFont.Normal)
        small = _small_font(base)
        geo = row_geometry(rect, node.depth)
        inner_right = rect.right() - 6
        right = inner_right
        badges = []
        texts = [BADGES[entry.role]] if getattr(entry, "role", "") in BADGES else []
        if self.tree.is_previewed(entry):
            texts.append(BADGES["preview"])
        for text in texts:
            right -= _badge_width(text, small)
            badges.append((text, right))
            right -= 6
        left = geo["text_left"]
        title_lines = wrap_text(str(entry.title), title_font, right - left)
        status_lines = wrap_text(entry_status(entry), small, inner_right - left)
        title_h = max(len(title_lines) * QtGui.QFontMetrics(title_font).lineSpacing(), 18)
        status_h = len(status_lines) * QtGui.QFontMetrics(small).lineSpacing()
        height = max(ROW_HEIGHT, 1 + 4 + title_h + 1 + status_h + 5 + 1)
        return {"geo": geo, "title_font": title_font, "small": small, "badges": badges,
                "title_lines": title_lines, "status_lines": status_lines,
                "title_width": right - left, "status_width": inner_right - left,
                "title_height": title_h, "height": height}

    def paint(self, painter, option, index):
        node = index.data(NODE_ROLE)
        if node is None:
            return super().paint(painter, option, index)
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        rect = option.rect
        selected = bool(option.state & QtWidgets.QStyle.State_Selected)
        hover = bool(option.state & QtWidgets.QStyle.State_MouseOver)
        item = self.tree.itemFromIndex(index)
        self._paint_guides(painter, rect, node)
        if node.row is None:
            self._paint_ghost(painter, rect, node)
        else:
            entry = self.tree.panel.entry(node.row)
            if entry is not None:
                self._paint_entry(painter, rect, node, entry, item, selected, hover)
        painter.restore()

    def _paint_guides(self, p, rect, node):
        """親子をつなぐ細い縦線 (字下げの段ごと)。"""
        if node.depth <= 0:
            return
        p.setPen(QtGui.QPen(GUIDE, 1))
        for d in range(min(node.depth, MAX_VISUAL_DEPTH)):
            x = rect.left() + 4 + d * INDENT + CHEVRON_W // 2
            p.drawLine(x, rect.top(), x, rect.bottom())

    def _paint_entry(self, p, rect, node, entry, item, selected, hover):
        from series_view import _badge, _draw_lines
        lay = self.layout(entry, node, rect)
        geo = lay["geo"]
        body = QtCore.QRect(geo["chevron"].left() - 2, rect.top() + 1,
                            rect.right() - geo["chevron"].left(), rect.height() - 2)
        if selected:
            _rounded(p, body, 5, SELECTION)
        elif hover:
            _rounded(p, body, 5, HOVER_BG)

        if item is not None and item.childCount():
            draw_chevron(p, geo["chevron"], item.isExpanded(),
                         QtGui.QColor("#ffffff") if selected else TEXT_MUTED)

        state, toggle, _tip = self.tree.eye_state(entry)
        eye_hover = (toggle is not None and self.tree.hover_part == ("eye", node.row))
        eye_color = (QtGui.QColor("#ffffff") if selected and state == EYE_ON
                     else TEXT if state == EYE_ON else TEXT_FAINT)
        draw_eye(p, geo["eye"], state, eye_color, hover=eye_hover)

        loaded = getattr(entry, "volume", None) is not None
        if self.tree.hover_part == ("swatch", node.row):
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(HOVER_BG.lighter(130))
            p.drawRoundedRect(QtCore.QRectF(geo["swatch_hit"]).adjusted(1, 1, -1, -1), 4, 4)
        color = QtGui.QColor.fromRgbF(*self.tree.color(entry))
        draw_swatch(p, geo["swatch"], color, loaded, bool(getattr(entry, "merged", False)))

        for text, x in lay["badges"]:
            _badge(p, text, x, rect.top() + 6, lay["small"])

        left = geo["text_left"]
        p.setPen(QtGui.QColor("#ffffff") if selected else (TEXT if loaded else TEXT_MUTED))
        step = QtGui.QFontMetrics(lay["title_font"]).lineSpacing()
        top = rect.top() + 5 + max(0, (18 - step) // 2) if len(lay["title_lines"]) == 1 \
            else rect.top() + 5
        _draw_lines(p, lay["title_lines"], lay["title_font"], left, top, lay["title_width"])
        p.setPen(QtGui.QColor("#cfe0f2") if selected else TEXT_FAINT)
        _draw_lines(p, lay["status_lines"], lay["small"], left,
                    rect.top() + 5 + lay["title_height"] + 1, lay["status_width"])

    def _paint_ghost(self, p, rect, node):
        from series_view import _small_font
        geo = row_geometry(rect, node.depth)
        sw = QtCore.QRect(geo["swatch"].left(), rect.top() + (rect.height() - SWATCH) // 2,
                          SWATCH, SWATCH)
        p.setPen(QtGui.QPen(TEXT_GHOST, 1.2, QtCore.Qt.DashLine))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRoundedRect(QtCore.QRectF(sw).adjusted(0.6, 0.6, -0.6, -0.6), 2.5, 2.5)
        font = QtGui.QFont(self.tree.font())
        font.setItalic(True)
        small = _small_font(self.tree.font())
        note = "削除済み" if node.ghost == GHOST_REMOVED else "別の結果の中"
        fm_note = QtGui.QFontMetrics(small)
        note_w = fm_note.horizontalAdvance(note)
        right = rect.right() - 8
        left = geo["text_left"]
        name_w = max(right - note_w - 8 - left, 10)
        p.setFont(font)
        p.setPen(TEXT_GHOST)
        name = QtGui.QFontMetrics(font).elidedText(node.title or "(無題)",
                                                   QtCore.Qt.ElideMiddle, name_w)
        p.drawText(QtCore.QRect(left, rect.top(), name_w, rect.height()),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, name)
        p.setFont(small)
        p.drawText(QtCore.QRect(right - note_w, rect.top(), note_w, rect.height()),
                   QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, note)


COLOR_CUSTOM = "custom"
COLOR_RESET = "reset"


def color_menu(parent, entry) -> QtWidgets.QMenu:
    """表示色のメニュー (元コードの SeriesPanel._choose_color と同じ並び)。"""
    from app import config
    from app.ui.series_panel import color_icon
    menu = QtWidgets.QMenu(parent)
    for name, rgb in config.SERIES_COLOR_PRESETS:
        act = menu.addAction(color_icon(rgb, 14), name)
        act.setData(tuple(rgb))
    menu.addSeparator()
    menu.addAction("その他の色…").setData(COLOR_CUSTOM)
    reset = menu.addAction("既定に戻す")
    reset.setData(COLOR_RESET)
    reset.setEnabled(getattr(entry, "color", None) is not None)
    return menu


def apply_color(panel, row: int, color) -> bool:
    """row の表示色を color (None は既定) にする。元コードの _apply_color と同じ流れ
    (refresh のあと color_changed を出す。3D の面は元コードがメッシュを作り直さずに塗る)。"""
    entry = panel.entry(row)
    if entry is None or entry.color == color:
        return False
    entry.color = color
    panel.refresh()
    signal = getattr(panel, "color_changed", None)
    if signal is not None:
        signal.emit(row)
    return True


def _rounded(p, rect, radius, fill):
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(fill)
    p.drawRoundedRect(QtCore.QRectF(rect), radius, radius)


class BrowserTree(QtWidgets.QTreeWidget):
    """元コードの一覧の行を木に並べて見せる。選択は元コードの一覧と同期する。"""

    def __init__(self, panel, settings=None, color_fn=None, is_previewed=None):
        super().__init__()
        self.panel = panel
        self._settings = settings
        self._color_fn = color_fn
        self._is_previewed = is_previewed
        self._syncing = False
        self._items: dict[int, QtWidgets.QTreeWidgetItem] = {}
        self._collapsed = set(self._load_collapsed())
        self.visibility = None          # fn(entry) -> (state, toggle | None, tooltip)
        self.hover_part = None
        self.setObjectName("seriesBrowser")
        self.setStyleSheet(TREE_QSS)
        self.setHeaderHidden(True)
        self.setColumnCount(1)
        self.setIndentation(0)                     # 字下げと矢印は自分で描く
        self.setRootIsDecorated(False)
        self.setItemsExpandable(True)
        self.setExpandsOnDoubleClick(False)        # ダブルクリックは「読み込む」
        self.setUniformRowHeights(False)
        self.setAllColumnsShowFocus(True)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.viewport().setAttribute(QtCore.Qt.WA_Hover, True)
        self.setItemDelegate(BrowserDelegate(self))
        self.currentItemChanged.connect(self._on_current)
        self.itemExpanded.connect(lambda item: self._remember(item, expanded=True))
        self.itemCollapsed.connect(lambda item: self._remember(item, expanded=False))
        panel.list.currentRowChanged.connect(self.follow_row)

    # -- 外から読むもの ---------------------------------------------------------
    def color(self, entry):
        if self._color_fn is not None:
            return self._color_fn(entry)
        from app.ui.series_panel import color_for_key
        return color_for_key(entry, self.panel.display_key(entry))

    def is_previewed(self, entry) -> bool:
        if self._is_previewed is not None:
            return self._is_previewed(entry)
        return entry is not None and entry is getattr(self.panel, "_preview_entry", None)

    def eye_state(self, entry):
        if self.visibility is None or entry is None:
            return EYE_NONE, None, ""
        try:
            return self.visibility(entry)
        except Exception:                                      # noqa: BLE001
            log.exception("表示の状態を読めませんでした")
            return EYE_NONE, None, ""

    def item_for_row(self, row: int):
        return self._items.get(row)

    def visible_rows(self) -> list:
        """見えている順の行番号 (畳まれた子は含めない)。テストと確認用。"""
        rows = []
        it = QtWidgets.QTreeWidgetItemIterator(self)
        while it.value() is not None:
            item = it.value()
            parent, shown = item.parent(), True
            while parent is not None:
                if not parent.isExpanded():
                    shown = False
                    break
                parent = parent.parent()
            node = item.data(0, NODE_ROLE)
            if shown and node is not None:
                rows.append(node.row)
            it += 1
        return rows

    # -- 作り直し ----------------------------------------------------------------
    def rebuild(self):
        entries = list(self.panel.entries)
        roots = build_tree(entries)
        self._syncing = True
        try:
            scroll = self.verticalScrollBar().value()
            self.clear()
            self._items = {}
            for node in roots:
                self.addTopLevelItem(self._make_item(node))
            for node in iter_nodes(roots):
                if node.row is not None and node.children:
                    item = self._items[node.row]
                    item.setExpanded(node.uid not in self._collapsed)
            self._select_row(self.panel.list.currentRow())
            self.verticalScrollBar().setValue(scroll)
            current = self.currentItem()
            if current is not None:          # 選んだ行が隠れるなら、そこまでだけ動かす
                self.scrollToItem(current, QtWidgets.QAbstractItemView.EnsureVisible)
        finally:
            self._syncing = False
        self.viewport().update()

    def _make_item(self, node: Node) -> QtWidgets.QTreeWidgetItem:
        item = QtWidgets.QTreeWidgetItem([node.title])
        item.setData(0, NODE_ROLE, node)
        item.setData(0, ROW_ROLE, -1 if node.row is None else node.row)
        if node.row is None:
            # 選べないうえ、今の行にもならない (なると一覧の選択と食い違い、
            # 削除などのボタンが前に選んでいた行に効いてしまう)
            item.setFlags(QtCore.Qt.NoItemFlags)
        else:
            item.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable)
            self._items[node.row] = item
        for child in node.children:
            item.addChild(self._make_item(child))
        return item

    # -- 選択の同期 ---------------------------------------------------------------
    def _select_row(self, row: int):
        item = self._items.get(row)
        if item is None:
            self.setCurrentItem(None)
            self.clearSelection()
            return
        # 畳まれた中の行を選んだら開いて見せる。ただし覚えている状態は変えない
        # (セッションを開くときなどに元コードが途中の行を一度選ぶため)
        parent = item.parent()
        while parent is not None:
            if not parent.isExpanded():
                parent.setExpanded(True)
            parent = parent.parent()
        self.setCurrentItem(item)
        self.scrollToItem(item)

    def follow_row(self, row: int):
        """元コードの一覧で選択が変わったら木も合わせる。"""
        if self._syncing:
            return
        self._syncing = True
        try:
            self._select_row(row)
        finally:
            self._syncing = False

    def _on_current(self, current, _previous):
        if self._syncing or current is None:
            return
        row = current.data(0, ROW_ROLE)
        if row is None or row < 0:
            return
        if row != self.panel.list.currentRow():
            self._syncing = True
            try:
                self.panel.list.setCurrentRow(int(row))
            finally:
                self._syncing = False

    # -- 畳んだ状態 ---------------------------------------------------------------
    def _load_collapsed(self) -> list:
        if self._settings is None:
            return []
        value = self._settings.value(COLLAPSED_KEY, [])
        if isinstance(value, str):
            value = [value] if value else []
        return [v for v in (value or []) if isinstance(v, str)]

    def _remember(self, item, expanded: bool):
        if self._syncing:
            return
        node = item.data(0, NODE_ROLE)
        if node is None or node.row is None:
            return
        if expanded:
            self._collapsed.discard(node.uid)
        else:
            self._collapsed.add(node.uid)
            # 選んでいる行を畳んで隠したら、畳んだ行を選ぶ (エクスプローラーと同じ)。
            # 隠れた行に役割や削除のボタンが効くと分かりにくいため
            current = self.currentItem()
            ancestor = current.parent() if current is not None else None
            while ancestor is not None and ancestor is not item:
                ancestor = ancestor.parent()
            if ancestor is item:
                self.setCurrentItem(item)
        self._save_collapsed()

    def _save_collapsed(self):
        if self._settings is None:
            return
        # ほかのセッションの行も覚えておく。多くなりすぎたら今の一覧に無いものを捨てる
        if len(self._collapsed) > MAX_REMEMBERED:
            self._collapsed &= {entry_uid(e) for e in self.panel.entries}
        self._settings.setValue(COLLAPSED_KEY, sorted(self._collapsed))

    # -- マウス ---------------------------------------------------------------------
    def part_at(self, pos: QtCore.QPoint):
        """pos (viewport 座標) が指す部分: ("chevron" | "eye" | "swatch" | "row", item) か None。"""
        item = self.itemAt(pos)
        if item is None:
            return None
        node = item.data(0, NODE_ROLE)
        if node is None:
            return None
        geo = row_geometry(self.visualItemRect(item), node.depth)
        if item.childCount() and geo["chevron"].adjusted(-2, -4, 0, 4).contains(pos):
            return "chevron", item
        if node.row is not None and geo["eye"].adjusted(0, -4, 0, 4).contains(pos):
            return "eye", item
        if node.row is not None and geo["swatch_hit"].adjusted(0, -4, 0, 4).contains(pos):
            return "swatch", item
        return "row", item

    def _click_part(self, pos) -> bool:
        hit = self.part_at(pos)
        if hit is None:
            return False
        part, item = hit
        if part == "chevron":
            item.setExpanded(not item.isExpanded())
            return True
        if part == "eye":
            node = item.data(0, NODE_ROLE)
            _state, toggle, _tip = self.eye_state(self.panel.entry(node.row))
            if toggle is not None:
                toggle()
                self.viewport().update()
            return True                   # 押せない目でも選択は変えない
        if part == "swatch":
            node = item.data(0, NODE_ROLE)
            rect = row_geometry(self.visualItemRect(item), node.depth)["swatch_hit"]
            self.choose_color(node.row, self.viewport().mapToGlobal(rect.bottomLeft()))
            return True                   # 色を選んでも選択は変えない
        return False

    # -- 表示色 ---------------------------------------------------------------------
    def choose_color(self, row: int, global_pos: QtCore.QPoint) -> bool:
        """row の表示色をメニューで選ぶ。色が変わったら True。"""
        entry = self.panel.entry(row)
        if entry is None:
            return False
        current = tuple(self.color(entry))
        menu = color_menu(self, entry)
        chosen = self._exec_menu(menu, global_pos)
        data = chosen.data() if chosen is not None else None
        menu.deleteLater()
        if data is None:
            return False
        if data == COLOR_RESET:
            color = None
        elif data == COLOR_CUSTOM:
            picked = self._pick_custom_color(QtGui.QColor.fromRgbF(*current))
            if picked is None or not picked.isValid():
                return False
            color = (picked.redF(), picked.greenF(), picked.blueF())
        else:
            color = tuple(float(c) for c in data)
        # 元コードの refresh で木が作り直され、選んでいる行まで戻ってしまうので、
        # 押した行が見えている位置のままにする
        scroll = self.verticalScrollBar().value()
        changed = apply_color(self.panel, row, color)
        self.verticalScrollBar().setValue(scroll)
        return changed

    def _exec_menu(self, menu, global_pos):          # テストで差し替える
        return menu.exec_(global_pos)

    def _pick_custom_color(self, initial):           # テストで差し替える
        return QtWidgets.QColorDialog.getColor(initial, self, "表示色を選択")

    def mousePressEvent(self, event):                          # noqa: N802
        if event.button() == QtCore.Qt.LeftButton and self._click_part(event.pos()):
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):                    # noqa: N802
        # 矢印や目を素早く 2 回押したときは、2 回目も同じ操作にする
        if event.button() == QtCore.Qt.LeftButton:
            hit = self.part_at(event.pos())
            if hit is not None and hit[0] in ("chevron", "eye"):
                self._click_part(event.pos())
                event.accept()
                return
            if hit is not None and hit[0] == "swatch":      # 読み込みにはしない
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):                           # noqa: N802
        hit = self.part_at(event.pos())
        part = None
        if hit is not None and hit[0] in ("eye", "swatch"):
            node = hit[1].data(0, NODE_ROLE)
            part = (hit[0], node.row)
        if part != self.hover_part:
            self.hover_part = part
            self.viewport().update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):                               # noqa: N802
        if self.hover_part is not None:
            self.hover_part = None
            self.viewport().update()
        super().leaveEvent(event)

    def viewportEvent(self, event):                            # noqa: N802
        if event.type() == QtCore.QEvent.ToolTip:
            text = self.tooltip_at(event.pos())
            if text:
                QtWidgets.QToolTip.showText(event.globalPos(), text, self.viewport())
            else:
                QtWidgets.QToolTip.hideText()
            return True
        return super().viewportEvent(event)

    def tooltip_at(self, pos) -> str:
        hit = self.part_at(pos)
        if hit is None:
            return ""
        part, item = hit
        node = item.data(0, NODE_ROLE)
        if node.row is None:
            if node.ghost == GHOST_REMOVED:
                return f"{node.title}\nこの結合に使ったシリーズ (一覧からは削除済み)"
            return f"{node.title}\nこの結合に使ったシリーズ (別の結合結果の下にある)"
        entry = self.panel.entry(node.row)
        if entry is None:
            return ""
        if part == "eye":
            return self.eye_state(entry)[2]
        if part == "swatch":
            return "表示色を変える"
        if part == "chevron":
            return "結合に使ったシリーズを表示 / 畳む"
        detail = entry.detail() if hasattr(entry, "detail") else ""
        text = f"{entry.title}\n{detail}" if detail else str(entry.title)
        if getattr(entry, "volume", None) is None and getattr(entry, "info", None) is not None:
            text += "\nダブルクリックで読み込む"
        return text

    def resizeEvent(self, event):                              # noqa: N802
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.scheduleDelayedItemsLayout()       # 折り返しが変わるので行の高さを測り直す


# ---------------------------------------------------------------------------
# メインウィンドウへの取り付け
# ---------------------------------------------------------------------------
def track_preview_surface(window, on_change=None):
    """3D に実際に置かれたプレビューの面が、どのシリーズのものかを覚える。

    元コードの _preview_entry は面を作り始めるときに変わるので、作るのを中断すると
    前のシリーズの面が残ったまま別のシリーズを指す。目はこちらを見る。
    """
    from app.ui.series_panel import PREVIEW_KEY

    viewer = getattr(window, "viewer3d", None)
    set_surface = getattr(viewer, "set_surface", None)
    remove_surface = getattr(viewer, "remove_surface", None)
    set_visible = getattr(viewer, "set_visible", None)
    if not callable(set_surface) or not callable(remove_surface):
        return False
    window._mac_preview_shown = None

    def wrapped_set(role, *args, **kwargs):
        result = set_surface(role, *args, **kwargs)
        if role == PREVIEW_KEY:
            window._mac_preview_shown = getattr(window, "_preview_entry", None)
            has = getattr(viewer, "has", None)
            if callable(has) and not has(PREVIEW_KEY):    # 空の面は置かれない
                window._mac_preview_shown = None
            if callable(set_visible):
                window._mac_preview_visible = True       # 新しい面は見えている
            if on_change is not None:
                on_change()
        return result

    def wrapped_remove(role, *args, **kwargs):
        result = remove_surface(role, *args, **kwargs)
        if role == PREVIEW_KEY:
            window._mac_preview_shown = None
            if on_change is not None:
                on_change()
        return result

    # clear() は self.remove_surface を引くので、インスタンスに置けばそれも通る
    viewer.set_surface = wrapped_set
    viewer.remove_surface = wrapped_remove

    if callable(set_visible):
        # プレビューの面が見えているか (元コードはモードの切替と面を作り終えたときに
        # 出し入れする。目で隠したときもここを通す)
        window._mac_preview_visible = True

        def wrapped_visible(role, visible, *args, **kwargs):
            result = set_visible(role, visible, *args, **kwargs)
            if role == PREVIEW_KEY:
                window._mac_preview_visible = bool(visible)
                if on_change is not None:
                    on_change()
            return result

        viewer.set_visible = wrapped_visible
    return True


def follow_preview_color(window, panel) -> bool:
    """表示色が変わったら、プレビューの面を実際に置かれているシリーズの色で塗り直す。

    元コードの on_series_color_changed は _preview_entry の色で塗るが、面を作るのを
    中断すると _preview_entry は前の面とは別のシリーズを指す (track_preview_surface)。
    そのままだと、表示中でない行の色を変えると表示中の面の色が変わり、表示中の行の
    色を変えても面は変わらない。元コードの処理のあとに、置かれた面の色に戻す。
    """
    from app.ui.series_panel import PREVIEW_KEY, color_for_key

    viewer = getattr(window, "viewer3d", None)
    set_color = getattr(viewer, "set_color", None)
    has = getattr(viewer, "has", None)
    signal = getattr(panel, "color_changed", None)
    if not callable(set_color) or not callable(has) or signal is None:
        return False

    def on_color(*_):
        shown = getattr(window, "_mac_preview_shown", None)
        if shown is not None and shown is not getattr(window, "_preview_entry", None) \
                and has(PREVIEW_KEY):
            set_color(PREVIEW_KEY, color_for_key(shown, PREVIEW_KEY))

    # 元コード (MainWindow.__init__) がつないだ後なので、元コードの処理の後に呼ばれる
    signal.connect(on_color)
    return True


def make_visibility(window):
    """目のアイコンの状態を元コードの表示切替 (show_fixed / show_moving) から作る。"""
    from app.ui.series_panel import PREVIEW_KEY, ROLE_FIXED, ROLE_MOVING

    def toggle_preview():
        viewer = getattr(window, "viewer3d", None)
        viewer.set_visible(PREVIEW_KEY, not getattr(window, "_mac_preview_visible", True))

    def visibility(entry):
        if getattr(window, "preview_mode", False):
            shown = getattr(window, "_mac_preview_shown", None)
            if not hasattr(window, "_mac_preview_shown"):     # 面を追えないときは元コードの値
                shown = getattr(window, "_preview_entry", None)
            if shown is not None and entry is shown:
                visible = getattr(window, "_mac_preview_visible", None)
                if visible is None:                           # 出し入れを追えない
                    return EYE_ON, None, "プレビューで表示中"
                return (EYE_ON if visible else EYE_OFF), toggle_preview, \
                    "プレビューを 3D に表示する / 隠す"
            return EYE_NONE, None, "プレビューでは選んだ 1 件だけを表示する"
        box = {ROLE_FIXED: getattr(window, "show_fixed", None),
               ROLE_MOVING: getattr(window, "show_moving", None)}.get(entry.role)
        if box is None:
            return EYE_NONE, None, "Fixed か Moving にすると 3D に表示される"
        state = EYE_ON if box.isChecked() else EYE_OFF
        toggle = box.toggle if box.isEnabled() else None
        return state, toggle, "3D に表示する / 隠す"

    return visibility


# 元コードが Moving の微調整に使う矢印キー (MainWindow._install_shortcuts)
NAV_KEYS = frozenset((QtCore.Qt.Key_Left, QtCore.Qt.Key_Right, QtCore.Qt.Key_Up,
                      QtCore.Qt.Key_Down, QtCore.Qt.Key_PageUp, QtCore.Qt.Key_PageDown))
# これらにフォーカスがあるときは、矢印キーをその部品自身の操作 (行の移動、カーソル、
# 数値の増減) に使う
NAV_WIDGETS = (QtWidgets.QAbstractItemView, QtWidgets.QLineEdit, QtWidgets.QTextEdit,
               QtWidgets.QPlainTextEdit, QtWidgets.QAbstractSpinBox)


def is_nav_key(event) -> bool:
    """元コードの微調整のショートカットに当たるキー (修飾なしか Shift だけ) か。"""
    if event.key() not in NAV_KEYS:
        return False
    # macOS では矢印キーに KeypadModifier が付くので外して比べる
    mods = int(event.modifiers()) & ~int(QtCore.Qt.KeypadModifier)
    return mods in (int(QtCore.Qt.NoModifier), int(QtCore.Qt.ShiftModifier))


class NavKeyGuard(QtCore.QObject):
    """一覧や入力欄にフォーカスがあるとき、矢印キーをその部品に渡す。

    元コードは矢印キー / PageUp / PageDown (と Shift 付き) を、アプリ全体で効く
    QShortcut (ApplicationShortcut) にして Moving を動かしている。そのままでは
    ブラウザの木で上下キーを押しても行は動かず、どの手順でも Moving が 1 mm ずれる。

    Qt はショートカットを発動する前に、フォーカスのある部品へ ShortcutOverride を
    送り、部品がそれを受け取る (accept) とショートカットを発動せずにキーを部品へ渡す。
    そこで、フォーカスが一覧・入力欄 (NAV_WIDGETS) にある間だけ、その部品に
    フィルタを付けて矢印キーの ShortcutOverride を受け取る。元コードの QShortcut は
    触らないので、3D ビューやボタンにフォーカスがあるときは今までどおり微調整できる。
    フィルタはフォーカスのある 1 つの部品にしか付けない (アプリ全体のフィルタは
    すべてのイベントで Python が呼ばれて重いため)。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._watched: QtWidgets.QWidget | None = None
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._on_focus)
            self._on_focus(None, app.focusWidget())

    @property
    def watched(self):
        return self._watched

    def _on_focus(self, _old, new):
        if new is self._watched:
            return
        if self._watched is not None:
            try:
                self._watched.removeEventFilter(self)
            except RuntimeError:                       # 部品がもう消えていた
                pass
        self._watched = None
        if isinstance(new, NAV_WIDGETS):
            new.installEventFilter(self)
            self._watched = new

    def eventFilter(self, obj, event):                 # noqa: N802
        if event.type() == QtCore.QEvent.ShortcutOverride and obj is self._watched \
                and is_nav_key(event):
            event.accept()                 # ショートカットにせず、キーとして部品に届ける
            return True
        return False


def install_nav_key_guard(window) -> NavKeyGuard:
    parent = window if isinstance(window, QtCore.QObject) else None
    guard = NavKeyGuard(parent)
    window.nav_key_guard = guard
    return guard


def install_series_browser(window, view) -> bool:
    """目のアイコンと結合の元の記録を、メインウィンドウにつなぐ。

    view は SeriesView (木 view.tree を持つ)。元コードが想定と違えば何もしない。
    ブラウザの木 (と一覧・入力欄) で矢印キーが元コードの微調整に取られないようにもする。
    """
    install_nav_key_guard(window)
    panel = getattr(window, "series_panel", None)
    tree = getattr(view, "tree", None)
    boxes = [getattr(window, n, None) for n in ("show_fixed", "show_moving")]
    if panel is None or tree is None:
        log.warning("シリーズ一覧が想定と異なるため、ブラウザの木をつなぎません")
        return False
    if all(isinstance(b, QtWidgets.QAbstractButton) for b in boxes):
        if track_preview_surface(window, lambda: tree.viewport().update()):
            follow_preview_color(window, panel)
        tree.visibility = make_visibility(window)
        for box in boxes:
            box.toggled.connect(lambda *_: tree.viewport().update())
        tabs = getattr(window, "mode_tabs", None)
        signal = getattr(tabs, "currentChanged", None)
        if signal is not None:
            signal.connect(lambda *_: tree.viewport().update())
    else:
        log.warning("表示の切替 (show_fixed / show_moving) が見つからないため、目を出しません")

    original = getattr(window, "_on_merge_done", None)
    if not callable(original):
        log.warning("結合の完了 (_on_merge_done) が見つからないため、結合の元を記録しません")
        return True

    from app.ui.series_panel import ROLE_FIXED, ROLE_MOVING

    def on_merge_done(result):
        # 元コードは結合のあと役割を全部外すので、その前に Fixed / Moving を覚えておく
        fixed, moving = panel.by_role(ROLE_FIXED), panel.by_role(ROLE_MOVING)
        before = {id(e) for e in panel.entries}
        original(result)
        added = [e for e in panel.entries if id(e) not in before]
        if added and getattr(added[-1], "merged", False) and fixed is not None \
                and moving is not None:
            if record_sources(added[-1], [fixed, moving]):
                tree.rebuild()

    # 元コードは結合を始めるときに self._on_merge_done を引くので、インスタンスに置けば効く
    window._on_merge_done = on_merge_done
    return True
