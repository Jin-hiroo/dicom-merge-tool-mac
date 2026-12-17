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
