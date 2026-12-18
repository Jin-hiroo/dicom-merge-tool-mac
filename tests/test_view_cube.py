"""view_cube.py: 3D ビュー右上のビューキューブ。"""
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
os.environ["HEAD3DV1_SETTINGS_SCOPE"] = "test-view-cube"

from PyQt5 import QtCore, QtWidgets  # noqa: E402

import view_cube  # noqa: E402
from view_cube import HOME, region_at, region_patches, up_for  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    QtCore.QSettings("head3Dv1", "test-view-cube").clear()


def test_region_at_face_edge_corner():
    assert region_at((0.0, -0.5, 0.1)) == (0, -1, 0)            # 面の真ん中
    assert region_at((0.45, -0.5, 0.0)) == (1, -1, 0)           # 右の辺
    assert region_at((0.45, -0.5, 0.45)) == (1, -1, 1)          # 右上の角
    assert region_at((-0.2, 0.1, 0.5)) == (0, 0, 1)             # 上の面


def test_region_patches_count():
    def quads(region):
        return region_patches(region).GetNumberOfPolys()
    assert quads((0, 0, 1)) == 1
    assert quads((1, -1, 0)) == 2
    assert quads((1, -1, 1)) == 3


def test_up_for_keeps_body_axis_up_and_reads_top_face():
    assert np.allclose(up_for((0, -1, 0)), (0, 0, 1))
    assert np.allclose(up_for((0, 0, 1)), (0, 1, 0))           # 上: 後ろ側が画面の上
    assert np.allclose(up_for((0, 0, -1)), (0, -1, 0))
    d = np.array([1.0, -1.0, 1.0]) / np.sqrt(3)
    up = up_for(d)
    assert abs(np.dot(up, d)) < 1e-9 and up[2] > 0


def _window():
    import mac_window
    window = mac_window.MacMainWindow()
    # macOS では表示してから初期化する (表示しないと描画先が 100x30 のままで、点を拾えない)
    window.show()
    QtWidgets.QApplication.processEvents()
    window.viewer3d.initialize()
    window.viewer3d.interactor.resize(640, 480)
    window.viewer3d.interactor.GetRenderWindow().SetSize(640, 480)
    return window


def _display(cube, world):
    ren = cube.renderer
    ren.SetWorldPoint(*world, 1.0)
    ren.WorldToDisplay()
    x, y, _ = ren.GetDisplayPoint()
    return int(round(x)), int(round(y))


def test_cube_replaces_view_buttons(qapp):
    window = _window()
    assert window.view_cube is not None
    names = {"前", "後", "左", "右", "上", "下", "全体"}
    buttons = [b for b in window.findChildren(QtWidgets.QPushButton) if b.text() in names]
    assert len(buttons) == 7 and all(b.isHidden() for b in buttons)
    # 元コードの残りの部品 (表示切替・断面) は見えたまま
    assert not window.show_fixed.isHidden() and not window.clip_check.isHidden()
    window.close()


def test_cube_click_turns_camera(qapp):
    window = _window()
    cube = window.view_cube
    viewer = window.viewer3d
    viewer.set_view("前 (A)")
    cube._sync()
    cam = viewer.renderer.GetActiveCamera()
    distance = cam.GetDistance()

    # 正面から見ているので、キューブの真ん中は「前」の面、右上の隅は家のアイコン
    x, y = _display(cube, (0.0, -0.5, 0.0))
    assert cube.hit(x, y) == (0, -1, 0)
    x0, y0, x1, y1 = cube.renderer.GetViewport()
    w, h = cube.window.GetSize()
    assert cube.hit(int(x0 * w) + 6, int(y1 * h) - 6) == HOME
    assert cube.hit(int(x0 * w) - 20, int(y0 * h) - 20) is None   # キューブの外

    # 右の辺を押して離すと、右斜め前から見る (アニメーションは stop で最後まで進める)
    x, y = _display(cube, (0.45, -0.5, 0.0))
    viewer.interactor.SetEventPosition(x, y)
    cube._on_press()
    assert cube.pressed == (1, -1, 0)
    cube._on_release()
    assert cube.pressed is None
    cube.stop()
    position = np.asarray(cam.GetPosition()) - np.asarray(cam.GetFocalPoint())
    assert np.allclose(position / np.linalg.norm(position), np.array([1, -1, 0]) / np.sqrt(2))
    assert np.allclose(cam.GetViewUp(), (0, 0, 1))
    assert cam.GetDistance() == pytest.approx(distance)

    # 上の面: 字がまっすぐ読める向き (後ろ側が画面の上)
    cube.go((0, 0, 1))
    cube.stop()
    assert np.allclose(cam.GetDirectionOfProjection(), (0, 0, -1))
    assert np.allclose(cam.GetViewUp(), (0, 1, 0))
    window.close()


def _send(window, event, x, y):
    """Qt を通さず、VTK の操作イベントを本物の経路 (操作スタイルの監視) で送る。"""
    iren = window.viewer3d.interactor.GetRenderWindow().GetInteractor()
    iren.SetEventInformation(x, y, 0, 0, "\0", 0)
    iren.InvokeEvent(event)


def test_mouse_events_reach_cube_and_trackball(qapp):
    window = _window()
    cube = window.view_cube
    viewer = window.viewer3d
    viewer.set_view("前 (A)")
    cube._sync()
    cam = viewer.renderer.GetActiveCamera()

    # キューブの外を押すと元の回転が始まり、離すと終わる
    _send(window, "LeftButtonPressEvent", 40, 40)
    assert cube.style.GetState() != 0 and cube.pressed is None
    _send(window, "LeftButtonReleaseEvent", 40, 40)
    assert cube.style.GetState() == 0

    # キューブを押しても回転は始まらず、同じ場所で離すとその向きへ回り始める
    x, y = _display(cube, (0.0, -0.5, 0.0))
    _send(window, "LeftButtonPressEvent", x, y)
    assert cube.style.GetState() == 0 and cube.pressed == (0, -1, 0)
    _send(window, "LeftButtonReleaseEvent", x, y)
    assert cube._anim is not None
    cube.stop()

    # キューブを押してから外で離すと何もしない
    before = cam.GetPosition()
    x, y = _display(cube, (0.0, -0.5, 0.0))
    _send(window, "LeftButtonPressEvent", x, y)
    _send(window, "LeftButtonReleaseEvent", 40, 40)
    assert cube._anim is None and cam.GetPosition() == before
    window.close()


def test_press_during_animation_stops_where_it_is(qapp):
    window = _window()
    cube = window.view_cube
    viewer = window.viewer3d
    viewer.set_view("前 (A)")
    cube._sync()
    cam = viewer.renderer.GetActiveCamera()
    cube.go((0, 0, 1))                       # 真上へ回し始めたところ
    shown = cam.GetDirectionOfProjection()
    _send(window, "RightButtonPressEvent", 40, 40)
    _send(window, "RightButtonReleaseEvent", 40, 40)
    assert cube._anim is None and not cube.timer.isActive()
    assert np.allclose(cam.GetDirectionOfProjection(), shown)   # 真上まで飛ばない
    assert not np.allclose(cam.GetDirectionOfProjection(), (0, 0, -1))
    window.close()


def test_hover_is_cleared_when_view_turns(qapp):
    window = _window()
    cube = window.view_cube
    window.viewer3d.set_view("前 (A)")
    cube._sync()
    x, y = _display(cube, (0.45, -0.5, 0.0))
    _send(window, "MouseMoveEvent", x, y)
    assert cube.hover == (1, -1, 0) and cube.highlight.GetVisibility()
    cube.go((1, -1, 0))
    assert cube.hover is None and not cube.highlight.GetVisibility()
    cube.stop()
    window.close()


def test_close_during_animation_stops_timer(qapp):
    window = _window()
    cube = window.view_cube
    cube.go((1, 0, 0))
    window.close()
    assert not cube.timer.isActive()
    assert not cube.style.HasObserver("LeftButtonPressEvent")


def test_install_failure_keeps_buttons(qapp, monkeypatch):
    import mac_window

    def broken(*_a, **_k):
        raise RuntimeError("no OpenGL")
    monkeypatch.setattr(view_cube.ViewCube, "__init__", broken)
    window = mac_window.MacMainWindow()
    assert window.view_cube is None
    front = next(b for b in window.findChildren(QtWidgets.QPushButton) if b.text() == "前")
    assert not front.isHidden()
    window.close()


def test_late_install_failure_is_rolled_back(qapp, monkeypatch):
    import mac_window
    original = view_cube.ViewCube._observe
    calls = []

    def flaky(self, *args, **kwargs):
        calls.append(args[1])
        if len(calls) == 4:                  # 操作スタイルに一部付けた後で失敗させる
            raise RuntimeError("late failure")
        return original(self, *args, **kwargs)
    monkeypatch.setattr(view_cube.ViewCube, "_observe", flaky)
    # 真ん中の XYZ 軸も描画の監視を付けるので、キューブの後始末だけを見るため外す
    monkeypatch.setattr(mac_window, "install_center_axes", lambda _viewer: None)
    # 下の表示バーも描画先を足すので外す
    monkeypatch.setattr(mac_window, "install_view_bar", lambda _window: None)
    # 移動ハンドルも重ね描き用のレンダラーを足すので外す
    monkeypatch.setattr(mac_window, "install_move_gizmo", lambda _window: None)
    monkeypatch.setattr(mac_window, "install_measure", lambda _window: None)  # 計測も同じ
    window = mac_window.MacMainWindow()
    assert window.view_cube is None
    viewer = window.viewer3d
    assert viewer.interactor.GetRenderWindow().GetRenderers().GetNumberOfItems() == 1
    style = viewer.interactor.GetInteractorStyle()
    assert not style.HasObserver("LeftButtonPressEvent")
    assert not viewer.renderer.HasObserver("StartEvent")
    assert not next(b for b in window.findChildren(QtWidgets.QPushButton)
                    if b.text() == "前").isHidden()
    window.close()


def test_face_labels_are_english_for_every_view():
    from app.ui.viewer3d import VIEW_DIRECTIONS
    keys = {tuple(int(v) for v in d) for d, _ in VIEW_DIRECTIONS.values()}
    assert keys == set(view_cube.FACE_LABELS)
    assert all(label.isascii() and label.isupper() for label in view_cube.FACE_LABELS.values())
