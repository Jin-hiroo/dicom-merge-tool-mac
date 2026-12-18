"""作業の手順タブと、畳める左右のパネル (Fusion 360 の作業スペースのような画面)。

元コードは右側にセグメント・位置合わせ・結合/書出しのパネルを縦に積み、
3D ビューの上に「位置合わせ / プレビュー」のタブを置いていた。たまにしか使わない
人には、どれから触ればよいのかが分かりにくく、3D ビューも狭かった。

ここでは次のように組み替える (元コードの部品はそのまま使い、置き場所だけ変える)。

1. ウィンドウの最上段に手順のタブを並べる (Fusion の SOLID / SURFACE … の列)。
   読込 → セグメント → 位置合わせ → 結合・書出し。選んだ手順の道具だけを右側に出す。
   まだ使えない手順 (Fixed / Moving が決まる前の位置合わせなど) は薄く表示し、
   理由をツールチップに出す。理由の文は MacMainWindow._why_disabled を使う。
   押しても切り替えず、理由をステータスバーに出す。前の手順へはいつでも戻れる。
2. 左 (シリーズ一覧) と右 (道具) のパネルは見出しの « / » で畳める。畳んだ側は
   手順タブの列の端に開くボタンが出る。畳んだ状態は QSettings に残す。

元コードの「位置合わせ / プレビュー」のタブ (mode_tabs) との関係:
手順は「何をするか」、mode_tabs は「3D に何を出すか」で、別の軸になっている。
プレビュー (選んだ 1 件だけを表示) はどの手順でも中身の確認に役立つ一方、
元コードはプレビュー中に役割 (Fixed / Moving) のボタンを隠すので、手順に
固定で結び付けると読込の手順で Fixed / Moving を決められなくなる。そこで、

- mode_tabs は隠し、手順タブの列の右端に「プレビュー」の切替ボタンを置く。
  ボタンは mode_tabs.setCurrentIndex を呼ぶだけで、モードの切り替えは元コードの
  on_mode_changed (currentChanged に繋がっている) がこれまでどおり行う。
- 位置合わせの手順はプレビューでは意味がないので、選ぶとプレビューを切る。
  位置合わせの手順にいるときにプレビューを入れたら、読込の手順に移る。
- 結合・書出しはプレビュー中でも選べる (元コードはプレビュー中、表示中の 1 件を
  書き出す。結合のボタンは元コードが隠す)。

手順の可否を決めるとき「処理中」は理由にしない。メッシュを作るたびに手順タブが
薄くなったり戻ったりしてちらつくため。処理中は元コードが各パネルを押せなくする。
"""
from __future__ import annotations

import logging

from PyQt5 import QtCore, QtGui, QtWidgets

from mac_style import ACCENT, TEXT, TEXT_DISABLED, TEXT_MUTED, _repolish

log = logging.getLogger("head3Dv1")

# (キー, 表示名, 説明)。説明はツールチップに出す
STEPS = (
    ("load", "読込", "DICOM フォルダを追加してシリーズを読み込み、Fixed / Moving を決める"),
    ("segment", "セグメント", "骨などを取り出す HU 閾値を決める"),
    ("align", "位置合わせ", "Moving を動かして Fixed に重ねる"),
    ("merge", "結合・書出し", "重ねた 2 つを 1 つにまとめ、STL / DICOM に書き出す"),
)
STEP_KEYS = tuple(key for key, _, _ in STEPS)
STEP_NAMES = {key: name for key, name, _ in STEPS}
STEP_TIPS = {key: tip for key, _, tip in STEPS}

# 元コードのパネル (MainWindow の属性名)。読込の手順はこのモジュールの LoadPanel
STEP_PANELS = {"segment": "segment_panel", "align": "align_panel", "merge": "merge_panel"}

NEED_LOADED = "シリーズを読み込むと使えます。"
NEED_PREVIEW = "プレビューするシリーズを一覧で選ぶと使えます。"
PREVIEW_TIP = ("選んだ 1 件だけを表示して中身を確かめる。\n"
               "もう一度押すと Fixed / Moving の表示に戻る。")

SETTINGS_LEFT = "layout/left_collapsed"
SETTINGS_RIGHT = "layout/right_collapsed"

RIGHT_MIN_WIDTH = 320
RIGHT_MAX_WIDTH = 420


# ---------------------------------------------------------------------------
# 純粋な判定 (テストしやすいよう Qt に依存しない)
# ---------------------------------------------------------------------------
def step_reasons(has_loaded: bool, fixed, moving, preview_mode: bool, why_disabled,
                 preview_target=None) -> dict:
    """手順ごとの「使えない理由」。空文字なら使える。

    ``why_disabled`` は MainWindow._why_disabled と同じ引数を取る関数。
    ``preview_target`` はプレビューで表示しているシリーズ (元コードの _export_target)。
    処理中 (busy) は理由にしない (モジュールの説明を参照)。
    """
    reasons = {
        "load": "",
        "segment": "" if has_loaded else NEED_LOADED,
        "align": why_disabled(fixed, moving, False, need_moving=True),
    }
    if preview_mode:
        # プレビュー中は表示している 1 件を書き出せる
        if not has_loaded:
            reasons["merge"] = NEED_LOADED
        elif preview_target is None or not getattr(preview_target, "loaded", False):
            reasons["merge"] = NEED_PREVIEW
        else:
            reasons["merge"] = ""
    else:
        # 結合には Moving も要るが、Fixed だけでも書き出しはできる
        reasons["merge"] = why_disabled(fixed, moving, False, need_moving=False)
    return reasons


def load_hint(n_entries: int, n_loaded: int, fixed, moving) -> str:
    """読込の手順で、次にすることを 1 行で返す。"""
    if n_entries == 0:
        return "DICOM フォルダを追加してください。"
    if n_loaded == 0:
        return "一覧のシリーズを読み込んでください (ダブルクリック)。"
    if fixed is None:
        return "読み込んだシリーズを Fixed にしてください。"
    if moving is None:
        return "もう 1 つを Moving にすると位置合わせができます。"
    return "準備ができました。次はセグメントです。"


def next_step(key: str) -> str | None:
    i = STEP_KEYS.index(key)
    return STEP_KEYS[i + 1] if i + 1 < len(STEP_KEYS) else None


def settings_bool(value) -> bool:
    """QSettings の値を bool にする (保存先によっては "true" / "false" の文字で返る)。"""
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes")
    return bool(value)


# ---------------------------------------------------------------------------
# 小さな絵 (手順の印)
# ---------------------------------------------------------------------------
ICON_PX = 16


def _paint_icon(painter: QtGui.QPainter, key: str, color: QtGui.QColor):
    pen = QtGui.QPen(color, 1.5)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    pen.setCapStyle(QtCore.Qt.RoundCap)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.NoBrush)
    P = QtCore.QPointF
    if key == "load":                       # フォルダ
        path = QtGui.QPainterPath(P(2, 4))
        for x, y in ((6, 4), (7.5, 5.5), (14, 5.5), (14, 13), (2, 13)):
            path.lineTo(x, y)
        path.closeSubpath()
        painter.drawPath(path)
    elif key == "segment":                  # 半分を塗った丸 (閾値)
        rect = QtCore.QRectF(2.5, 2.5, 11, 11)
        painter.drawEllipse(rect)
        painter.setBrush(color)
        painter.drawPie(rect, 90 * 16, 180 * 16)
    elif key == "align":                    # 上下左右の矢印
        painter.drawLine(P(8, 2), P(8, 14))
        painter.drawLine(P(2, 8), P(14, 8))
        for a, b, c in (((6, 4), (8, 2), (10, 4)), ((6, 12), (8, 14), (10, 12)),
                        ((4, 6), (2, 8), (4, 10)), ((12, 6), (14, 8), (12, 10))):
            painter.drawPolyline(QtGui.QPolygonF([P(*a), P(*b), P(*c)]))
    elif key == "merge":                    # 重なった 2 つの四角
        painter.drawRoundedRect(QtCore.QRectF(2, 2, 8, 8), 1.5, 1.5)
        painter.setBrush(color)
        painter.drawRoundedRect(QtCore.QRectF(6, 6, 8, 8), 1.5, 1.5)
    elif key == "preview":                  # 目
        path = QtGui.QPainterPath(P(1.5, 8))
        path.quadTo(P(8, 1.5), P(14.5, 8))
        path.quadTo(P(8, 14.5), P(1.5, 8))
        painter.drawPath(path)
        painter.setBrush(color)
        painter.drawEllipse(P(8, 8), 2.2, 2.2)


def step_icon(key: str) -> QtGui.QIcon:
    """手順の印。選んでいるときは白、普段は控えめな色、使えないときは薄く。"""
    icon = QtGui.QIcon()
    for color, mode, state in ((TEXT_MUTED, QtGui.QIcon.Normal, QtGui.QIcon.Off),
                               ("#ffffff", QtGui.QIcon.Normal, QtGui.QIcon.On),
                               (TEXT, QtGui.QIcon.Active, QtGui.QIcon.Off),
                               ("#ffffff", QtGui.QIcon.Active, QtGui.QIcon.On),
                               (TEXT_DISABLED, QtGui.QIcon.Disabled, QtGui.QIcon.Off),
                               (TEXT_DISABLED, QtGui.QIcon.Disabled, QtGui.QIcon.On)):
        for scale in (1, 2):
            pixmap = QtGui.QPixmap(ICON_PX * scale, ICON_PX * scale)
            pixmap.fill(QtCore.Qt.transparent)
            painter = QtGui.QPainter(pixmap)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.scale(scale, scale)
            _paint_icon(painter, key, QtGui.QColor(color))
            painter.end()
            pixmap.setDevicePixelRatio(scale)
            icon.addPixmap(pixmap, mode, state)
    return icon


def dimmed_icon(key: str) -> QtGui.QIcon:
    """薄く表示する手順の印 (押せるボタンのまま、絵だけ薄くする)。"""
    icon = QtGui.QIcon()
    for scale in (1, 2):
        pixmap = QtGui.QPixmap(ICON_PX * scale, ICON_PX * scale)
        pixmap.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.scale(scale, scale)
        _paint_icon(painter, key, QtGui.QColor(TEXT_DISABLED))
        painter.end()
        pixmap.setDevicePixelRatio(scale)
        icon.addPixmap(pixmap)
    return icon


# ---------------------------------------------------------------------------
# 部品
# ---------------------------------------------------------------------------
def _flag(widget: QtWidgets.QWidget, name: str, value):
    if widget.property(name) != value:
        widget.setProperty(name, value)
        _repolish(widget)


class PaneHeader(QtWidgets.QWidget):
    """パネルの見出しの帯 (文字と、畳むボタン)。"""

    collapse_requested = QtCore.pyqtSignal()

    def __init__(self, title: str, arrow: str, tip: str, parent=None):
        super().__init__(parent)
        self.setObjectName("paneHeader")
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(10, 0, 4, 0)
        row.setSpacing(4)
        self.label = QtWidgets.QLabel(title)
        self.label.setObjectName("paneTitle")
        self.button = QtWidgets.QToolButton()
        self.button.setObjectName("paneCollapse")
        self.button.setText(arrow)
        self.button.setToolTip(tip)
        self.button.setAutoRaise(True)
        self.button.setCursor(QtCore.Qt.PointingHandCursor)
        self.button.clicked.connect(self.collapse_requested)
        row.addWidget(self.label, 1)
        row.addWidget(self.button)
        self.setFixedHeight(28)

    def set_title(self, title: str):
        self.label.setText(title)


class LoadPanel(QtWidgets.QWidget):
    """読込の手順の道具: フォルダの追加と、選んでいるシリーズ・役割のまとめ。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QtWidgets.QVBoxLayout(self)
        # 元コードのパネル (枠の余白 + レイアウトの余白) と中身の位置を揃える
        layout.setContentsMargins(19, 19, 19, 10)
        layout.setSpacing(6)

        self.add_btn = QtWidgets.QPushButton("＋ DICOM フォルダを追加…")
        self.add_btn.setToolTip("DICOM フォルダを選んで、中のシリーズを一覧に並べる")
        self.add_btn.setProperty("primary", True)
        layout.addWidget(self.add_btn)

        self.hint = QtWidgets.QLabel()
        self.hint.setObjectName("stepHint")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)

        layout.addSpacing(6)
        layout.addWidget(self._section("選択中のシリーズ"))
        self.title = QtWidgets.QLabel("なし")
        self.title.setObjectName("loadTitle")
        self.title.setWordWrap(True)
        self.detail = QtWidgets.QLabel()
        self.detail.setObjectName("loadDetail")
        self.detail.setWordWrap(True)
        layout.addWidget(self.title)
        layout.addWidget(self.detail)

        layout.addSpacing(6)
        layout.addWidget(self._section("役割"))
        form = QtWidgets.QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(4)
        self.fixed_label = QtWidgets.QLabel()
        self.moving_label = QtWidgets.QLabel()
        for label in (self.fixed_label, self.moving_label):
            label.setWordWrap(True)
        form.addRow(self._role_name("Fixed"), self.fixed_label)
        form.addRow(self._role_name("Moving"), self.moving_label)
        layout.addLayout(form)

    @staticmethod
    def _section(text: str) -> QtWidgets.QLabel:
        label = QtWidgets.QLabel(text)
        label.setObjectName("sectionLabel")
        return label

    @staticmethod
    def _role_name(text: str) -> QtWidgets.QLabel:
        label = QtWidgets.QLabel(text)
        label.setObjectName("roleName")
        return label

    def update_state(self, entries, current, fixed, moving):
        loaded = sum(1 for e in entries if getattr(e, "loaded", False))
        self.hint.setText(load_hint(len(entries), loaded, fixed, moving))
        if current is None:
            self.title.setText("なし")
            self.detail.setText("")
        else:
            self.title.setText(str(getattr(current, "title", "")))
            detail = current.detail() if hasattr(current, "detail") else ""
            self.detail.setText(detail)
        for label, entry in ((self.fixed_label, fixed), (self.moving_label, moving)):
            label.setText(entry.title if entry is not None else "未設定")
            _flag(label, "unset", entry is None)


# ---------------------------------------------------------------------------
class WorkflowSteps(QtCore.QObject):
    """手順タブ・右の道具パネル・左右の畳み込みをまとめて扱う。"""

    step_changed = QtCore.pyqtSignal(str)

    def __init__(self, window, splitter: QtWidgets.QSplitter, left: QtWidgets.QWidget,
                 old_right: QtWidgets.QWidget):
        super().__init__(window)
        self.window = window
        self.splitter = splitter
        self.left = left
        self.current = "load"
        self.reasons = {key: "" for key in STEP_KEYS}
        self._widths: dict[str, int] = {}    # 畳む前の幅 (開くときに戻す)
        self._mode_index = self._find_mode_indices()

        self.bar = self._build_bar()
        self.load_panel = LoadPanel()
        self.load_panel.add_btn.clicked.connect(window.series_panel.add_folder_requested)
        self.right = self._build_right()
        self._build_left_header()

        index = splitter.indexOf(old_right)
        splitter.replaceWidget(index, self.right)
        old_right.hide()
        old_right.deleteLater()
        splitter.setCollapsible(splitter.indexOf(self.right), False)
        splitter.setCollapsible(splitter.indexOf(self.left), False)

        mode_tabs = getattr(window, "mode_tabs", None)
        if isinstance(mode_tabs, QtWidgets.QTabBar):
            from mac_controls import keep_hidden
            keep_hidden(mode_tabs)
            mode_tabs.currentChanged.connect(self._sync_preview_button)

        self._install_undo_shortcuts()
        self._hook_refresh()
        self._restore_collapsed()
        self._show_step(self.current)
        self.refresh()

    # -- 位置合わせの「元に戻す」 ----------------------------------------------
    def _install_undo_shortcuts(self):
        """位置合わせの手順を出していなくても Cmd+Z / Cmd+Shift+Z を効かせる。

        元コードでは「元に戻す」「やり直す」ボタンにショートカットが付いているが、
        ボタンが隠れると効かなくなる。一方、矢印キーでの移動はアプリ全体で効くので、
        ほかの手順で動かしたものを戻せなくなる。ボタンが見えない間だけ、窓に付けた
        同じショートカットでボタンを押す (両方が有効だと Qt はどちらも動かさない)。
        """
        panel = self.window.align_panel
        self._undo_shortcuts = []
        for name, keys in (("undo_btn", QtGui.QKeySequence.Undo),
                           ("redo_btn", QtGui.QKeySequence.Redo)):
            button = getattr(panel, name, None)
            if button is None:
                continue
            shortcut = QtWidgets.QShortcut(QtGui.QKeySequence(keys), self.window)
            shortcut.setContext(QtCore.Qt.WindowShortcut)
            shortcut.activated.connect(
                lambda b=button: b.animateClick() if b.isEnabled() else None)
            self._undo_shortcuts.append(shortcut)
        self._sync_undo_shortcuts()

    def _sync_undo_shortcuts(self):
        align_shown = self.current == "align" and not self.right.isHidden()
        for shortcut in getattr(self, "_undo_shortcuts", []):
            shortcut.setEnabled(not align_shown)

    # -- 元コードのモード ----------------------------------------------------
    def _find_mode_indices(self) -> dict | None:
        try:
            from app.ui.main_window import MODE_ALIGN, MODE_PREVIEW, MODE_TABS
        except ImportError:
            return None
        modes = [mode for _, mode in MODE_TABS]
        if MODE_ALIGN not in modes or MODE_PREVIEW not in modes:
            return None
        tabs = getattr(self.window, "mode_tabs", None)
        if not isinstance(tabs, QtWidgets.QTabBar) or tabs.count() != len(modes):
            return None
        return {"align": modes.index(MODE_ALIGN), "preview": modes.index(MODE_PREVIEW)}

    @property
    def preview_mode(self) -> bool:
        return bool(getattr(self.window, "preview_mode", False))

    def set_preview(self, on: bool):
        """元コードの mode_tabs を切り替える (モードの処理は元コードが行う)。"""
        if self._mode_index is None or on == self.preview_mode:
            self._sync_preview_button()
            return
        self.window.mode_tabs.setCurrentIndex(self._mode_index["preview" if on else "align"])

    def _sync_preview_button(self, *_):
        button = getattr(self, "preview_btn", None)
        if button is None:
            return
        on = self.preview_mode
        if button.isChecked() != on:
            button.blockSignals(True)
            button.setChecked(on)
            button.blockSignals(False)
        if on and self.current == "align":
            self.select("load")
        self.refresh()

    def _on_preview_clicked(self, checked: bool):
        self.set_preview(checked)

    # -- 組み立て ------------------------------------------------------------
    def _build_bar(self) -> QtWidgets.QWidget:
        bar = QtWidgets.QWidget()
        bar.setObjectName("stepBar")
        bar.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        row = QtWidgets.QHBoxLayout(bar)
        row.setContentsMargins(6, 0, 6, 0)
        row.setSpacing(0)

        self.open_left_btn = self._edge_button("»", "シリーズ一覧を開く")
        self.open_left_btn.clicked.connect(lambda: self.set_left_collapsed(False))
        row.addWidget(self.open_left_btn)

        self.group = QtWidgets.QButtonGroup(bar)
        self.group.setExclusive(True)
        self.buttons: dict[str, QtWidgets.QToolButton] = {}
        for i, (key, name, _tip) in enumerate(STEPS):
            if i:
                arrow = QtWidgets.QLabel("›")
                arrow.setObjectName("stepArrow")
                row.addWidget(arrow)
            button = QtWidgets.QToolButton()
            button.setObjectName("stepButton")
            button.setText(name)
            button.setIcon(step_icon(key))
            button.setIconSize(QtCore.QSize(ICON_PX, ICON_PX))
            button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
            button.setCheckable(True)
            button.setCursor(QtCore.Qt.PointingHandCursor)
            button.clicked.connect(lambda _=False, k=key: self._on_step_clicked(k))
            self.group.addButton(button)
            self.buttons[key] = button
            row.addWidget(button)
        row.addStretch(1)

        self.preview_btn = None
        if self._mode_index is not None:
            self.preview_btn = QtWidgets.QToolButton()
            self.preview_btn.setObjectName("previewToggle")
            self.preview_btn.setText("プレビュー")
            self.preview_btn.setIcon(step_icon("preview"))
            self.preview_btn.setIconSize(QtCore.QSize(ICON_PX, ICON_PX))
            self.preview_btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
            self.preview_btn.setCheckable(True)
            self.preview_btn.setChecked(self.preview_mode)
            self.preview_btn.setToolTip(PREVIEW_TIP)
            self.preview_btn.setCursor(QtCore.Qt.PointingHandCursor)
            self.preview_btn.clicked.connect(self._on_preview_clicked)
            row.addWidget(self.preview_btn)

        self.open_right_btn = self._edge_button("«", "道具のパネルを開く")
        self.open_right_btn.clicked.connect(lambda: self.set_right_collapsed(False))
        row.addWidget(self.open_right_btn)
        bar.setFixedHeight(38)
        return bar

    @staticmethod
    def _edge_button(text: str, tip: str) -> QtWidgets.QToolButton:
        button = QtWidgets.QToolButton()
        button.setObjectName("paneOpen")
        button.setText(text)
        button.setToolTip(tip)
        button.setAutoRaise(True)
        button.setCursor(QtCore.Qt.PointingHandCursor)
        button.hide()
        return button

    def _build_right(self) -> QtWidgets.QWidget:
        right = QtWidgets.QWidget()
        right.setObjectName("toolPane")
        layout = QtWidgets.QVBoxLayout(right)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.right_header = PaneHeader(STEP_NAMES[self.current], "»", "道具のパネルを畳む")
        self.right_header.collapse_requested.connect(lambda: self.set_right_collapsed(True))
        layout.addWidget(self.right_header)

        self.stack = QtWidgets.QStackedWidget()
        self.pages: dict[str, QtWidgets.QWidget] = {}
        self.next_buttons: dict[str, QtWidgets.QPushButton] = {}
        for key in STEP_KEYS:
            panel = self.load_panel if key == "load" else getattr(self.window, STEP_PANELS[key])
            if isinstance(panel, QtWidgets.QGroupBox):
                # 見出しは上の帯が出すので、パネル自身の見出しと帯は消す
                panel.setTitle("")
                panel.setProperty("pane", True)
                _repolish(panel)
            page = self._page(key, panel)
            self.pages[key] = page
            self.stack.addWidget(page)
        layout.addWidget(self.stack, 1)
        right.setMinimumWidth(RIGHT_MIN_WIDTH)
        right.setMaximumWidth(RIGHT_MAX_WIDTH)
        return right

    def _page(self, key: str, panel: QtWidgets.QWidget) -> QtWidgets.QWidget:
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        holder = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 8)
        column.setSpacing(0)
        column.addWidget(panel)
        column.addStretch(1)
        following = next_step(key)
        if following is not None:
            button = QtWidgets.QPushButton(f"次へ: {STEP_NAMES[following]}  ›")
            button.setObjectName("nextStep")
            button.clicked.connect(lambda _=False, k=following: self._on_step_clicked(k))
            self.next_buttons[key] = button
            row = QtWidgets.QHBoxLayout()
            row.setContentsMargins(10, 8, 10, 0)
            row.addStretch(1)
            row.addWidget(button)
            column.addLayout(row)
        scroll.setWidget(holder)
        return scroll

    def _build_left_header(self):
        panel = self.window.series_panel
        title = panel.title() if isinstance(panel, QtWidgets.QGroupBox) else ""
        self.left_header = PaneHeader(title or "シリーズ", "«", "シリーズ一覧を畳む")
        self.left_header.collapse_requested.connect(lambda: self.set_left_collapsed(True))
        layout = self.left.layout()
        layout.insertWidget(0, self.left_header)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        if isinstance(panel, QtWidgets.QGroupBox):
            panel.setTitle("")
            panel.setProperty("pane", True)
            _repolish(panel)

    # -- 手順の切り替え ------------------------------------------------------
    def _on_step_clicked(self, key: str):
        reason = self.reasons.get(key, "")
        if reason and key != self.current:
            # 押せない理由を出し、選択は元に戻す
            self.buttons[self.current].setChecked(True)
            self.window.statusBar().showMessage(f"{STEP_NAMES[key]}: {reason}", 6000)
            return
        self.select(key)

    def select(self, key: str):
        """手順を選ぶ。畳んでいた右のパネルは開く。"""
        if key not in STEP_KEYS:
            return
        if key == "align" and self.preview_mode:
            self.set_preview(False)
        self.current = key
        self._show_step(key)
        if self.right.isHidden():
            self.set_right_collapsed(False)
        self.refresh()
        self.step_changed.emit(key)

    def _show_step(self, key: str):
        self.buttons[key].setChecked(True)
        self.stack.setCurrentWidget(self.pages[key])
        self.right_header.set_title(STEP_NAMES[key])
        self._sync_undo_shortcuts()

    # -- 状態の反映 ----------------------------------------------------------
    def _hook_refresh(self):
        """元コードの _update_actions のあとに、手順の可否と読込のまとめを更新する。"""
        window = self.window
        original = window._update_actions

        def update_actions():
            original()
            self.refresh()

        window._update_actions = update_actions
        panel = window.series_panel
        for name in ("selection_changed", "roles_changed"):
            signal = getattr(panel, name, None)
            if signal is not None:
                signal.connect(lambda *_: self.refresh())
        runner = getattr(window, "runner", None)
        if runner is not None and hasattr(runner, "busy_changed"):
            runner.busy_changed.connect(self._on_busy_changed)

    def _on_busy_changed(self, busy: bool):
        self.load_panel.add_btn.setEnabled(not busy)
        if self.preview_btn is not None:
            # 元コードはプレビューに切り替えると、処理中の仕事 (保存・結合・書出し) を
            # 中断してしまう。処理中は切り替えさせない
            self.preview_btn.setEnabled(not busy)

    def refresh(self):
        window = self.window
        panel = window.series_panel
        entries = list(getattr(panel, "entries", []))
        fixed = panel.by_role("fixed") if hasattr(panel, "by_role") else None
        moving = panel.by_role("moving") if hasattr(panel, "by_role") else None
        has_loaded = any(getattr(e, "loaded", False) for e in entries)
        target = None
        if self.preview_mode and hasattr(window, "_export_target"):
            target = window._export_target()
        self.reasons = step_reasons(has_loaded, fixed, moving, self.preview_mode,
                                    window._why_disabled, target)
        for key, button in self.buttons.items():
            reason = self.reasons[key]
            dimmed = bool(reason)
            if button.property("dimmed") != dimmed:
                button.setIcon(dimmed_icon(key) if dimmed else step_icon(key))
            _flag(button, "dimmed", dimmed)
            tip = STEP_TIPS[key]
            button.setToolTip(f"{reason}\n\n{tip}" if dimmed else tip)
        for key, button in self.next_buttons.items():
            following = next_step(key)
            reason = self.reasons.get(following, "")
            button.setEnabled(not reason)
            button.setToolTip(reason or STEP_TIPS[following])
        current = panel.current_entry() if hasattr(panel, "current_entry") else None
        self.load_panel.update_state(entries, current, fixed, moving)
        self._sync_preview_checked()

    def _sync_preview_checked(self):
        if self.preview_btn is not None and self.preview_btn.isChecked() != self.preview_mode:
            self.preview_btn.blockSignals(True)
            self.preview_btn.setChecked(self.preview_mode)
            self.preview_btn.blockSignals(False)

    # -- 左右の畳み込み ------------------------------------------------------
    def _settings(self):
        return self.window._qsettings() if hasattr(self.window, "_qsettings") else None

    def _restore_collapsed(self):
        st = self._settings()
        if st is None:
            return
        self.set_left_collapsed(settings_bool(st.value(SETTINGS_LEFT, False)), save=False)
        self.set_right_collapsed(settings_bool(st.value(SETTINGS_RIGHT, False)), save=False)

    def _set_collapsed(self, side: str, pane: QtWidgets.QWidget,
                       opener: QtWidgets.QToolButton, collapsed: bool, key: str, save: bool):
        index = self.splitter.indexOf(pane)
        if collapsed and not pane.isHidden():
            width = self.splitter.sizes()[index]
            if width > 0:
                self._widths[side] = width
            pane.hide()
        elif not collapsed and pane.isHidden():
            pane.show()
            width = self._widths.get(side)
            if width:
                # 開いた分は、いちばん広いもの (3D ビュー) から借りる
                sizes = self.splitter.sizes()
                widest = max((i for i in range(len(sizes)) if i != index),
                             key=lambda i: sizes[i])
                give = max(min(width - sizes[index], sizes[widest] - 200), 0)
                sizes[index] += give
                sizes[widest] -= give
                self.splitter.setSizes(sizes)
        opener.setVisible(collapsed)
        self._sync_undo_shortcuts()
        if save:
            st = self._settings()
            if st is not None:
                st.setValue(key, bool(collapsed))

    def set_left_collapsed(self, collapsed: bool, save: bool = True):
        self._set_collapsed("left", self.left, self.open_left_btn, collapsed,
                            SETTINGS_LEFT, save)

    def set_right_collapsed(self, collapsed: bool, save: bool = True):
        self._set_collapsed("right", self.right, self.open_right_btn, collapsed,
                            SETTINGS_RIGHT, save)


# ---------------------------------------------------------------------------
def _pane_of(widget: QtWidgets.QWidget, splitter_type=QtWidgets.QSplitter):
    """widget を含む、QSplitter の直下の子と、その QSplitter を返す。"""
    child = widget
    parent = widget.parentWidget() if widget is not None else None
    while parent is not None and not isinstance(parent, splitter_type):
        child, parent = parent, parent.parentWidget()
    return child, parent


def install_workflow_steps(window) -> WorkflowSteps | None:
    """手順タブと畳めるパネルを付ける。元コードの作りが想定と違えば何もしない。"""
    names = ("series_panel", "segment_panel", "align_panel", "merge_panel")
    if not all(isinstance(getattr(window, n, None), QtWidgets.QWidget) for n in names) \
            or not hasattr(window, "_update_actions") or not hasattr(window, "_why_disabled"):
        log.warning("パネルの構成が想定と異なるため、手順タブを付けません")
        return None
    right, splitter = _pane_of(window.merge_panel)
    left, left_splitter = _pane_of(window.series_panel)
    root = window.centralWidget()
    root_layout = root.layout() if root is not None else None
    if splitter is None or left_splitter is not splitter or right is left \
            or not all(right.isAncestorOf(getattr(window, n))
                       for n in ("segment_panel", "align_panel")) \
            or not isinstance(left.layout(), QtWidgets.QBoxLayout) \
            or not isinstance(root_layout, QtWidgets.QBoxLayout):
        log.warning("パネルの配置が想定と異なるため、手順タブを付けません")
        return None
    steps = WorkflowSteps(window, splitter, left, right)
    root_layout.insertWidget(0, steps.bar)
    return steps
