"""Mac 版のメインウィンドウ。元コードの MainWindow を継承し、Mac 版の部品を取り付ける。

launcher.py が ``app.main.MainWindow`` をこのクラスに替える。部品は見た目 (mac_style)、
シリーズ一覧 (series_view, series_browser, mac_controls)、ビューキューブと XYZ 軸
(view_cube, center_axes)、手順 (workflow_steps)、道具のパネル (panel_layout)、3D の下のバー (view_bar)、履歴の帯
(timeline)、移動ハンドル (move_gizmo)、計測 (measure)、題名 (window_title)、アップデート
(updater_ui)。ここにはツールバーの折り返し (バーが作れないときの代わり) と、画面に収める処理を置く。
"""
from __future__ import annotations

import logging
import sys

from PyQt5 import QtCore, QtWidgets

from app.ui.main_window import MainWindow
from center_axes import install_center_axes
from mac_controls import (clarify_nudge_buttons, clarify_series_buttons, clarify_view_toolbar,
                          trim_labels)
from mac_style import (apply_app_theme, hide_collapsed_frame, mark_primary_buttons,
                       match_view_background)
from measure import install_measure
from move_gizmo import install_drag_settling, install_move_gizmo
from panel_layout import install_panel_layout
from series_browser import install_series_browser
from series_view import SeriesView
from timeline import install_timeline
from updater_ui import install_update_action
from view_bar import install_view_bar
from view_cube import install_view_cube
from window_title import install_document_title
from workflow_steps import install_workflow_steps

log = logging.getLogger("head3Dv1")


class FlowLayout(QtWidgets.QLayout):
    """幅が足りなければ次の行に折り返すレイアウト。項目ごとに手前の間隔を持つ。"""

    def __init__(self, parent=None, vspacing: int = 2):
        super().__init__(parent)
        self._items: list[QtWidgets.QLayoutItem] = []
        self._gaps: list[int] = []
        self._vspacing = vspacing

    # -- QLayout の必須メソッド ---------------------------------------------
    def addItem(self, item):                                   # noqa: N802
        self._items.append(item)
        self._gaps.append(self.spacing() if self.spacing() >= 0 else 4)

    def add_widget(self, widget: QtWidgets.QWidget, gap: int):
        self.addWidget(widget)
        self._gaps[-1] = gap

    def count(self):
        return len(self._items)

    def itemAt(self, index):                                   # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):                                   # noqa: N802
        if 0 <= index < len(self._items):
            self._gaps.pop(index)
            return self._items.pop(index)
        return None

    def expandingDirections(self):                             # noqa: N802
        return QtCore.Qt.Orientations(0)

    def hasHeightForWidth(self):                               # noqa: N802
        return True

    def heightForWidth(self, width):                           # noqa: N802
        return self._layout(QtCore.QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):                               # noqa: N802
        super().setGeometry(rect)
        self._layout(rect, apply=True)

    def sizeHint(self):                                        # noqa: N802
        """1 行に並べたときの大きさ (幅に余裕があれば元の見た目と同じになる)。"""
        m = self.contentsMargins()
        shown = [(item, gap) for item, gap in zip(self._items, self._gaps)
                 if not item.isEmpty()]
        width = sum(item.sizeHint().width() for item, _ in shown)
        width += sum(gap for _, gap in shown[1:])
        height = max((item.sizeHint().height() for item in self._items), default=0)
        return QtCore.QSize(width + m.left() + m.right(), height + m.top() + m.bottom())

    def minimumSize(self):                                     # noqa: N802
        """最も幅の広い 1 項目が収まれば良い。"""
        m = self.contentsMargins()
        size = QtCore.QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size + QtCore.QSize(m.left() + m.right(), m.top() + m.bottom())

    def _layout(self, rect: QtCore.QRect, apply: bool) -> int:
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line_height = area.x(), area.y(), 0
        for item, gap in zip(self._items, self._gaps):
            if item.isEmpty():            # 隠した部品は詰める
                continue
            hint = item.sizeHint()
            if line_height and x + gap + hint.width() > area.right() + 1:
                x, y, line_height = area.x(), y + line_height + self._vspacing, 0
            elif line_height:
                x += gap
            if apply:
                item.setGeometry(QtCore.QRect(QtCore.QPoint(x, y), hint))
            x += hint.width()
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y() + m.bottom()


def make_view_toolbar_wrap(window: MainWindow) -> bool:
    """3D ビュー上のツールバーを、幅が足りないときに折り返すようにする。

    視点ボタン (前/後/…/全体表示) は 1 つずつ折り返してよいが、
    [Fixed Moving 透過━] と [断面 Z ━] はラベルとスライダーの組なので塊のまま扱う。
    塊の先頭は元コードの公開属性 show_fixed / clip_check で判定する。
    元コードの作りが変わっていたら何もしない (折り返さないだけで動作には影響しない)。
    """
    starts = [getattr(window, name, None) for name in ("show_fixed", "clip_check")]
    if not all(isinstance(w, QtWidgets.QWidget) for w in starts):
        log.warning("ツールバーの構成が想定と異なるため折り返しを無効にします")
        return False
    bar = starts[0].parentWidget()
    row = bar.layout() if bar is not None else None
    if not isinstance(row, QtWidgets.QHBoxLayout) or starts[1].parentWidget() is not bar:
        log.warning("ツールバーの構成が想定と異なるため折り返しを無効にします")
        return False

    spacing = row.spacing()
    flow = FlowLayout()
    flow.setContentsMargins(row.contentsMargins())
    group_layout: QtWidgets.QHBoxLayout | None = None
    pending = 0                           # 直前の addSpacing の合計
    while row.count():
        item = row.takeAt(0)
        widget = item.widget()
        if widget is None:
            spacer = item.spacerItem()
            if spacer is not None and not (
                    spacer.expandingDirections() & QtCore.Qt.Horizontal):
                pending += spacer.sizeHint().width()
            continue                      # addStretch は捨てる (左詰めは同じ)
        if widget in starts:
            group = QtWidgets.QWidget()
            group_layout = QtWidgets.QHBoxLayout(group)
            group_layout.setContentsMargins(0, 0, 0, 0)
            group_layout.setSpacing(spacing)
            group_layout.addWidget(widget)
            flow.add_widget(group, gap=spacing + pending)
        elif group_layout is not None:
            if pending:
                group_layout.addSpacing(pending)
            group_layout.addWidget(widget)
        else:
            flow.add_widget(widget, gap=spacing + pending)
        pending = 0

    # 元の QHBoxLayout を外してから付け替える (QWidget はレイアウトを 1 つしか持てない)
    QtWidgets.QWidget().setLayout(row)
    bar.setLayout(flow)

    # 祖先のレイアウトは古い最小幅 (約 1600px) を覚えていて、そのまま show() すると
    # ウィンドウがその幅まで広げられてしまう。計算し直させる。
    widget = bar
    while widget is not None:
        if widget.layout() is not None:
            widget.layout().invalidate()
        widget.updateGeometry()
        widget = widget.parentWidget()
    window.layout().activate()
    return True


def fit_to_screen(window: QtWidgets.QWidget):
    """ウィンドウ (タイトルバー込み) が、いま載っている画面の作業領域に収まるようにする。"""
    screen = (QtWidgets.QApplication.screenAt(window.geometry().center())
              or QtWidgets.QApplication.primaryScreen())
    if screen is None:
        return
    avail = screen.availableGeometry()
    # 表示前は枠の大きさが分からないので、macOS のタイトルバー分を見込む
    title = 28 if sys.platform == "darwin" else 0
    width = min(window.width(), avail.width())
    height = min(window.height(), avail.height() - title)
    window.resize(width, height)
    x = min(max(window.x(), avail.left()), avail.left() + avail.width() - width)
    y = min(max(window.y(), avail.top()), avail.top() + avail.height() - height - title)
    window.move(x, y)


def install_series_view(window: MainWindow) -> SeriesView | None:
    """シリーズ一覧にリスト / サムネイルの切替を付ける。"""
    panel = getattr(window, "series_panel", None)
    if not isinstance(getattr(panel, "list", None), QtWidgets.QListWidget):
        log.warning("シリーズ一覧が想定と異なるため、表示の切替を付けません")
        return None
    settings = window._qsettings() if hasattr(window, "_qsettings") else None
    segment = getattr(window, "segment_panel", None)
    view = SeriesView(panel, settings=settings)
    if segment is not None and hasattr(segment, "threshold"):
        view.watch_threshold(lambda: segment.threshold,
                             getattr(segment, "threshold_preview", None))
    install_series_browser(window, view)      # 目のアイコンと結合の元の記録
    return view


# 元コードの「押せない理由」の文が指すボタン名を、短くした名前に合わせる
BUTTON_NAMES = (("[Fixed に設定] を押す", "[Fixed] を押す"),
                ("[Moving に設定] して", "[Moving] に設定して"))


class MacMainWindow(MainWindow):
    @staticmethod
    def _why_disabled(fixed, moving, busy, need_moving: bool) -> str:
        text = MainWindow._why_disabled(fixed, moving, busy, need_moving)
        for old, new in BUTTON_NAMES:
            text = text.replace(old, new)
        return text

    def __init__(self):
        # スタイルは部品を作る前に決める (作った後に替えると一部が古い見た目のまま残る)
        app = QtWidgets.QApplication.instance()
        if app is not None:
            apply_app_theme(app)
        super().__init__()                # 元コードがサイズ決定と前回位置の復元まで行う
        mark_primary_buttons(self)
        hide_collapsed_frame(self)
        make_view_toolbar_wrap(self)
        self.series_view = install_series_view(self)
        clarify_series_buttons(self.series_panel)
        self.view_cube = install_view_cube(self.viewer3d)
        self.center_axes = install_center_axes(self.viewer3d)
        self.move_gizmo = install_move_gizmo(self)
        self.measure = install_measure(self)      # ビューキューブの後 (その下にボタンを置く)
        clarify_view_toolbar(self, hide_views=self.view_cube is not None)
        self.view_bar = install_view_bar(self)    # 上のツールバーを 3D の下のバーへ移す
        trim_labels(self)
        clarify_nudge_buttons(self)               # trim_labels の後 (短くした名前を使う)
        match_view_background(self.viewer3d)
        self.workflow_steps = install_workflow_steps(self)
        if self.workflow_steps is not None and self.move_gizmo is not None:
            # 移動ハンドルは「位置合わせ」の手順でだけ出すので、手順が変わったら描き直す
            self.workflow_steps.step_changed.connect(lambda _key: self.viewer3d.render())
        self.document_title = install_document_title(self)
        self.timeline = install_timeline(self)
        if self.move_gizmo is not None:
            # 保存・復元を包むものの中でいちばん外側に置く (履歴・題名より先にドラッグを決める)
            install_drag_settling(self, self.move_gizmo)
        self.panel_layout = install_panel_layout(self)      # 部品が全部付いた後で並べ直す
        fit_to_screen(self)
        install_update_action(self)
