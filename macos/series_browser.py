"""シリーズ一覧を Fusion 360 の「ブラウザ」のような木にする (元コードの一覧は隠すだけ)。

結合の元は結果の meta["mac_sources"]、各行の目印は meta["mac_uid"] に書く (セッションに残る)。
木の項目は元コードの行番号を持ち、選択は両方で同期する。消えた元や 2 回使われた元は灰色で出す。
目で 3D の表示を切り替え、色見本で表示色を選ぶ。畳んだ結果は QSettings に覚える。
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field

from PyQt5 import QtCore, QtGui, QtWidgets

from mac_style import BG, BORDER_STRONG
from series_view import (BADGES, HOVER_BG, SELECTION, TEXT, TEXT_FAINT, TEXT_MUTED, WHITE,
                         _badge, _badge_width, _draw_lines, _rounded, _small_font, entry_status,
                         font_key, wrap_text)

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

TEXT_GHOST = QtGui.QColor("#7a7a80")
BACKGROUND = QtGui.QColor(BG)     # TREE_QSS の地
GUIDE = QtGui.QColor(BORDER_STRONG)

EYE_ON, EYE_OFF, EYE_NONE = "on", "off", "none"

# 一覧 (mac_style の QListWidget) と同じ枠。行の地や選択の色は BrowserDelegate が描く
TREE_QSS = """
QTreeWidget#seriesBrowser { background:transparent; border:none; padding:0; outline:0; }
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
        uid = meta[UID_KEY] = uuid.uuid4().hex
    return uid


def assign_uids(entries) -> list:
    """全行に目印を付け、重なっていれば後の方を付け直す。目印の列を返す。"""
    seen, uids = set(), []
    for entry in entries:
        uid = entry_uid(entry)
        if uid in seen and _meta(entry) is not None:
            del entry.meta[UID_KEY]
            uid = entry_uid(entry)
        seen.add(uid)
        uids.append(uid)
    return uids


def sources_of(entry) -> list:
    """記録された結合の元 [{"uid", "title"}, …]。壊れた記録は飛ばす。"""
    raw = (_meta(entry) or {}).get(SOURCES_KEY)
    if not isinstance(raw, list):
        return []
    return [{"uid": item["uid"], "title": str(item.get("title") or "")} for item in raw
            if isinstance(item, dict) and isinstance(item.get("uid"), str) and item["uid"]]


def record_sources(result, sources) -> bool:
    """結合結果 result に、元になったシリーズ sources を記録する。"""
    meta = _meta(result)
    if meta is None:
        return False
    rec = [{"uid": entry_uid(src), "title": str(getattr(src, "title", ""))}
           for src in sources if src is not None and src is not result]
    if rec:
        meta[SOURCES_KEY] = rec
    return bool(rec)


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

    結合結果の下に記録された元を記録の順に置く。1 つの行は 1 か所にだけ置き (一覧で先の
    結合結果の下)、ほかでは GHOST_ELSEWHERE、一覧に無い元は GHOST_REMOVED にする。
    根は元コードの一覧の順に並べる。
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

    # 深すぎる行は親から外して根に出し、親の下には灰色の参照を残す
    # (parent は is_ancestor で輪にならないので、根からたどれば全部の行に届く)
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
                continue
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
    """行の中の矢印・目・色見本の位置 (描くときもクリックを判定するときも使う)。

    swatch_hit は色見本を押せる範囲 (目の右端の次から名前の手前まで)。
    """
    left = rect.left() + 4 + min(depth, MAX_VISUAL_DEPTH) * INDENT
    top = rect.top()
    chevron = QtCore.QRect(left, top + 4, CHEVRON_W, 20)
    eye = QtCore.QRect(chevron.right() + 1, top + 4, EYE_W, 20)
    swatch = QtCore.QRect(eye.right() + 5, top + 9, SWATCH, SWATCH)
    swatch_hit = QtCore.QRect(eye.right() + 1, top + 4, swatch.right() + 7 - eye.right(), 20)
    return {"chevron": chevron, "eye": eye, "swatch": swatch, "swatch_hit": swatch_hit,
            "text_left": swatch.right() + 8}


def _pt(c, x, y):
    return c + QtCore.QPointF(x, y)


def draw_chevron(p: QtGui.QPainter, rect: QtCore.QRect, expanded: bool, color):
    c = QtCore.QPointF(rect.center()) + QtCore.QPointF(0.5, 0.5)
    p.setPen(QtGui.QPen(color, 1.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap,
                        QtCore.Qt.RoundJoin))
    p.setBrush(QtCore.Qt.NoBrush)
    s = 3.2
    pts = ([(-s, -s / 2), (0, s / 2), (s, -s / 2)] if expanded else
           [(-s / 2, -s), (s / 2, 0), (-s / 2, s)])
    p.drawPolyline(QtGui.QPolygonF([_pt(c, x, y) for x, y in pts]))


def _hover_box(p, rect):
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(HOVER_BG.lighter(130))
    p.drawRoundedRect(QtCore.QRectF(rect).adjusted(1, 1, -1, -1), 4, 4)


def draw_eye(p: QtGui.QPainter, rect: QtCore.QRect, state: str, color, hover=False):
    """目のアイコン。off は斜線付き。none (表示できない) は薄い点だけ。"""
    c = QtCore.QPointF(rect.center()) + QtCore.QPointF(0.5, 0.5)
    if state == EYE_NONE:
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(c, 1.3, 1.3)
        return
    if hover:
        _hover_box(p, rect)
    w, h = 6.5, 3.6
    path = QtGui.QPainterPath()
    path.moveTo(_pt(c, -w, 0))
    path.quadTo(_pt(c, 0, -2 * h), _pt(c, w, 0))
    path.quadTo(_pt(c, 0, 2 * h), _pt(c, -w, 0))
    p.setPen(QtGui.QPen(color, 1.3))
    p.setBrush(QtCore.Qt.NoBrush)
    p.drawPath(path)
    if state == EYE_ON:
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(c, 1.9, 1.9)
    else:
        p.setPen(QtGui.QPen(color, 1.3, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        p.drawLine(_pt(c, -w + 1, h + 1), _pt(c, w - 1, -h - 1))


def draw_swatch(p: QtGui.QPainter, rect: QtCore.QRect, color: QtGui.QColor,
                filled: bool, merged: bool):
    """色見本。結合結果は 2 枚重ねの形にする。"""
    if merged:
        back = QtCore.QRectF(rect.left() + 3, rect.top() - 3, rect.width(), rect.height())
        p.setPen(QtGui.QPen(color.darker(140) if filled else color, 1.2))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRoundedRect(back.adjusted(0.6, 0.6, -0.6, -0.6), 2.5, 2.5)
    p.setPen(QtCore.Qt.NoPen if filled else QtGui.QPen(color, 1.4))
    p.setBrush(color if filled else QtCore.Qt.NoBrush)
    rr = QtCore.QRectF(rect) if filled else QtCore.QRectF(rect).adjusted(0.7, 0.7, -0.7, -0.7)
    p.drawRoundedRect(rr, 2.5, 2.5)


# ---------------------------------------------------------------------------
# 木の部品
# ---------------------------------------------------------------------------
class BrowserDelegate(QtWidgets.QStyledItemDelegate):
    def __init__(self, tree: "BrowserTree"):
        super().__init__(tree)
        self.tree = tree
        self._layouts: dict = {}    # 値 -> 配置 (行の高さを測るたびに折り返すと重い)
        self._pixmaps: dict = {}    # 見た目 -> 行の絵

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

    def layout(self, entry, node, rect) -> dict:
        """名前・札・2 行目の配置 (sizeHint と paint で同じものを使う)。"""
        geo = row_geometry(rect, node.depth)
        loaded = getattr(entry, "volume", None) is not None
        role = getattr(entry, "role", "")
        key = (str(entry.title), entry_status(entry), loaded, role if role in BADGES else "",
               self.tree.is_previewed(entry), font_key(self.tree.font()), geo["text_left"],
               rect.right())
        lay = self._layouts.get(key)
        if lay is None:
            if len(self._layouts) > 2048:
                self._layouts.clear()
            lay = self._layouts[key] = self._measure(*key[:5], key[6], key[7])
        return dict(lay, geo=geo, key=key)

    def _measure(self, title, status, loaded, role, previewed, left, rect_right) -> dict:
        base = QtGui.QFont(self.tree.font())
        title_font = QtGui.QFont(base)
        title_font.setWeight(QtGui.QFont.DemiBold if loaded else QtGui.QFont.Normal)
        small = _small_font(base)
        inner_right = right = rect_right - 6
        badges = []
        for text in ([BADGES[role]] if role else []) + ([BADGES["preview"]] if previewed else []):
            right -= _badge_width(text, small)
            badges.append((text, right))
            right -= 6
        title_lines = wrap_text(title, title_font, right - left)
        status_lines = wrap_text(status, small, inner_right - left)
        step = QtGui.QFontMetrics(title_font).lineSpacing()
        title_h = max(len(title_lines) * step, 18)
        status_h = len(status_lines) * QtGui.QFontMetrics(small).lineSpacing()
        return {"title_font": title_font, "small": small, "badges": badges,
                "title_lines": title_lines, "status_lines": status_lines,
                "title_width": right - left, "status_width": inner_right - left,
                "title_height": title_h, "title_step": step,
                "height": max(ROW_HEIGHT, 1 + 4 + title_h + 1 + status_h + 5 + 1)}

    def paint(self, painter, option, index):
        node = index.data(NODE_ROLE)
        if node is None:
            return super().paint(painter, option, index)
        # 行ごとの絵を覚えておき、見た目が同じならそのまま貼る (描くたびに全部描くと重い)
        rect = option.rect
        local = QtCore.QRect(0, 0, rect.width(), rect.height())
        dpr = painter.device().devicePixelRatioF()
        tree = self.tree
        entry = None if node.row is None else tree.panel.entry(node.row)
        if entry is not None:
            item = tree.itemFromIndex(index)
            state, toggle, _tip = tree.eye_state(entry)
            lay = self.layout(entry, node, local)
            flags = (bool(option.state & QtWidgets.QStyle.State_Selected),
                     bool(option.state & QtWidgets.QStyle.State_MouseOver),
                     bool(item is not None and item.childCount()),
                     bool(item is not None and item.isExpanded()), state,
                     toggle is not None and tree.hover_part == ("eye", node.row),
                     tree.hover_part == ("swatch", node.row), tuple(tree.color(entry)),
                     bool(getattr(entry, "merged", False)))
            key = (lay["key"], flags)
        else:
            key = (node.row, node.title, node.ghost, font_key(tree.font()))
        key += (node.depth, local.width(), local.height(), dpr)
        pixmap = self._pixmaps.get(key)
        if pixmap is None:
            if len(self._pixmaps) > 160:
                self._pixmaps.clear()
            pixmap = QtGui.QPixmap(QtCore.QSize(round(local.width() * dpr),
                                                round(local.height() * dpr)))
            pixmap.setDevicePixelRatio(dpr)
            pixmap.fill(BACKGROUND)
            p = QtGui.QPainter(pixmap)
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            self._paint_guides(p, local, node)
            if node.row is None:
                self._paint_ghost(p, local, node)
            elif entry is not None:
                self._paint_entry(p, local, node, entry, lay, *flags)
            p.end()
            self._pixmaps[key] = pixmap
        painter.drawPixmap(rect.topLeft(), pixmap)
        if node.depth > 0:          # 縦線が上の行へ半ピクセルはみ出す分 (元の描き方と同じ色)
            painter.save()
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.translate(rect.topLeft())
            painter.setClipRect(QtCore.QRect(0, -1, local.width(), 1), QtCore.Qt.IntersectClip)
            self._paint_guides(painter, local, node)
            painter.restore()

    def _paint_guides(self, p, rect, node):
        """親子をつなぐ細い縦線 (字下げの段ごと)。"""
        if node.depth <= 0:
            return
        p.setPen(QtGui.QPen(GUIDE, 1))
        for d in range(min(node.depth, MAX_VISUAL_DEPTH)):
            x = rect.left() + 4 + d * INDENT + CHEVRON_W // 2
            p.drawLine(x, rect.top(), x, rect.bottom())

    def _paint_entry(self, p, rect, node, entry, lay, selected, hover, has_children, expanded,
                     state, eye_hover, swatch_hover, color, merged):
        geo = lay["geo"]
        if selected or hover:
            _rounded(p, QtCore.QRect(geo["chevron"].left() - 2, rect.top() + 1,
                                     rect.right() - geo["chevron"].left(), rect.height() - 2),
                     5, SELECTION if selected else HOVER_BG)
        if has_children:
            draw_chevron(p, geo["chevron"], expanded, WHITE if selected else TEXT_MUTED)
        eye_color = (WHITE if selected and state == EYE_ON
                     else TEXT if state == EYE_ON else TEXT_FAINT)
        draw_eye(p, geo["eye"], state, eye_color, hover=eye_hover)
        loaded = getattr(entry, "volume", None) is not None
        if swatch_hover:
            _hover_box(p, geo["swatch_hit"])
        draw_swatch(p, geo["swatch"], QtGui.QColor.fromRgbF(*color), loaded, merged)
        for text, x in lay["badges"]:
            _badge(p, text, x, rect.top() + 6, lay["small"])

        left = geo["text_left"]
        p.setPen(WHITE if selected else (TEXT if loaded else TEXT_MUTED))
        top = rect.top() + 5
        if len(lay["title_lines"]) == 1:
            top += max(0, (18 - lay["title_step"]) // 2)
        _draw_lines(p, lay["title_lines"], lay["title_font"], left, top, lay["title_width"])
        p.setPen(QtGui.QColor("#c9c9cd") if selected else TEXT_FAINT)
        _draw_lines(p, lay["status_lines"], lay["small"], left,
                    rect.top() + 5 + lay["title_height"] + 1, lay["status_width"])

    def _paint_ghost(self, p, rect, node):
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
        note_w = QtGui.QFontMetrics(small).horizontalAdvance(note)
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
        menu.addAction(color_icon(rgb, 14), name).setData(tuple(rgb))
    menu.addSeparator()
    menu.addAction("その他の色…").setData(COLOR_CUSTOM)
    reset = menu.addAction("既定に戻す")
    reset.setData(COLOR_RESET)
    reset.setEnabled(getattr(entry, "color", None) is not None)
    return menu


def apply_color(panel, row: int, color) -> bool:
    """row の表示色を color (None は既定) にする。元コードの _apply_color と同じく
    refresh のあと color_changed を出す (3D の面はメッシュを作り直さずに塗られる)。"""
    entry = panel.entry(row)
    if entry is None or entry.color == color:
        return False
    entry.color = color
    panel.refresh()
    signal = getattr(panel, "color_changed", None)
    if signal is not None:
        signal.emit(row)
    return True


class BrowserTree(QtWidgets.QTreeWidget):
    """元コードの一覧の行を木に並べて見せる。選択は元コードの一覧と同期する。

    color(entry) と is_previewed(entry) は SeriesView から渡される (無ければ元コードの色と下見)。
    """

    def __init__(self, panel, settings=None, color_fn=None, is_previewed=None):
        super().__init__()
        self.panel = panel
        self._settings = settings
        self.color = color_fn or self._own_color
        self.is_previewed = is_previewed or self._own_preview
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

    def _own_color(self, entry):
        from app.ui.series_panel import color_for_key
        return color_for_key(entry, self.panel.display_key(entry))

    def _own_preview(self, entry) -> bool:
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
            item = parent = it.value()
            while parent.parent() is not None and parent.parent().isExpanded():
                parent = parent.parent()
            node = item.data(0, NODE_ROLE)
            if parent.parent() is None and node is not None:
                rows.append(node.row)
            it += 1
        return rows

    # -- 作り直し ----------------------------------------------------------------
    def rebuild(self):
        roots = build_tree(list(self.panel.entries))
        self._syncing = True
        try:
            scroll = self.verticalScrollBar().value()
            self.clear()
            self._items = {}
            for node in roots:
                self.addTopLevelItem(self._make_item(node))
            for node in iter_nodes(roots):
                if node.row is not None and node.children:
                    self._items[node.row].setExpanded(node.uid not in self._collapsed)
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
            # 選べないうえ今の行にもならない (なると一覧の選択と食い違い、
            # 削除などのボタンが前に選んでいた行に効く)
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
        # 畳まれた中の行を選んだら開いて見せる。覚えている状態は変えない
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
        if row is None or row < 0 or row == self.panel.list.currentRow():
            return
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
        node = item.data(0, NODE_ROLE)
        if self._syncing or node is None or node.row is None:
            return
        if expanded:
            self._collapsed.discard(node.uid)
        else:
            self._collapsed.add(node.uid)
            # 選んでいる行を畳んで隠したら、畳んだ行を選ぶ (隠れた行にボタンが効かないように)
            ancestor = self.currentItem()
            ancestor = ancestor.parent() if ancestor is not None else None
            while ancestor is not None and ancestor is not item:
                ancestor = ancestor.parent()
            if ancestor is item:
                self.setCurrentItem(item)
        if self._settings is not None:
            # ほかのセッションの行も覚えておく。多すぎたら今の一覧に無いものを捨てる
            if len(self._collapsed) > MAX_REMEMBERED:
                self._collapsed &= {entry_uid(e) for e in self.panel.entries}
            self._settings.setValue(COLLAPSED_KEY, sorted(self._collapsed))

    # -- マウス ---------------------------------------------------------------------
    def part_at(self, pos: QtCore.QPoint):
        """pos (viewport 座標) が指す部分: ("chevron" | "eye" | "swatch" | "row", item) か None。"""
        item = self.itemAt(pos)
        node = item.data(0, NODE_ROLE) if item is not None else None
        if node is None:
            return None
        geo = row_geometry(self.visualItemRect(item), node.depth)
        if item.childCount() and geo["chevron"].adjusted(-2, -4, 0, 4).contains(pos):
            return "chevron", item
        for part in ("eye", "swatch_hit"):
            if node.row is not None and geo[part].adjusted(0, -4, 0, 4).contains(pos):
                return part.replace("_hit", ""), item
        return "row", item

    def _click_part(self, pos) -> bool:
        hit = self.part_at(pos)
        if hit is None or hit[0] == "row":
            return False
        part, item = hit
        node = item.data(0, NODE_ROLE)
        if part == "chevron":
            item.setExpanded(not item.isExpanded())
        elif part == "eye":
            toggle = self.eye_state(self.panel.entry(node.row))[1]
            if toggle is not None:
                toggle()
                self.viewport().update()
        else:
            rect = row_geometry(self.visualItemRect(item), node.depth)["swatch_hit"]
            self.choose_color(node.row, self.viewport().mapToGlobal(rect.bottomLeft()))
        return True                       # 目や色見本を押しても選択は変えない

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
        # 元コードの refresh で木が作り直されても、押した行が見えている位置のままにする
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
        # 矢印や目を素早く 2 回押したときは 2 回目も同じ操作、色見本は読み込みにしない
        hit = self.part_at(event.pos()) if event.button() == QtCore.Qt.LeftButton else None
        if hit is not None and hit[0] != "row":
            if hit[0] != "swatch":
                self._click_part(event.pos())
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):                           # noqa: N802
        hit = self.part_at(event.pos())
        part = None
        if hit is not None and hit[0] in ("eye", "swatch"):
            part = (hit[0], hit[1].data(0, NODE_ROLE).row)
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
        if event.type() != QtCore.QEvent.ToolTip:
            return super().viewportEvent(event)
        text = self.tooltip_at(event.pos())
        if text:
            QtWidgets.QToolTip.showText(event.globalPos(), text, self.viewport())
        else:
            QtWidgets.QToolTip.hideText()
        return True

    def tooltip_at(self, pos) -> str:
        hit = self.part_at(pos)
        if hit is None:
            return ""
        part, item = hit
        node = item.data(0, NODE_ROLE)
        if node.row is None:
            where = "一覧からは削除済み" if node.ghost == GHOST_REMOVED else "別の結合結果の下にある"
            return f"{node.title}\nこの結合に使ったシリーズ ({where})"
        entry = self.panel.entry(node.row)
        if entry is None:
            return ""
        if part == "eye":
            return self.eye_state(entry)[2]
        if part != "row":
            return "表示色を変える" if part == "swatch" else "結合に使ったシリーズを表示 / 畳む"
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

    def changed():
        if on_change is not None:
            on_change()

    def wrapped_set(role, *args, **kwargs):
        result = set_surface(role, *args, **kwargs)
        if role == PREVIEW_KEY:
            has = getattr(viewer, "has", None)
            # 空の面は置かれない
            window._mac_preview_shown = (None if callable(has) and not has(PREVIEW_KEY)
                                         else getattr(window, "_preview_entry", None))
            if callable(set_visible):
                window._mac_preview_visible = True       # 新しい面は見えている
            changed()
        return result

    def wrapped_remove(role, *args, **kwargs):
        result = remove_surface(role, *args, **kwargs)
        if role == PREVIEW_KEY:
            window._mac_preview_shown = None
            changed()
        return result

    # clear() は self.remove_surface を引くので、インスタンスに置けばそれも通る
    viewer.set_surface = wrapped_set
    viewer.remove_surface = wrapped_remove

    if callable(set_visible):
        # プレビューの面が見えているか (元コードはモードの切替と面を作り終えたときに出し入れする)
        window._mac_preview_visible = True

        def wrapped_visible(role, visible, *args, **kwargs):
            result = set_visible(role, visible, *args, **kwargs)
            if role == PREVIEW_KEY:
                window._mac_preview_visible = bool(visible)
                changed()
            return result

        viewer.set_visible = wrapped_visible
    return True


def follow_preview_color(window, panel) -> bool:
    """表示色が変わったら、プレビューの面を実際に置かれているシリーズの色で塗り直す。

    元コードは _preview_entry の色で塗るが、面を作るのを中断すると _preview_entry は
    置かれた面とは別のシリーズを指す (track_preview_surface)。元コードの処理のあとに直す。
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
        window.viewer3d.set_visible(PREVIEW_KEY,
                                    not getattr(window, "_mac_preview_visible", True))

    def visibility(entry):
        if getattr(window, "preview_mode", False):
            shown = getattr(window, "_mac_preview_shown", None)
            if not hasattr(window, "_mac_preview_shown"):     # 面を追えないときは元コードの値
                shown = getattr(window, "_preview_entry", None)
            if shown is None or entry is not shown:
                return EYE_NONE, None, "プレビューでは選んだ 1 件だけを表示する"
            visible = getattr(window, "_mac_preview_visible", None)
            if visible is None:                               # 出し入れを追えない
                return EYE_ON, None, "プレビューで表示中"
            return (EYE_ON if visible else EYE_OFF), toggle_preview, \
                "プレビューを 3D に表示する / 隠す"
        box = {ROLE_FIXED: getattr(window, "show_fixed", None),
               ROLE_MOVING: getattr(window, "show_moving", None)}.get(entry.role)
        if box is None:
            return EYE_NONE, None, "Fixed か Moving にすると 3D に表示される"
        return (EYE_ON if box.isChecked() else EYE_OFF,
                box.toggle if box.isEnabled() else None, "3D に表示する / 隠す")

    return visibility


# 元コードが Moving の微調整に使う矢印キー (MainWindow._install_shortcuts)
NAV_KEYS = frozenset((QtCore.Qt.Key_Left, QtCore.Qt.Key_Right, QtCore.Qt.Key_Up,
                      QtCore.Qt.Key_Down, QtCore.Qt.Key_PageUp, QtCore.Qt.Key_PageDown))
# これらか、arrowKeys の印を付けた部品にフォーカスがあるときは、矢印キーをその部品自身の操作に使う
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

    元コードは矢印キーをアプリ全体の QShortcut にして Moving を動かすので、そのままでは
    木で上下キーを押すと Moving が動く。フォーカスのある NAV_WIDGETS の 1 つにだけ
    フィルタを付け、矢印キーの ShortcutOverride を受け取って部品へ渡す
    (元コードの QShortcut は触らない。アプリ全体のフィルタは重いので使わない)。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.watched: QtWidgets.QWidget | None = None
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._on_focus)
            self._on_focus(None, app.focusWidget())

    def _on_focus(self, _old, new):
        if new is self.watched:
            return
        if self.watched is not None:
            try:
                self.watched.removeEventFilter(self)
            except RuntimeError:                       # 部品がもう消えていた
                pass
        self.watched = None
        if isinstance(new, NAV_WIDGETS) or (new is not None and new.property("arrowKeys")):
            new.installEventFilter(self)
            self.watched = new

    def eventFilter(self, obj, event):                 # noqa: N802
        if event.type() == QtCore.QEvent.ShortcutOverride and obj is self.watched \
                and is_nav_key(event):
            event.accept()                 # ショートカットにせず、キーとして部品に届ける
            return True
        return False


def install_series_browser(window, view) -> bool:
    """目のアイコンと結合の元の記録を、メインウィンドウにつなぐ (view は SeriesView)。

    元コードが想定と違えば何もしない。矢印キーが一覧や入力欄で微調整に取られないようにもする。
    """
    window.nav_key_guard = NavKeyGuard(window if isinstance(window, QtCore.QObject) else None)
    panel = getattr(window, "series_panel", None)
    tree = getattr(view, "tree", None)
    boxes = [getattr(window, n, None) for n in ("show_fixed", "show_moving")]
    if panel is None or tree is None:
        log.warning("シリーズ一覧が想定と異なるため、ブラウザの木をつなぎません")
        return False

    def update_tree(*_):
        tree.viewport().update()

    if all(isinstance(b, QtWidgets.QAbstractButton) for b in boxes):
        if track_preview_surface(window, update_tree):
            follow_preview_color(window, panel)
        tree.visibility = make_visibility(window)
        for box in boxes:
            box.toggled.connect(update_tree)
        signal = getattr(getattr(window, "mode_tabs", None), "currentChanged", None)
        if signal is not None:
            signal.connect(update_tree)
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
                and moving is not None and record_sources(added[-1], [fixed, moving]):
            tree.rebuild()

    # 元コードは結合を始めるときに self._on_merge_done を引くので、インスタンスに置けば効く
    window._on_merge_done = on_merge_done
    return True
