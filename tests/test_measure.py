"""measure.py: 距離の計測 (3D と 2D) と名前付きビュー。"""
import json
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
SCOPE = "test-measure"

from PyQt5 import QtCore, QtWidgets  # noqa: E402

import measure  # noqa: E402
from measure import (MEASURE, SETTINGS_KEY, VIEWS, canvas_to_plane, clean_views,  # noqa: E402
                     ease, format_mm, interpolate_camera, label_offset, merge_views,
                     next_view_name, plane_to_canvas)


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    QtCore.QSettings("head3Dv1", SCOPE).clear()


@pytest.fixture
def scope(monkeypatch):
    monkeypatch.setenv("HEAD3DV1_SETTINGS_SCOPE", SCOPE)
    QtCore.QSettings("head3Dv1", SCOPE).clear()
    yield
    QtCore.QSettings("head3Dv1", SCOPE).clear()


# ---------------------------------------------------------------------------
# 計算
# ---------------------------------------------------------------------------
def test_format_and_ease():
    assert format_mm(12.345) == "12.3 mm"
    assert format_mm(0) == "0.0 mm"
    assert ease(0) == 0 and ease(1) == 1 and ease(2) == 1
    assert ease(0.5) > 0.5                       # 最初に速く、最後にゆっくり


def test_label_offset_clears_the_line():
    # 横の線: 札は真上に、高さの半分 + すき間だけずらす
    off = label_offset((0, 0), (100, 0), (60, 20), pad=6)
    assert np.allclose(off, (0, 16))
    # 向きを逆にしても上
    assert np.allclose(label_offset((100, 0), (0, 0), (60, 20), pad=6), (0, 16))
    # 縦の線: 札は右に、幅の半分 + すき間だけずらす
    assert np.allclose(label_offset((0, 0), (0, 100), (60, 20), pad=6), (36, 0))
    # 斜めでも上向き
    assert label_offset((0, 0), (100, 100), (60, 20))[1] > 0
    # 長さ 0 の線でも上に置ける
    assert np.allclose(label_offset((5, 5), (5, 5), (60, 20), pad=6), (0, 16))


def _cam(position, focal=(0, 0, 0), up=(0, 0, 1), scale=1.0, angle=30.0):
    return {"position": position, "focal_point": focal, "view_up": up,
            "parallel_scale": scale, "view_angle": angle}


def test_interpolate_camera():
    a = _cam((0, -100, 0))
    b = _cam((400, 10, 0), focal=(0, 10, 0), angle=40.0)
    start = interpolate_camera(a, b, 0.0)
    assert np.allclose(start["position"], a["position"])
    assert np.allclose(start["view_up"], a["view_up"])
    assert interpolate_camera(a, b, 1.0) == b
    mid = interpolate_camera(a, b, 0.5)
    back = np.asarray(mid["position"]) - np.asarray(mid["focal_point"])
    # 距離は比で (100 と 400 の間は 200)、焦点は直線で、向きは 2 つの真ん中 (45 度)
    assert np.linalg.norm(back) == pytest.approx(200.0)
    assert np.allclose(mid["focal_point"], (0, 5, 0))
    assert np.allclose(back / np.linalg.norm(back), np.array([1, -1, 0]) / np.sqrt(2))
    assert np.allclose(mid["view_up"], (0, 0, 1))
    assert mid["view_angle"] == pytest.approx(35.0)


def test_named_view_lists():
    cam = _cam((0, -1, 0))
    raw = json.dumps([
        {"name": "正面", "camera": cam},
        {"name": "正面", "camera": _cam((1, 0, 0))},          # 同じ名前の 2 つ目は捨てる
        {"name": "", "camera": cam},                          # 名前が空
        {"name": "壊れた", "camera": {"position": [0, 0]}},   # カメラが壊れている
        "変な項目",
    ])
    views = clean_views(raw)
    assert [v["name"] for v in views] == ["正面"]
    assert views[0]["camera"]["position"] == [0.0, -1.0, 0.0]
    assert clean_views("not json") == [] and clean_views(None) == []

    merged = merge_views(views, [{"name": "上", "camera": cam},
                                 {"name": "正面", "camera": _cam((5, 0, 0))}])
    assert [v["name"] for v in merged] == ["正面", "上"]
    assert merged[0]["camera"]["position"] == (5, 0, 0)          # 同じ名前は置き換え
    assert next_view_name([]) == "視点 1"
    assert next_view_name([{"name": "視点 1"}, {"name": "視点 3"}]) == "視点 2"


def test_canvas_plane_mapping():
    extent = (-50.0, 50.0, 0.0, 200.0)              # 幅 100 mm、高さ 200 mm
    w, h = 101, 201                                 # 1 画素 = 1 mm
    # 左上の画素の中心は (min_u, max_v) (表示は上下反転)
    assert np.allclose(canvas_to_plane(0.5 / w, 0.5 / h, w, h, extent), (-50, 200))
    # 右下の画素の中心は (max_u, min_v)
    assert np.allclose(canvas_to_plane(1 - 0.5 / w, 1 - 0.5 / h, w, h, extent), (50, 0))
    for fx, fy in ((0.1, 0.2), (0.5, 0.5), (0.93, 0.07)):
        u, v = canvas_to_plane(fx, fy, w, h, extent)
        assert np.allclose(plane_to_canvas(u, v, w, h, extent), (fx, fy))


# ---------------------------------------------------------------------------
# 画面
# ---------------------------------------------------------------------------
def _sphere(radius=50.0, center=(0, 0, 0)):
    import vtk
    src = vtk.vtkSphereSource()
    src.SetRadius(radius)
    src.SetCenter(*center)
    src.SetThetaResolution(48)
    src.SetPhiResolution(48)
    src.Update()
    return src.GetOutput()


def _window(qapp, show=True):
    import mac_window
    window = mac_window.MacMainWindow()
    if show:
        # macOS では表示してから初期化する (表示しないと描画先が 100x30 のままで、点を拾えない)
        window.show()
        QtWidgets.QApplication.processEvents()
        window.viewer3d.initialize()
    window.viewer3d.interactor.resize(640, 480)
    window.viewer3d.interactor.GetRenderWindow().SetSize(640, 480)
    window.viewer3d.set_surface("fixed", _sphere())
    window.viewer3d.set_view("前 (A)")
    window.viewer3d.reset_camera()
    return window


def _close(window):
    """閉じて、Qt の部品も消す (VTK の描画先を作ったまま残すと、数が増えたときに落ちる)。"""
    window.close()
    window.deleteLater()
    QtWidgets.QApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)


def _send(window, event, x, y):
    """Qt を通さず、VTK の操作イベントを本物の経路 (操作スタイルの監視) で送る。"""
    iren = window.viewer3d.interactor.GetRenderWindow().GetInteractor()
    iren.SetEventInformation(int(x), int(y), 0, 0, "\0", 0)
    iren.InvokeEvent(event)


def _display(tool, world):
    tool._sync()
    return tool._display(np.asarray(world, float))


def _click(window, xy):
    _send(window, "LeftButtonPressEvent", *xy)
    _send(window, "LeftButtonReleaseEvent", *xy)


def test_installed_with_menu_and_buttons(qapp, scope):
    window = _window(qapp)
    m = window.measure
    assert m is not None and m.tool2d is not None
    menus = {a.text(): a.menu() for a in window.menuBar().actions() if a.menu()}
    assert "表示" in menus
    texts = [a.text() for a in menus["表示"].actions()]
    assert "距離を測る" in texts and "名前付きビュー" in texts
    assert m.action.shortcut().toString() == "M"
    # ボタンはキューブの真下
    m.tool3d._sync()
    bx0, by0, bx1, by1 = m.tool3d.buttons.GetViewport()
    cx0, cy0, cx1, cy1 = window.view_cube.renderer.GetViewport()
    assert by1 <= cy0 and bx0 >= cx0 - 1e-6 and bx1 <= cx1 + 1e-6
    _close(window)


def test_two_clicks_measure_distance_on_surface(qapp, scope):
    window = _window(qapp)
    m = window.measure
    tool = m.tool3d
    m.action.setChecked(True)
    assert tool.active and m.escape.isEnabled()

    # 正面から見た球の、左右の端の近く (y は手前側の面)
    a = _display(tool, (-30, -40, 0))
    b = _display(tool, (30, -40, 0))
    _click(window, a)
    assert tool.pending is not None and tool.style.GetState() == 0     # 回転は始まらない
    _click(window, b)
    assert tool.pending is None and len(tool.measurements) == 1
    pa, pb = (p.position(window.viewer3d.renderer) for p in tool.measurements[0])
    assert np.linalg.norm(pa) == pytest.approx(50.0, abs=0.5)          # 球の表面
    assert abs(pa[0] - pb[0]) == pytest.approx(60.0, abs=1.0)
    assert m.clear_action.isEnabled()
    tool._sync()
    assert tool._labels[0].GetVisibility()

    # 空をクリックしても点は置かない
    _click(window, (5, 5))
    assert tool.pending is None and len(tool.measurements) == 1

    # Esc (計測を終える) ですべて消える
    m.escape.activated.emit()
    assert not tool.active and not m.action.isChecked()
    assert tool.measurements == [] and not m.clear_action.isEnabled()
    _close(window)


def test_drag_still_rotates_while_measuring(qapp, scope):
    window = _window(qapp)
    m = window.measure
    tool = m.tool3d
    m.action.setChecked(True)
    cam = window.viewer3d.renderer.GetActiveCamera()
    before = cam.GetPosition()
    x, y = _display(tool, (0, -40, 0))
    _send(window, "LeftButtonPressEvent", x, y)
    assert tool.style.GetState() == 0
    _send(window, "MouseMoveEvent", x + 30, y)
    assert tool.style.GetState() != 0                       # ドラッグで回転が始まった
    _send(window, "MouseMoveEvent", x + 60, y)
    _send(window, "LeftButtonReleaseEvent", x + 60, y)
    assert tool.style.GetState() == 0
    assert tool.pending is None and tool.measurements == []
    assert not np.allclose(cam.GetPosition(), before)
    _close(window)


def test_clicks_pass_through_when_not_measuring_and_on_cube(qapp, scope):
    window = _window(qapp)
    tool = window.measure.tool3d
    cube = window.view_cube
    # 計測していないときは、元どおり回転が始まる
    _send(window, "LeftButtonPressEvent", 40, 40)
    assert tool.style.GetState() != 0
    _send(window, "LeftButtonReleaseEvent", 40, 40)
    assert tool.style.GetState() == 0

    # 計測中でも、キューブを押せばキューブが受ける
    window.measure.action.setChecked(True)
    cube._sync()
    ren = cube.renderer
    ren.SetWorldPoint(0.0, -0.5, 0.0, 1.0)
    ren.WorldToDisplay()
    x, y, _ = ren.GetDisplayPoint()
    _send(window, "LeftButtonPressEvent", int(x), int(y))
    assert cube.pressed == (0, -1, 0) and tool.pending is None
    _send(window, "LeftButtonReleaseEvent", int(x), int(y))
    assert cube._anim is not None
    cube.stop()
    _close(window)


def test_measure_button_toggles(qapp, scope):
    window = _window(qapp)
    m = window.measure
    tool = m.tool3d
    tool._sync()
    x0, y0, x1, y1 = tool.buttons.GetViewport()
    w, h = tool.window.GetSize()
    x = int((x0 + (x1 - x0) * 0.2) * w)
    y = int((y0 + y1) / 2 * h)
    assert tool.button_at(x, y) == MEASURE
    assert tool.button_at(int((x0 + (x1 - x0) * 0.8) * w), y) == VIEWS
    _click(window, (x, y))
    assert tool.style.GetState() == 0
    qapp.processEvents()                                    # ボタンはイベントの後で動く
    assert m.action.isChecked() and tool.active
    _click(window, (x, y))
    qapp.processEvents()
    assert not m.action.isChecked()
    _close(window)


def test_point_follows_moving_series(qapp, scope):
    import vtk
    window = _window(qapp)
    viewer = window.viewer3d
    viewer.set_surface("moving", _sphere(20.0, (0, -60, 0)))
    m = window.measure
    tool = m.tool3d
    m.action.setChecked(True)
    _click(window, _display(tool, (0, -80, 0)))              # Moving の手前の面
    _click(window, _display(tool, (40, -40, 0)))             # Fixed
    assert len(tool.measurements) == 1
    first = tool.measurements[0][0]
    assert first.actor is viewer._actors["moving"]
    before = first.position(viewer.renderer).copy()
    t = vtk.vtkTransform()
    t.Translate(0, 0, 10)
    viewer.set_transform("moving", t)
    assert np.allclose(first.position(viewer.renderer) - before, (0, 0, 10))
    # サーフェスが作り直されたら、最後に分かっていた位置に残る
    viewer.remove_surface("moving")
    assert np.allclose(first.position(viewer.renderer) - before, (0, 0, 10))
    _close(window)


def test_named_views_fly_persist_and_session(qapp, scope):
    window = _window(qapp)
    m = window.measure
    viewer = window.viewer3d
    cam = viewer.renderer.GetActiveCamera()
    assert m.save_view("正面")
    front = np.asarray(cam.GetPosition())
    cam.Azimuth(60)
    cam.Dolly(1.5)
    viewer.render()
    assert m.save_view("斜め")
    assert [v["name"] for v in m.views] == ["正面", "斜め"]

    assert m.go("正面")
    assert m.tool3d._flight is not None and m.tool3d.timer.isActive()
    m.tool3d.stop_flight()
    assert np.allclose(cam.GetPosition(), front, atol=1e-6)
    assert not m.go("ない")

    # QSettings に残る
    stored = clean_views(QtCore.QSettings("head3Dv1", SCOPE).value(SETTINGS_KEY))
    assert [v["name"] for v in stored] == ["正面", "斜め"]

    # セッションに含まれ、復元で戻る (同じ名前は置き換え)
    settings = window._collect_settings()
    assert [v["name"] for v in settings["named_views"]] == ["正面", "斜め"]
    m.delete("斜め")
    m.delete("正面")
    assert m.views == []
    window._apply_settings(settings)                         # 起動時の設定の適用では戻さない
    assert m.views == []
    window._apply_settings(settings, include_transform=True)
    assert [v["name"] for v in m.views] == ["正面", "斜め"]

    # メニュー
    menu = QtWidgets.QMenu()
    m.populate(menu)
    texts = [a.text() for a in menu.actions()]
    assert texts[0] == "現在の視点を保存…" and "正面" in texts and "削除" in texts
    _close(window)

    # 次に開いたときも残っている
    window = _window(qapp)
    assert [v["name"] for v in window.measure.views] == ["正面", "斜め"]
    _close(window)


def test_press_during_flight_stops_it(qapp, scope):
    window = _window(qapp)
    m = window.measure
    m.save_view("正面")
    window.viewer3d.renderer.GetActiveCamera().Azimuth(90)
    m.go("正面")
    _send(window, "RightButtonPressEvent", 40, 40)
    _send(window, "RightButtonReleaseEvent", 40, 40)
    assert m.tool3d._flight is None and not m.tool3d.timer.isActive()
    _close(window)


def test_slice_measure_in_mm(qapp, scope):
    from app.core.volume import Volume
    window = _window(qapp)
    m = window.measure
    tool = m.tool2d
    n = 40
    arr = np.full((n, n, n), 1000, np.int16)
    vol = Volume(arr, (2.0, 2.0, 2.0), (0.0, 0.0, 0.0), np.eye(3))
    window.viewer2d.set_volumes(vol, None, 300)
    window.viewer2d.tabs.setCurrentIndex(0)                  # Axial (z 軸)
    qapp.processEvents()
    canvas = window.viewer2d._canvases[2]
    rect = tool.image_rect(canvas)
    assert rect is not None and rect.width() > 0

    m.action.setChecked(True)
    # 画像の幅は 78 mm (0..78 の画素の中心)。左端から右端まで測ると 78 mm
    w = canvas._pixmap.width()
    left = QtCore.QPointF(rect.x() + rect.width() * 0.5 / w, rect.center().y())
    right = QtCore.QPointF(rect.x() + rect.width() * (1 - 0.5 / w), rect.center().y())
    assert tool.click(2, left) and tool.pending is not None
    assert tool.click(2, right) and len(tool.measurements) == 1
    meas = tool.measurements[0]
    assert np.hypot(meas["b"][0] - meas["a"][0], meas["b"][1] - meas["a"][1]) \
        == pytest.approx(78.0, abs=1e-6)
    assert m.clear_action.isEnabled()
    # 画像の外のクリックは無視
    assert not tool.click(2, QtCore.QPointF(rect.x() - 5, rect.y() - 5))

    # 描ける (例外を出さない)
    tool.overlays[2].grab()

    # 別の断面に動かすと出さない (計測は残る)
    window.viewer2d._sliders[2].setValue(80)
    info = tool.slice_info(2)
    assert abs(info[0] - meas["position"]) > 1
    m.action.setChecked(False)
    assert tool.measurements == []
    _close(window)


def test_close_detaches(qapp, scope):
    window = _window(qapp)
    tool = window.measure.tool3d
    m = window.measure
    m.save_view("正面")
    window.viewer3d.renderer.GetActiveCamera().Azimuth(90)
    m.go("正面")
    window.close()
    assert not tool.timer.isActive()
    assert not tool.style.HasObserver("LeftButtonPressEvent")
    assert not tool.window.HasRenderer(tool.overlay)
    _close(window)


def test_install_without_viewer_returns_none(qapp):
    class Dummy:
        pass
    assert measure.install_measure(Dummy()) is None


# ---------------------------------------------------------------------------
# レビューで見つかった問題の確かめ
# ---------------------------------------------------------------------------
def test_clean_camera_rejects_bad_numbers():
    from measure import clean_camera
    good = _cam((0, -1, 0))
    assert clean_camera(good) is not None
    for key, bad in (("parallel_scale", float("nan")), ("parallel_scale", 0.0),
                     ("view_angle", float("inf")), ("view_angle", 180.0),
                     ("parallel_scale", 10 ** 400)):           # float にすると桁あふれ
        assert clean_camera({**good, key: bad}) is None, (key, bad)
    assert clean_camera({**good, "position": [10 ** 400, 0, 0]}) is None


def test_gap_between_buttons_is_not_a_button(qapp, scope):
    window = _window(qapp)
    tool = window.measure.tool3d
    tool._sync()
    x0, y0, x1, y1 = tool.buttons.GetViewport()
    w, h = tool.window.GetSize()
    y = int((y0 + y1) / 2 * h)
    assert tool.button_at(int((x0 + x1) / 2 * w), y) is None
    _close(window)


def test_first_point_enables_clear_and_removed_surface_drops_it(qapp, scope):
    window = _window(qapp)
    m = window.measure
    tool = m.tool3d
    m.action.setChecked(True)
    _click(window, _display(tool, (-30, -40, 0)))
    assert tool.pending is not None and m.clear_action.isEnabled()
    _click(window, _display(tool, (30, -40, 0)))
    _click(window, _display(tool, (0, -40, 20)))
    assert len(tool.measurements) == 1 and tool.pending is not None

    # サーフェスを消す (別のシリーズに替えるときと同じ) と、計測も消える
    window.viewer3d.clear()
    assert tool.measurements == [] and tool.pending is None
    assert not m.clear_action.isEnabled()
    assert tool._locators == {}
    assert not any(label.GetVisibility() for label in tool._labels)
    _close(window)


def test_drag_with_one_move_rotates_and_displaced_release_is_no_click(qapp, scope):
    window = _window(qapp)
    m = window.measure
    tool = m.tool3d
    m.action.setChecked(True)
    cam = window.viewer3d.renderer.GetActiveCamera()
    before = cam.GetPosition()
    x, y = _display(tool, (0, -40, 0))
    _send(window, "LeftButtonPressEvent", x, y)
    _send(window, "MouseMoveEvent", x + 70, y)               # 移動は 1 回だけ
    assert tool.style.GetState() != 0
    _send(window, "LeftButtonReleaseEvent", x + 70, y)
    assert not np.allclose(cam.GetPosition(), before)
    assert tool.pending is None

    # 移動イベントなしに離れた場所で離しても、点は置かない
    x, y = _display(tool, (0, -40, 0))
    _send(window, "LeftButtonPressEvent", x, y)
    _send(window, "LeftButtonReleaseEvent", x + 40, y)
    assert tool.pending is None and tool.measurements == []
    _close(window)


def test_queued_button_does_not_fire_after_close(qapp, scope):
    window = _window(qapp)
    tool = window.measure.tool3d
    tool._sync()
    x0, y0, x1, y1 = tool.buttons.GetViewport()
    w, h = tool.window.GetSize()
    _click(window, (int((x0 + (x1 - x0) * 0.2) * w), int((y0 + y1) / 2 * h)))
    assert tool._button_timer.isActive()
    _close(window)
    qapp.processEvents()                                    # 消えたアクションに触れない


def test_views_menu_refresh_does_not_pile_up_submenus(qapp, scope):
    window = _window(qapp)
    m = window.measure
    m.save_view("正面")
    menu = QtWidgets.QMenu()
    for _ in range(10):
        m.populate(menu)
    qapp.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
    subs = menu.findChildren(QtWidgets.QMenu, options=QtCore.Qt.FindDirectChildrenOnly)
    assert len(subs) == 1
    menu.deleteLater()
    _close(window)


def test_slice_geometry_follows_the_shown_image(qapp, scope):
    from app.core.volume import Volume
    window = _window(qapp)
    m = window.measure
    tool = m.tool2d
    viewer2d = window.viewer2d
    vol = Volume(np.full((40, 40, 40), 1000, np.int16), (2.0, 2.0, 2.0), (0.0, 0.0, 0.0),
                 np.eye(3))
    viewer2d.set_volumes(vol, None, 300)
    viewer2d.tabs.setCurrentIndex(0)
    qapp.processEvents()
    before = tool.slice_info(2)
    assert before is not None
    m.action.setChecked(True)
    rect = tool.image_rect(viewer2d._canvases[2])
    tool.click(2, rect.center())
    tool.click(2, QtCore.QPointF(rect.center().x() + 20, rect.center().y()))
    assert len(tool.measurements) == 1

    # 同じボリュームで描き直しても計測は残る
    viewer2d.set_volumes(vol, None, 400)
    assert len(tool.measurements) == 1

    # Moving だけにすると元コードは描き直さない (前の画像が残る)。
    # 計測は消え、残った古い画像では測らない (倍の大きさのボリュームの範囲で測らない)
    big = Volume(np.full((40, 40, 40), 1000, np.int16), (4.0, 4.0, 4.0), (0.0, 0.0, 0.0),
                 np.eye(3))
    viewer2d.set_volumes(None, big, 300)
    assert tool.measurements == [] and tool.pending is None
    assert tool.slice_info(2) is None
    assert not tool.click(2, rect.center())

    viewer2d.clear()
    assert tool.slice_info(2) is None
    _close(window)


def test_hidden_surface_keeps_measurement_but_does_not_draw_it(qapp, scope):
    window = _window(qapp)
    m = window.measure
    tool = m.tool3d
    m.action.setChecked(True)
    _click(window, _display(tool, (-30, -40, 0)))
    _click(window, _display(tool, (30, -40, 0)))
    assert len(tool.measurements) == 1
    window.viewer3d.set_visible("fixed", False)            # 別のシリーズのプレビュー中など
    tool._sync()
    assert len(tool.measurements) == 1
    assert not any(label.GetVisibility() for label in tool._labels)
    assert tool._lines.GetNumberOfCells() == 0
    window.viewer3d.set_visible("fixed", True)
    tool._sync()
    assert tool._labels[0].GetVisibility()
    _close(window)


def test_stale_slice_image_is_not_measured(qapp, scope, monkeypatch):
    from app.core import resample
    from app.core.volume import Volume
    window = _window(qapp)
    m = window.measure
    tool = m.tool2d
    viewer2d = window.viewer2d
    make = lambda s: Volume(np.full((40, 40, 40), 1000, np.int16), (s, s, s),  # noqa: E731
                            (0.0, 0.0, 0.0), np.eye(3))
    viewer2d.set_volumes(make(2.0), None, 300)
    viewer2d.tabs.setCurrentIndex(0)
    qapp.processEvents()
    m.action.setChecked(True)
    rect = tool.image_rect(viewer2d._canvases[2])
    assert tool.slice_info(2) is not None

    # 別のボリュームに替えたが描き直しに失敗した: 前の画像が残るが、測れない
    def broken(*_a, **_k):
        raise RuntimeError("sampling failed")
    monkeypatch.setattr(resample, "sample_plane", broken)
    viewer2d.set_volumes(make(4.0), None, 300)
    assert tool.slice_info(2) is None
    assert not tool.click(2, rect.center()) and tool.pending is None

    # 描き直せたら、また測れる
    monkeypatch.undo()
    monkeypatch.setenv("HEAD3DV1_SETTINGS_SCOPE", SCOPE)
    viewer2d.refresh()
    assert tool.slice_info(2) is not None
    assert tool.click(2, rect.center())
    _close(window)


def test_named_view_edits_mark_the_document_modified(qapp, scope):
    """名前付きビューはセッションに保存されるので、保存・削除は未保存の印を付ける。
    復元で取り込んだときと、保存のために集めたときは付けない。"""
    window = _window(qapp)
    m = window.measure
    window.setWindowModified(False)
    assert m.save_view("正面")
    assert window.isWindowModified()

    window.setWindowModified(False)
    assert m.save_view("正面")                      # 同じ視点で上書き: 変わらない
    assert not window.isWindowModified()

    settings = window._collect_settings()
    assert not window.isWindowModified()
    m.delete("正面")
    assert window.isWindowModified()

    window.setWindowModified(False)
    m.delete("ない")                                # 何も消えない
    assert not window.isWindowModified()
    window._apply_settings(settings, include_transform=True)   # セッションの復元
    assert [v["name"] for v in m.views] == ["正面"]
    assert not window.isWindowModified()

    # 履歴の帯を消すのも同じ (MacMainWindow では題名の後に付く)
    window.timeline.on_exported("STL", "C:/x/a.stl", "")
    window.setWindowModified(False)
    window.timeline.clear()
    assert window.isWindowModified()


def _quad_window(qapp, spacing=(1.0, 2.0, 3.0)):
    """4 分割にして、間隔が軸ごとに違うボリュームを出したウィンドウ。"""
    from app.core.volume import Volume
    # 4 分割のテストは断面を sip.delete で消すので、表示しないまま (表示中に消すと落ちる)
    window = _window(qapp, show=False)
    layouts = window.view_bar.layouts
    vol = Volume(np.full((40, 40, 40), 1000, np.int16), spacing, (0.0, 0.0, 0.0), np.eye(3))
    window.viewer2d.set_volumes(vol, None, 300)
    layouts.set_layout("quad")
    qapp.processEvents()
    return window, layouts


def _quad_canvas(layouts, axis):
    from app.ui.viewer2d import PLANES
    view = next(v for v in layouts.quad if PLANES[v.plane][1] == axis)
    return view._canvases[axis]


def test_quad_slices_measure_with_their_own_geometry(qapp, scope):
    """4 分割の 3 つの断面でも測れる。mm は、その断面の向きの間隔から求める。"""
    from PyQt5.QtTest import QTest
    window, layouts = _quad_window(qapp)
    m = window.measure
    tool = m.tool2d
    keys = {("quad", axis) for axis in range(3)}
    assert keys <= set(tool.canvases)
    for axis in range(3):
        assert tool.canvases[("quad", axis)] is _quad_canvas(layouts, axis)
        assert tool.slice_info(("quad", axis)) is not None

    m.action.setChecked(True)
    # 本物のマウスの経路 (キャンバスのイベントフィルタ) で 2 点を置く
    canvas = _quad_canvas(layouts, 0)                         # Sagittal: u = y, v = z
    key = ("quad", 0)
    rect = tool.image_rect(canvas)
    assert rect is not None and rect.width() > 4 and rect.height() > 4
    QTest.mouseClick(canvas, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                     rect.center().toPoint() - QtCore.QPoint(2, 0))
    assert tool.pending is not None and tool.pending["axis"] == 0
    QTest.mouseClick(canvas, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                     rect.center().toPoint() + QtCore.QPoint(2, 0))
    assert len(tool.measurements) == 1 and m.clear_action.isEnabled()

    # 上の端の画素の中心から下の端まで: z の範囲 (40 画素 x 3 mm の中心どうし) = 117 mm
    h = canvas._pixmap.height()
    top = QtCore.QPointF(rect.center().x(), rect.y() + rect.height() * 0.5 / h)
    bottom = QtCore.QPointF(rect.center().x(), rect.y() + rect.height() * (1 - 0.5 / h))
    assert tool.click(key, top) and tool.click(key, bottom)
    meas = tool.measurements[-1]
    assert np.hypot(meas["b"][0] - meas["a"][0], meas["b"][1] - meas["a"][1]) \
        == pytest.approx(117.0, abs=1e-6)
    # Axial では横 (x) が 39 mm
    canvas = _quad_canvas(layouts, 2)
    rect = tool.image_rect(canvas)
    w = canvas._pixmap.width()
    left = QtCore.QPointF(rect.x() + rect.width() * 0.5 / w, rect.center().y())
    right = QtCore.QPointF(rect.x() + rect.width() * (1 - 0.5 / w), rect.center().y())
    assert tool.click(("quad", 2), left) and tool.click(("quad", 2), right)
    meas = tool.measurements[-1]
    assert np.hypot(meas["b"][0] - meas["a"][0], meas["b"][1] - meas["a"][1]) \
        == pytest.approx(39.0, abs=1e-6)
    for axis in range(3):
        tool.overlays[("quad", axis)].grab()                  # 描ける (例外を出さない)

    # Esc で終えると 4 分割の計測も消える
    m.escape.activated.emit()
    assert tool.measurements == [] and tool.pending is None
    assert not m.clear_action.isEnabled()
    _close(window)


def test_quad_measurements_carry_across_layouts_and_clear(qapp, scope):
    """計測は断面の mm で持つので、レイアウトを替えても同じ断面のキャンバスに出る。"""
    window, layouts = _quad_window(qapp)
    m = window.measure
    tool = m.tool2d
    m.action.setChecked(True)
    key = ("quad", 2)
    rect = tool.image_rect(_quad_canvas(layouts, 2))
    tool.click(key, rect.center())
    tool.click(key, QtCore.QPointF(rect.center().x() + 10, rect.center().y()))
    assert len(tool.measurements) == 1
    meas = tool.measurements[0]

    # 3D + 断面に戻すと、元の viewer2d の Axial が同じ断面を出し、計測もそこに出る
    layouts.set_layout("split")
    window.viewer2d.tabs.setCurrentIndex(0)
    qapp.processEvents()
    assert len(tool.measurements) == 1
    info = tool.slice_info(2)
    assert info is not None and abs(info[0] - meas["position"]) <= measure.POSITION_TOL
    a = tool.to_canvas(2, meas["a"])
    b = tool.to_canvas(2, meas["b"])
    assert a is not None and b is not None and b.x() > a.x()

    # 4 分割で 1 点目だけ置き、「計測を消す」でどれも消える
    layouts.set_layout("quad")
    tool.click(("quad", 1), tool.image_rect(_quad_canvas(layouts, 1)).center())
    assert tool.pending is not None
    m.clear_action.trigger()
    assert tool.measurements == [] and tool.pending is None
    _close(window)


def test_quad_volume_change_clears_and_waits_for_new_image(qapp, scope):
    """別のボリュームに替えたら、4 分割の断面も新しい画像が来るまで測れない。"""
    from app.core.volume import Volume
    window, layouts = _quad_window(qapp)
    tool = window.measure.tool2d
    window.measure.action.setChecked(True)
    key = ("quad", 2)
    rect = tool.image_rect(_quad_canvas(layouts, 2))
    tool.click(key, rect.center())
    layouts.set_layout("split")                               # 4 分割は描かなくなる
    other = Volume(np.full((40, 40, 40), 1000, np.int16), (4.0, 4.0, 4.0), (0.0, 0.0, 0.0),
                   np.eye(3))
    window.viewer2d.set_volumes(other, None, 300)
    assert tool.pending is None
    assert tool.slice_info(key) is None                       # 前のボリュームの絵が残っている
    assert not tool.click(key, rect.center())
    layouts.set_layout("quad")                                # 出し直すと描き直して測れる
    assert tool.slice_info(key) is not None
    _close(window)


def test_close_detaches_from_quad_canvases(qapp, scope):
    window, layouts = _quad_window(qapp)
    m = window.measure
    tool = m.tool2d
    canvases = [tool.canvases[("quad", axis)] for axis in range(3)]
    m.action.setChecked(True)
    window.close()
    assert tool.canvases == {} and tool.overlays == {}
    # 閉じた後に届いたイベントや描き直しで、外した計測に触れない
    from PyQt5.QtTest import QTest
    for canvas in canvases:
        QTest.mouseClick(canvas, QtCore.Qt.LeftButton)
        canvas.resize(canvas.width() + 3, canvas.height())
        assert not canvas.hasMouseTracking()
    window.viewer2d.clear()
    assert tool.measurements == [] and tool.pending is None
    _close(window)


def test_destroyed_quad_slice_is_forgotten(qapp, scope):
    """4 分割の断面が先に消えても、ほかのキャンバスの操作や閉じるときに落ちない。"""
    from PyQt5 import sip
    from PyQt5.QtTest import QTest
    window, layouts = _quad_window(qapp)
    m = window.measure
    tool = m.tool2d
    m.action.setChecked(True)
    view = next(v for v in layouts.quad if ("quad", 2) in tool.canvases
                and v._canvases.get(2) is tool.canvases[("quad", 2)])
    sip.delete(view)
    assert ("quad", 2) not in tool.canvases and ("quad", 2) not in tool.overlays
    # 残った断面のクリックは、すべての重ねた部品を描き直す
    canvas = _quad_canvas(layouts, 1)
    QTest.mouseClick(canvas, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                     tool.image_rect(canvas).center().toPoint())
    assert tool.pending is not None
    window.close()
    assert tool.canvases == {}
    _close(window)
