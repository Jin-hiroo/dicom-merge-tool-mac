"""view_bar.py: 3D ビューの下の表示バーと、画面レイアウトの切替。"""
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "macos"))

if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") \
        and not os.environ.get("QT_QPA_PLATFORM"):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

import launcher  # noqa: E402

if "app.core.session" not in sys.modules:
    launcher.configure_paths(Path(tempfile.mkdtemp(prefix="head3Dv1-test-")))
os.environ["HEAD3DV1_NO_RESTORE"] = "1"
os.environ["HEAD3DV1_SETTINGS_SCOPE"] = "test-view-bar"

from PyQt5 import QtCore, QtGui, QtWidgets  # noqa: E402

import view_bar  # noqa: E402
from view_bar import (BAR_H, ITEMS, LAYOUT_3D, LAYOUT_QUAD, LAYOUT_SLICES,  # noqa: E402
                      LAYOUT_SPLIT, PAD, SEPARATOR, SETTINGS_KEY, bar_width, item_at,
                      item_slots, layout_parts, normalize_layout, paint_bar, place_bar)

needs_screen = pytest.mark.skipif(os.environ.get("QT_QPA_PLATFORM") == "offscreen",
                                  reason="メインウィンドウ (VTK) は実画面が必要")


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    QtCore.QSettings("head3Dv1", "test-view-bar").clear()
    yield app
    QtCore.QSettings("head3Dv1", "test-view-bar").clear()


_windows = []


@pytest.fixture(autouse=True)
def _delete_windows():
    """作ったウィンドウはテストごとに確実に消す。

    バーやビューキューブはウィンドウと互いに参照し合うので、参照カウントでは
    消えない。後でガベージコレクションが属性を消した後に Qt がそのウィンドウへ
    イベントを送ると、PyQt は例外でプロセスごと終わる (Windows では 0xC0000409)。
    アプリのメインウィンドウは 1 つだけなので、テストのときだけの問題。
    """
    yield
    import gc

    from PyQt5 import sip
    while _windows:
        window = _windows.pop()
        if not sip.isdeleted(window):
            window.close()
            sip.delete(window)
    gc.collect()


# -- 純粋な計算 --------------------------------------------------------------
def test_normalize_layout_falls_back_to_split():
    assert normalize_layout("quad") == LAYOUT_QUAD
    assert normalize_layout(None) == LAYOUT_SPLIT
    assert normalize_layout("bogus") == LAYOUT_SPLIT


def test_layout_parts():
    assert layout_parts(LAYOUT_3D) == {"viewer3d": True, "viewer2d": False, "quad": False}
    assert layout_parts(LAYOUT_SPLIT) == {"viewer3d": True, "viewer2d": True, "quad": False}
    assert layout_parts(LAYOUT_SLICES) == {"viewer3d": False, "viewer2d": True, "quad": False}
    assert layout_parts(LAYOUT_QUAD) == {"viewer3d": True, "viewer2d": False, "quad": True}


def test_item_slots_are_contiguous():
    slots = item_slots()
    assert [name for name, _, _ in slots] == list(ITEMS)
    for (_, left, width), (_, nxt, _) in zip(slots, slots[1:]):
        assert left + width == nxt
    name, left, width = slots[-1]
    assert bar_width() == left + width + PAD


def test_item_at_finds_icons_not_separators():
    slots = item_slots()
    for name, left, width in slots:
        hit = item_at(left + width / 2, PAD + 5, slots)
        assert hit == (None if name == SEPARATOR else name)
    assert item_at(1, PAD + 5, slots) is None                 # 左の余白
    assert item_at(slots[0][1] + 3, 1, slots) is None         # 上の余白


def test_place_bar_centers_at_bottom():
    w = bar_width()
    x, y, bw, bh = place_bar(800, 600, w, BAR_H)
    assert (bw, bh) == (w, BAR_H)
    assert abs((x + w / 2) - 400) <= 1
    assert y + BAR_H == 600 - view_bar.BOTTOM


def test_place_bar_avoids_view_cube_or_hides():
    w = bar_width()
    # 低くて狭いビュー: 真ん中に置くとキューブに重なるので左へずらす
    cube = (300 - 6 - 112, 6, 112, 112)
    avoid = (420 - 6 - 112, 6, 112, 112)
    rect = place_bar(420, 140, w, BAR_H, avoid=avoid)
    assert rect is not None
    x, y, bw, bh = rect
    ax, ay, aw, ah = avoid
    assert x < (420 - w) // 2                                 # 真ん中より左
    assert x + bw <= ax - view_bar.GAP or y >= ay + ah
    # どうしても収まらなければ出さない
    assert place_bar(w + 10, 400, w, BAR_H) is None
    assert place_bar(800, BAR_H + 5, w, BAR_H) is None
    assert place_bar(260, 130, w, BAR_H, avoid=cube) is None


def test_paint_bar_size_follows_pixel_ratio(qapp):
    one = paint_bar({}, 1.0)
    two = paint_bar({}, 2.0)
    assert two.width() == 2 * one.width() and two.height() == 2 * one.height()
    assert one.width() == bar_width() + 2 * view_bar.SHADOW
    # 真ん中は不透明 (バーの地)、隅は透明 (角の丸みと影の外)
    assert QtGui.QColor(one.pixel(one.width() // 2, one.height() // 2)).alpha() > 200
    assert QtGui.QColor.fromRgba(one.pixel(0, 0)).alpha() == 0


def test_image_to_vtk_flips_rows(qapp):
    image = QtGui.QImage(3, 2, QtGui.QImage.Format_RGBA8888)
    image.fill(QtCore.Qt.black)
    image.setPixelColor(0, 0, QtGui.QColor(255, 0, 0))       # 左上
    data = view_bar.image_to_vtk(image)
    from vtkmodules.util import numpy_support
    rgba = numpy_support.vtk_to_numpy(data.GetPointData().GetScalars()).reshape(2, 3, 4)
    assert tuple(rgba[1, 0, :3]) == (255, 0, 0)               # VTK では上の行が後ろ


# -- メインウィンドウ ----------------------------------------------------------
def _window():
    import mac_window
    window = mac_window.MacMainWindow()
    _windows.append(window)
    window.viewer3d.interactor.GetRenderWindow().SetSize(800, 600)
    window.viewer3d.interactor.resize(800, 600)
    return window


def _surface():
    import vtk
    sphere = vtk.vtkSphereSource()
    sphere.Update()
    return sphere.GetOutput()


@needs_screen
def test_bar_replaces_toolbar_and_keeps_controls(qapp):
    window = _window()
    bar = window.view_bar
    assert bar is not None
    assert bar.toolbar_row.isHidden()
    # 元コードの部品は小窓へ移っただけで、シグナルは生きている
    assert bar.clip_popover.isAncestorOf(window.clip_slider)
    assert bar.opacity_popover.isAncestorOf(window.moving_opacity)
    assert not window.clip_slider.isEnabled()
    window.clip_check.setChecked(True)
    assert window.clip_slider.isEnabled()
    assert bar.states()["section"]["active"]
    window.close()


@needs_screen
def test_bar_click_toggles_visibility_without_reaching_vtk(qapp):
    window = _window()
    bar = window.view_bar
    bar.layout_bar()
    rect = bar.item_rect("fixed")
    pos = QtCore.QPointF(rect.center())
    press = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, pos, QtCore.Qt.LeftButton,
                              QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
    release = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonRelease, pos, QtCore.Qt.LeftButton,
                                QtCore.Qt.NoButton, QtCore.Qt.NoModifier)
    assert window.show_fixed.isChecked()
    assert bar.eventFilter(bar.interactor, press) is True      # VTK には渡さない
    assert bar.pressed == "fixed"
    assert bar.eventFilter(bar.interactor, release) is True
    assert not window.show_fixed.isChecked()

    # バーの外は VTK (回転など) にそのまま渡す
    outside = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, QtCore.QPointF(20, 20),
                                QtCore.Qt.LeftButton, QtCore.Qt.LeftButton,
                                QtCore.Qt.NoModifier)
    assert bar.eventFilter(bar.interactor, outside) is False

    # プレビューでは目のアイコンは押せない (元コードがチェックボックスを無効にする)
    window.show_moving.setEnabled(False)
    assert bar.hit(QtCore.QPoint(bar.item_rect("moving").center()))[1] is None
    window.close()


@needs_screen
def test_display_style_applies_to_new_surfaces(qapp):
    window = _window()
    bar = window.view_bar
    viewer = window.viewer3d
    viewer.set_surface("fixed", _surface())
    bar.set_style(view_bar.STYLE_WIREFRAME)
    assert viewer._actors["fixed"].GetProperty().GetRepresentation() == 1
    viewer.set_surface("moving", _surface())                  # 後から作ったものも同じ
    assert viewer._actors["moving"].GetProperty().GetRepresentation() == 1
    bar.set_style(view_bar.STYLE_SURFACE)
    assert viewer._actors["moving"].GetProperty().GetRepresentation() == 2
    window.close()


@needs_screen
def test_layouts_switch_and_persist(qapp):
    window = _window()
    layouts = window.view_bar.layouts
    viewer3d, viewer2d = window.viewer3d, window.viewer2d
    top = viewer3d.parentWidget()
    win_id = int(viewer3d.interactor.winId())

    layouts.set_layout(LAYOUT_3D)
    assert viewer2d.isHidden() and not viewer3d.isHidden()
    assert window._qsettings().value(SETTINGS_KEY) == LAYOUT_3D

    layouts.set_layout(LAYOUT_QUAD)
    assert viewer2d.isHidden() and not layouts.quad_bottom.isHidden()
    assert not layouts.quad[0].isHidden()
    # 3D のビューは別の親へ移していない (VTK の描画先がそのまま)
    assert viewer3d.parentWidget() is top
    assert int(viewer3d.interactor.winId()) == win_id

    # 断面のみは 3D の初期化の後でないと隠さない (macOS で初期化に失敗しないように)
    layouts._initialized = False
    layouts.set_layout(LAYOUT_SLICES)
    assert layouts._pending == LAYOUT_SLICES and not viewer3d.isHidden()
    layouts._initialized = True
    layouts.set_layout(LAYOUT_SLICES)
    assert viewer3d.isHidden() and not viewer2d.isHidden()
    assert layouts.corner is not None and not layouts.corner.isHidden()

    layouts.set_layout(LAYOUT_SPLIT)
    assert not viewer3d.isHidden() and not viewer2d.isHidden()
    assert layouts.quad_bottom.isHidden() and layouts.corner.isHidden()
    window.close()

    # 次に開いたときは前回のレイアウト
    window._qsettings().setValue(SETTINGS_KEY, LAYOUT_QUAD)
    again = _window()
    assert again.view_bar.layouts.layout == LAYOUT_QUAD
    assert again.viewer2d.isHidden()
    again.close()
    window._qsettings().setValue(SETTINGS_KEY, LAYOUT_SPLIT)


@needs_screen
def test_quad_slices_follow_upstream_calls(qapp):
    from app.core.volume import Volume
    from app.ui.viewer2d import PLANES
    window = _window()
    layouts = window.view_bar.layouts
    arr = np.full((8, 8, 8), -1000, np.int16)
    arr[2:6, 2:6, 2:6] = 800
    volume = Volume(arr, (1.0, 1.0, 1.0), (0.0, 0.0, 0.0), np.eye(3))

    window.viewer2d.set_volumes(volume, None, 250.0)          # 元コードと同じ呼び方
    for view in layouts.quad:
        assert view._fixed is volume
    layouts.set_layout(LAYOUT_QUAD)
    for view in layouts.quad:
        axis = PLANES[view.plane][1]                          # 絵は軸の番号で持っている
        assert view._canvases[axis]._pixmap is not None         # 4 分割では 3 面とも描く
    matrix = np.eye(4)
    window.viewer2d.set_transform(matrix)
    assert all(view._transform is matrix for view in layouts.quad)
    window.viewer2d.alpha_slider.setValue(30)
    assert all(view.alpha_slider.value() == 30 for view in layouts.quad)
    window.viewer2d.clear()
    assert all(view._fixed is None for view in layouts.quad)
    layouts.set_layout(LAYOUT_SPLIT)
    window.close()


@needs_screen
def test_layout_shortcuts_do_not_clash(qapp):
    window = _window()
    keys = {a.shortcut().toString() for a in window.findChildren(QtWidgets.QAction)
            if not a.shortcut().isEmpty() and a not in window.view_bar.layouts.actions.values()}
    mine = {a.shortcut().toString() for a in window.view_bar.layouts.actions.values()}
    assert mine == {"Alt+1", "Alt+2", "Alt+3", "Alt+4"}
    assert not keys & mine
    shortcuts = {s.key().toString() for s in window.findChildren(QtWidgets.QShortcut)}
    assert not shortcuts & mine
    menus = [a.text() for a in window.menuBar().actions()]
    assert "表示" in menus
    window.close()


def _mouse(kind, pos, button, buttons):
    return QtGui.QMouseEvent(kind, QtCore.QPointF(pos), button, buttons, QtCore.Qt.NoModifier)


@needs_screen
def test_drag_started_outside_keeps_its_release(qapp):
    """外で回転を始めてからバーの上で別のボタンを押しても、回転の終わりは VTK に届く。"""
    window = _window()
    bar = window.view_bar
    bar.layout_bar()
    on_bar = bar.item_rect("fixed").center()
    L, R = QtCore.Qt.LeftButton, QtCore.Qt.RightButton
    press = QtCore.QEvent.MouseButtonPress
    release = QtCore.QEvent.MouseButtonRelease
    assert bar.eventFilter(bar.interactor, _mouse(press, QtCore.QPoint(20, 20), L, L)) is False
    assert bar.eventFilter(bar.interactor, _mouse(press, on_bar, R, L | R)) is False
    assert bar.eventFilter(bar.interactor, _mouse(release, on_bar, R, L)) is False
    assert bar.eventFilter(bar.interactor, _mouse(release, on_bar, L, QtCore.Qt.NoButton)) is False
    assert window.show_fixed.isChecked()
    window.close()


@needs_screen
def test_vtk_key_style_change_updates_menu(qapp):
    window = _window()
    bar = window.view_bar
    window.viewer3d.set_surface("fixed", _surface())
    window.viewer3d._actors["fixed"].GetProperty().SetRepresentationToWireframe()   # VTK の W
    bar._sync_style_from_actors()
    assert bar.style == view_bar.STYLE_WIREFRAME
    assert bar.style_actions[view_bar.STYLE_WIREFRAME].isChecked()
    window.close()


@needs_screen
def test_no_render_before_vtk_initialize(qapp):
    """表示前 (元コードが initialize を呼ぶ前) にはバーもレイアウトも 3D を描かない。"""
    window = _window()
    calls = []
    window.viewer3d.interactor.GetRenderWindow().AddObserver(
        "StartEvent", lambda *_: calls.append(1))
    window.view_bar.layouts.set_layout(LAYOUT_3D)
    window.view_bar.redraw()
    window.view_bar.set_style(view_bar.STYLE_POINTS)
    assert calls == []
    window.close()


@needs_screen
def test_quad_slices_share_slice_positions(qapp):
    window = _window()
    layouts = window.view_bar.layouts
    main = window.viewer2d._sliders
    for view in layouts.quad:
        for axis, slider in view._sliders.items():
            main[axis].setValue(88)
            assert slider.value() == 88
            slider.setValue(12)
            assert main[axis].value() == 12
    window.close()


@needs_screen
def test_no_bar_without_view_cube(qapp, monkeypatch):
    """ビューキューブが無いときは元のツールバー (視点のボタンつき) を残す。"""
    import mac_window
    monkeypatch.setattr(mac_window, "install_view_cube", lambda _viewer: None)
    window = mac_window.MacMainWindow()
    _windows.append(window)
    assert window.view_bar is None
    front = next(b for b in window.findChildren(QtWidgets.QPushButton) if b.text() == "前")
    assert front.isVisibleTo(window)
    window.close()


@needs_screen
def test_late_failure_leaves_controls_in_toolbar(qapp, monkeypatch):
    import mac_window

    def boom(self):
        raise RuntimeError("late failure")
    monkeypatch.setattr(view_bar.ViewBar, "_make_actor", boom)
    window = mac_window.MacMainWindow()
    _windows.append(window)
    assert window.view_bar is None
    row = view_bar._toolbar_row(window)
    for name in ("clip_check", "clip_slider", "moving_opacity"):
        assert row.isAncestorOf(getattr(window, name))
    window.close()


def test_place_bar_avoids_cube_and_measure_buttons():
    """キューブの下の計測・名前付きビューのボタンにも重ねない (低いビューで重なっていた)。"""
    import measure
    w = bar_width()

    def overlaps(a, b):
        return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] \
            and b[1] < a[1] + a[3]

    for view_w, view_h in ((320, 168), (480, 168), (560, 200), (800, 600), (420, 140)):
        cube = (view_w - 6 - 112, 6, 112, 112)
        buttons = measure.button_rect(view_w, view_h)
        rect = place_bar(view_w, view_h, w, BAR_H, avoid=[cube, buttons])
        if rect is not None:
            assert not overlaps(rect, cube) and not overlaps(rect, buttons), (view_w, view_h)
    # 320 x 168: 真ん中ではボタンに重なり、左へずらすと収まらないので出さない
    assert place_bar(320, 168, w, BAR_H,
                     avoid=[(202, 6, 112, 112), measure.button_rect(320, 168)]) is None
    # 収まるなら左へずらして出す
    rect = place_bar(480, 168, w, BAR_H,
                     avoid=[(362, 6, 112, 112), measure.button_rect(480, 168)])
    assert rect is not None and rect[0] + rect[2] <= measure.button_rect(480, 168)[0]


def _resize_view(window, w, h):
    window.viewer3d.interactor.resize(w, h)
    window.viewer3d.interactor.GetRenderWindow().SetSize(w, h)


@needs_screen
def test_short_view_bar_leaves_measure_buttons_clickable(qapp):
    """320 x 168 の 3D ビューで、バーが定規とカメラのボタンを覆って押下を取らない。"""
    window = _window()
    bar, tool = window.view_bar, window.measure.tool3d
    _resize_view(window, 320, 168)
    bar._sync()
    x, y, bw, bh = tool.button_rect(320, 168)
    for cx in (x + 4, x + bw - 4):                    # 定規 (左) とカメラ (右) のボタン
        pos = QtCore.QPointF(cx, y + bh / 2)
        press = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, pos, QtCore.Qt.LeftButton,
                                  QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        assert bar.hit(pos.toPoint()) == (False, None)
        assert bar.eventFilter(bar.interactor, press) is False      # VTK (計測) に渡す
    window.close()


@needs_screen
def test_hidden_bar_does_not_block_gizmo_handles(qapp):
    """置けずに隠したバーのレンダラーは描かず、移動ハンドルをふさがない。"""
    window = _window()
    bar, gizmo = window.view_bar, window.move_gizmo
    if gizmo is None:
        pytest.skip("移動ハンドルなし")
    bar._sync()
    assert bar.rect is not None and bar.renderer.GetDraw()
    x, y, w, h = bar.rect
    point = (x + w // 2, 600 - (y + h // 2))            # バーの真ん中 (VTK の向き、下が 0)
    assert gizmo._covered(*point)                     # 出ているバーの上ではつかまない
    window.viewer3d.interactor.resize(150, 600)       # バーが入らない幅
    bar._sync()
    assert bar.rect is None and not bar.actor.GetVisibility()
    assert not bar.renderer.GetDraw()
    assert not gizmo._covered(*point)                 # 前の場所はもうふさがない
    window.viewer3d.interactor.resize(800, 600)       # 広げればまた出る
    bar._sync()
    assert bar.rect is not None and bar.renderer.GetDraw() and gizmo._covered(*point)
    window.close()


@needs_screen
def test_view_menu_reaches_bar_controls_when_bar_is_hidden(qapp):
    """バーを出せないほど小さいビューでも、表示メニューから透過・断面・表示スタイルに届く。"""
    window = _window()
    bar = window.view_bar
    view = next(a.menu() for a in window.menuBar().actions() if a.text() == "表示")
    texts = [a.text() for a in view.actions()]
    assert "Moving の透過…" in texts and "断面…" in texts and "表示スタイル" in texts
    assert "全体表示" in texts
    window.viewer3d.interactor.resize(150, 120)
    bar._sync()
    assert bar.rect is None
    # 全体表示も届く (向きを変えずに全体を写す元コードのボタンを押す)
    assert bar.fit_button is not None
    fits = []
    bar.fit_button.clicked.connect(lambda *_: fits.append(1))
    bar.menu_actions["fit"].trigger()
    assert fits == [1]
    bar.menu_actions["section"].trigger()
    assert bar.clip_popover.isVisible()
    bar.clip_popover.hide()
    bar.menu_actions["opacity"].trigger()
    assert bar.opacity_popover.isVisible()
    bar.opacity_popover.hide()
    window.close()


@needs_screen
def test_split_goes_side_by_side_when_wide_and_does_not_drift(qapp):
    window = _window()
    layouts = window.view_bar.layouts
    window.show()
    qapp.processEvents()
    layouts.set_layout(LAYOUT_SPLIT, save=False)
    splitter = layouts.splitter
    qapp.processEvents()
    # 断面を描き直しても 3D の幅を奪っていかない
    before = splitter.sizes()
    for _ in range(5):
        window.viewer2d.refresh()
        qapp.processEvents()
    assert splitter.sizes() == before
    # 窓の大きさが変わっただけでは、3D の割合は覚え直さない
    assert layouts._split_ratios == {QtCore.Qt.Vertical: view_bar.SPLIT_RATIO,
                                     QtCore.Qt.Horizontal: view_bar.SIDE_BY_SIDE_RATIO}
    splitter.resize(view_bar.SIDE_BY_SIDE + 100, 500)
    assert splitter.orientation() == QtCore.Qt.Horizontal
    # 境目の少し下まではそのまま、狭くなったら上下に積む
    splitter.resize(view_bar.SIDE_BY_SIDE - 20, 500)
    assert splitter.orientation() == QtCore.Qt.Horizontal
    splitter.resize(view_bar.SIDE_BY_SIDE - 60, 500)
    assert splitter.orientation() == QtCore.Qt.Vertical
    splitter.resize(view_bar.SIDE_BY_SIDE + 100, 500)
    # ユーザーが動かした割合は、狭くして上下に積んでから戻しても残る
    splitter.moveSplitter(int(splitter.width() * 0.6), 1)
    chosen = layouts._split_ratios[QtCore.Qt.Horizontal]
    assert chosen == pytest.approx(0.6, abs=0.02)
    splitter.resize(view_bar.SIDE_BY_SIDE - 300, 500)
    assert splitter.orientation() == QtCore.Qt.Vertical
    splitter.resize(view_bar.SIDE_BY_SIDE + 100, 500)
    assert splitter.sizes()[0] / sum(splitter.sizes()) == pytest.approx(chosen, abs=0.02)
    assert layouts._split_ratios[QtCore.Qt.Vertical] == view_bar.SPLIT_RATIO
    layouts.set_layout(LAYOUT_QUAD, save=False)
    assert splitter.orientation() == QtCore.Qt.Vertical
    window.close()
