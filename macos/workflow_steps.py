"""作業の手順と、畳める左右のパネル (元コードの部品は置き場所だけ変える)。

最上段の真ん中に手順 (読込 → セグメント → 位置合わせ → 結合・書出し) を並べ、右には選んだ手順の
道具だけを出す。「次へ」は右のパネルの下端にいつも見える。使えない手順は薄くして理由を
ツールチップとステータスバーに出す。左右のパネルは最上段の両端のボタンで畳め、状態は QSettings に
残す。元コードの mode_tabs (位置合わせ / プレビュー) は隠し、右に「プレビュー」の切替を置く。
手順の可否に「処理中」は使わない (ボタンがちらつくため)。
"""
from __future__ import annotations

import logging
import re
from functools import lru_cache

from PyQt5 import QtCore, QtGui, QtWidgets

from mac_style import TEXT, TEXT_DISABLED, TEXT_MUTED, make_icon, repolish, set_flag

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

LEFT_MIN_WIDTH, LEFT_MAX_WIDTH = 236, 340
RIGHT_MIN_WIDTH = 300
RIGHT_MAX_WIDTH = 360
ICON_PX = 16
BAR_HEIGHT = 46


# ---------------------------------------------------------------------------
# 純粋な判定 (Qt に依存しない)
# ---------------------------------------------------------------------------
def step_reasons(has_loaded: bool, fixed, moving, preview_mode: bool, why_disabled,
                 preview_target=None) -> dict:
    """手順ごとの「使えない理由」(空文字なら使える)。

    why_disabled は MainWindow._why_disabled と同じ引数を取る関数、preview_target は
    プレビューで表示しているシリーズ (元コードの _export_target)。
    """
    reasons = {"load": "", "segment": "" if has_loaded else NEED_LOADED,
               "align": why_disabled(fixed, moving, False, need_moving=True)}
    if not preview_mode:
        # 結合には Moving も要るが、Fixed だけでも書き出しはできる
        reasons["merge"] = why_disabled(fixed, moving, False, need_moving=False)
    elif not has_loaded:
        reasons["merge"] = NEED_LOADED
    else:       # プレビュー中は表示している 1 件を書き出せる
        loaded = preview_target is not None and getattr(preview_target, "loaded", False)
        reasons["merge"] = "" if loaded else NEED_PREVIEW
    return reasons


def breakable(name: str) -> str:
    """空白の無い長い名前 (BONE_RECON_3D など) も折り返せるよう、幅 0 の空白を入れる。"""
    name = re.sub(r"(?<=[_\-./^])(?=[^\s])", "\u200b", str(name))
    return re.sub(r"([!-~]{16})(?=[!-~])", "\\1\u200b", name)


def load_hint(n_entries: int, n_loaded: int, fixed, moving) -> str:
    """読込の手順で、次にすることを 1 行で返す。"""
    if n_entries == 0:
        return "フォルダを追加すると、中の CT シリーズが左に並びます。"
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
# 手順の印
# ---------------------------------------------------------------------------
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


@lru_cache(maxsize=None)
def step_icon(key: str) -> QtGui.QIcon:
    """手順の印。選んでいるときは白、普段は控えめな色、使えないときは薄く。"""
    I = QtGui.QIcon
    return make_icon(ICON_PX, lambda p, c: _paint_icon(p, key, c), (
        (TEXT_MUTED, I.Normal, I.Off), ("#ffffff", I.Normal, I.On),
        (TEXT, I.Active, I.Off), ("#ffffff", I.Active, I.On),
        (TEXT_DISABLED, I.Disabled, I.Off), (TEXT_DISABLED, I.Disabled, I.On)))


@lru_cache(maxsize=None)
def dimmed_icon(key: str) -> QtGui.QIcon:
    """薄く表示する手順の印 (押せるボタンのまま、絵だけ薄くする)。"""
    return make_icon(ICON_PX, lambda p, c: _paint_icon(p, key, c),
                     ((TEXT_DISABLED, QtGui.QIcon.Normal, QtGui.QIcon.Off),))


# ---------------------------------------------------------------------------
# 部品
# ---------------------------------------------------------------------------
def _label(text: str, name: str, wrap=False) -> QtWidgets.QLabel:
    label = QtWidgets.QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(wrap)
    return label


def _tool_button(name: str, text: str, tip: str) -> QtWidgets.QToolButton:
    button = QtWidgets.QToolButton()
    button.setObjectName(name)
    button.setText(text)
    button.setToolTip(tip)
    button.setCursor(QtCore.Qt.PointingHandCursor)
    return button


def _step_button(name: str, text: str, icon: QtGui.QIcon) -> QtWidgets.QToolButton:
    button = _tool_button(name, text, "")
    button.setIcon(icon)
    button.setIconSize(QtCore.QSize(ICON_PX + 6, ICON_PX))      # 絵と字の間を空ける
    button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
    button.setCheckable(True)
    return button


def _pane_icon(side: str) -> QtGui.QIcon:
    """パネルの開閉の印。開いているときは、その側の列を塗る。"""
    def icon(filled):
        def paint(p, color):
            p.setPen(QtGui.QPen(color, 1.3))
            p.drawRoundedRect(QtCore.QRectF(1.7, 2.7, 12.6, 10.6), 2, 2)
            x = 6.0 if side == "left" else 10.0
            p.drawLine(QtCore.QPointF(x, 3), QtCore.QPointF(x, 13))
            if filled:
                fill = QtGui.QColor(color)
                fill.setAlpha(110)
                p.fillRect(QtCore.QRectF(2.4 if side == "left" else x, 3.4, x - 2.4 if
                                         side == "left" else 13.6 - x, 9.2), fill)
        return paint
    I = QtGui.QIcon
    result = make_icon(ICON_PX, icon(False), ((TEXT_MUTED, I.Normal, I.Off),
                                              (TEXT, I.Active, I.Off)))
    on = make_icon(ICON_PX, icon(True), ((TEXT_MUTED, I.Normal, I.On), (TEXT, I.Active, I.On)))
    for mode in (I.Normal, I.Active):
        for scale in (1, 2):
            pixmap = on.pixmap(QtCore.QSize(ICON_PX * scale, ICON_PX * scale), mode, I.On)
            result.addPixmap(pixmap, mode, I.On)
    return result


class LoadPanel(QtWidgets.QWidget):
    """読込の手順の道具: フォルダの追加と、選んでいるシリーズ・役割のまとめ。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 0, 16, 10)      # 元コードのパネルの枠の余白と同じ
        layout.setSpacing(6)
        self.add_btn = QtWidgets.QPushButton("DICOM フォルダを追加…")
        self.add_btn.setToolTip("DICOM フォルダを選んで、中のシリーズを一覧に並べる")
        self.add_btn.setProperty("primary", True)
        self.add_btn.setMinimumHeight(34)
        self.hint = _label("", "stepHint", wrap=True)
        self.title = _label("なし", "loadTitle", wrap=True)
        self.detail = _label("", "loadDetail", wrap=True)
        for item in (self.add_btn, self.hint, 12, _label("選択中のシリーズ", "sectionLabel"),
                     self.title, self.detail, 12, _label("役割", "sectionLabel")):
            if isinstance(item, int):
                layout.addSpacing(item)
            else:
                layout.addWidget(item)
        form = QtWidgets.QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(4)
        self.fixed_label = _label("", "", wrap=True)
        self.moving_label = _label("", "", wrap=True)
        form.addRow(_label("Fixed", "roleName"), self.fixed_label)
        form.addRow(_label("Moving", "roleName"), self.moving_label)
        layout.addLayout(form)

    def update_state(self, entries, current, fixed, moving):
        loaded = sum(1 for e in entries if getattr(e, "loaded", False))
        self.hint.setText(load_hint(len(entries), loaded, fixed, moving))
        self.title.setText("なし" if current is None else breakable(getattr(current, "title", "")))
        set_flag(self.title, "unset", current is None)
        self.detail.setText(current.detail() if hasattr(current, "detail") else "")
        self.detail.setVisible(bool(self.detail.text()))
        # 2 つとも決まったら、次に押すのは「次へ」。追加は控えめにする
        set_flag(self.add_btn, "primary", fixed is None or moving is None)
        for label, entry in ((self.fixed_label, fixed), (self.moving_label, moving)):
            label.setText(breakable(entry.title) if entry is not None else "未設定")
            set_flag(label, "unset", entry is None)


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
        self._strip_left()
        # replaceWidget は前の幅を引き継ぐ (insertWidget では右の幅が変わる)
        splitter.replaceWidget(splitter.indexOf(old_right), self.right)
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

        元コードのショートカットはボタンが隠れると効かないが、矢印キーでの移動はどこでも
        効く。ボタンが見えない間だけ、窓に付けた同じショートカットでボタンを押す
        (両方が有効だと Qt はどちらも動かさない)。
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
        tabs = getattr(self.window, "mode_tabs", None)
        if MODE_ALIGN not in modes or MODE_PREVIEW not in modes \
                or not isinstance(tabs, QtWidgets.QTabBar) or tabs.count() != len(modes):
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

    def _sync_preview_checked(self):
        button = self.preview_btn
        if button is not None and button.isChecked() != self.preview_mode:
            button.blockSignals(True)
            button.setChecked(self.preview_mode)
            button.blockSignals(False)

    def _sync_preview_button(self, *_):
        if getattr(self, "preview_btn", None) is None:
            return
        self._sync_preview_checked()
        if self.preview_mode and self.current == "align":
            self.select("load")
        self.refresh()

    # -- 組み立て ------------------------------------------------------------
    def _build_bar(self) -> QtWidgets.QWidget:
        bar = QtWidgets.QWidget()
        bar.setObjectName("stepBar")
        bar.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        # 左・真ん中・右の 3 つに分け、左右を同じ幅で伸ばして手順を窓の真ん中に置く
        grid = QtWidgets.QGridLayout(bar)
        grid.setContentsMargins(8, 0, 8, 0)
        grid.setHorizontalSpacing(8)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(2, 1)

        self.left_btn = self._pane_toggle("left", "シリーズ一覧")
        self.left_btn.clicked.connect(lambda on: self.set_left_collapsed(not on))
        grid.addWidget(self.left_btn, 0, 0, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)

        steps = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(steps)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.group = QtWidgets.QButtonGroup(bar)
        self.group.setExclusive(True)
        self.buttons: dict[str, QtWidgets.QToolButton] = {}
        for i, (key, name, _tip) in enumerate(STEPS):
            if i:
                link = _label("", "stepLink")
                link.setFixedSize(12, 1)
                row.addWidget(link, 0, QtCore.Qt.AlignVCenter)
            button = self.buttons[key] = _step_button("stepButton", name, step_icon(key))
            button.clicked.connect(lambda _=False, k=key: self._on_step_clicked(k))
            self.group.addButton(button)
            row.addWidget(button)
        grid.addWidget(steps, 0, 1)

        right = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(right)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.preview_btn = None
        if self._mode_index is not None:
            self.preview_btn = _step_button("previewToggle", "プレビュー", step_icon("preview"))
            self.preview_btn.setChecked(self.preview_mode)
            self.preview_btn.setToolTip(PREVIEW_TIP)
            self.preview_btn.clicked.connect(self.set_preview)
            row.addWidget(self.preview_btn)
        self.right_btn = self._pane_toggle("right", "道具のパネル")
        self.right_btn.clicked.connect(lambda on: self.set_right_collapsed(not on))
        row.addWidget(self.right_btn)
        grid.addWidget(right, 0, 2, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        bar.setFixedHeight(BAR_HEIGHT)
        return bar

    @staticmethod
    def _pane_toggle(side: str, name: str) -> QtWidgets.QToolButton:
        """パネルの開閉。いつも同じ場所にあり、開いている間は押された状態になる。"""
        button = _tool_button("paneToggle", "", f"{name}を畳む")
        button.setAccessibleName(name)
        button.setProperty("pane", name)
        button.setIcon(_pane_icon(side))
        button.setIconSize(QtCore.QSize(ICON_PX, ICON_PX))
        button.setCheckable(True)
        button.setChecked(True)
        return button

    def _build_right(self) -> QtWidgets.QWidget:
        right = QtWidgets.QWidget()
        right.setObjectName("toolPane")
        layout = QtWidgets.QVBoxLayout(right)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.right_title = _label(STEP_NAMES[self.current], "paneTitle")
        self.right_title.setContentsMargins(16, 14, 16, 12)
        layout.addWidget(self.right_title)
        self.stack = QtWidgets.QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.pages: dict[str, QtWidgets.QWidget] = {}
        self.next_buttons: dict[str, QtWidgets.QPushButton] = {}
        # 入れ物を組んでから元コードのパネルを入れる (Qt は親が変わるたびに部品を
        # スタイルシートで描き直すので、入れ物ごと何度も動かすと遅い)
        for key in STEP_KEYS:
            panel = self.load_panel if key == "load" else getattr(self.window, STEP_PANELS[key])
            if isinstance(panel, QtWidgets.QGroupBox):
                # 見出しは上の帯が出すので、パネル自身の見出しと帯は消す
                panel.setTitle("")
                panel.setProperty("pane", True)
            self._page(key).insertWidget(0, panel)      # 親が変わるので描き直しもされる
        right.setMinimumWidth(RIGHT_MIN_WIDTH)
        right.setMaximumWidth(RIGHT_MAX_WIDTH)
        return right

    def _page(self, key: str) -> QtWidgets.QVBoxLayout:
        """key の手順のページを作り、パネルを入れる列を返す。

        「次へ」はスクロールの外の下端に置き、道具が長くてもいつも見えるようにする。
        """
        page = QtWidgets.QWidget()
        outer = QtWidgets.QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        holder = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(holder)
        column.setContentsMargins(0, 2, 0, 8)
        column.setSpacing(0)
        column.addStretch(1)
        outer.addWidget(scroll, 1)
        following = next_step(key)
        if following is not None:
            button = QtWidgets.QPushButton(f"次へ: {STEP_NAMES[following]}")
            button.setObjectName("nextStep")
            button.clicked.connect(lambda _=False, k=following: self._on_step_clicked(k))
            self.next_buttons[key] = button
            row = QtWidgets.QHBoxLayout()
            row.setContentsMargins(16, 10, 16, 16)
            row.addWidget(button)
            outer.addLayout(row)
        scroll.setWidget(holder)
        self.pages[key] = page
        self.stack.addWidget(page)
        return column

    def _strip_left(self):
        """シリーズ一覧の見出しは series_view.py が出すので、枠の見出しは消す。"""
        panel = self.window.series_panel
        self.left.layout().setContentsMargins(0, 0, 0, 0)
        self.left.setMinimumWidth(LEFT_MIN_WIDTH)
        self.left.setMaximumWidth(LEFT_MAX_WIDTH)
        if isinstance(panel, QtWidgets.QGroupBox):
            panel.setTitle("")
            panel.setProperty("pane", True)
            repolish(panel)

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
        self.right_title.setText(STEP_NAMES[key])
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
        for name in ("selection_changed", "roles_changed"):
            signal = getattr(window.series_panel, name, None)
            if signal is not None:
                signal.connect(lambda *_: self.refresh())
        runner = getattr(window, "runner", None)
        if runner is not None and hasattr(runner, "busy_changed"):
            runner.busy_changed.connect(self._on_busy_changed)

    def _on_busy_changed(self, busy: bool):
        self.load_panel.add_btn.setEnabled(not busy)
        if self.preview_btn is not None:
            # 元コードはプレビューに切り替えると処理中の仕事 (保存・結合・書出し) を
            # 中断するので、処理中は切り替えさせない
            self.preview_btn.setEnabled(not busy)

    def refresh(self):
        window = self.window
        panel = window.series_panel
        entries = list(getattr(panel, "entries", []))
        by_role = getattr(panel, "by_role", lambda _role: None)
        fixed, moving = by_role("fixed"), by_role("moving")
        target = None
        if self.preview_mode and hasattr(window, "_export_target"):
            target = window._export_target()
        self.reasons = step_reasons(any(getattr(e, "loaded", False) for e in entries),
                                    fixed, moving, self.preview_mode, window._why_disabled,
                                    target)
        for key, button in self.buttons.items():
            reason = self.reasons[key]
            dimmed = bool(reason)
            if button.property("dimmed") != dimmed:
                button.setIcon(dimmed_icon(key) if dimmed else step_icon(key))
            set_flag(button, "dimmed", dimmed)
            button.setToolTip(f"{reason}\n\n{STEP_TIPS[key]}" if dimmed else STEP_TIPS[key])
        for key, button in self.next_buttons.items():
            reason = self.reasons.get(next_step(key), "")
            button.setEnabled(not reason)
            button.setToolTip(reason or STEP_TIPS[next_step(key)])
            # 読込は Fixed と Moving が決まったら、位置合わせは結合できるなら「次へ」を強調する
            set_flag(button, "primary", key in ("load", "align") and not reason
                     and fixed is not None and moving is not None)
        current = panel.current_entry() if hasattr(panel, "current_entry") else None
        self.load_panel.update_state(entries, current, fixed, moving)
        self._sync_preview_checked()

    # -- 左右の畳み込み ------------------------------------------------------
    def _settings(self):
        return self.window._qsettings() if hasattr(self.window, "_qsettings") else None

    def _restore_collapsed(self):
        st = self._settings()
        if st is not None:
            self.set_left_collapsed(settings_bool(st.value(SETTINGS_LEFT, False)), save=False)
            self.set_right_collapsed(settings_bool(st.value(SETTINGS_RIGHT, False)), save=False)

    def _set_collapsed(self, side: str, pane: QtWidgets.QWidget,
                       toggle: QtWidgets.QToolButton, collapsed: bool, key: str, save: bool):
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
        toggle.setChecked(not collapsed)
        toggle.setToolTip(f"{toggle.property('pane')}を{'開く' if collapsed else '畳む'}")
        self._sync_undo_shortcuts()
        st = self._settings() if save else None
        if st is not None:
            st.setValue(key, bool(collapsed))

    def set_left_collapsed(self, collapsed: bool, save: bool = True):
        self._set_collapsed("left", self.left, self.left_btn, collapsed,
                            SETTINGS_LEFT, save)

    def set_right_collapsed(self, collapsed: bool, save: bool = True):
        self._set_collapsed("right", self.right, self.right_btn, collapsed,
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
