"""move_gizmo.py: 3D ビューで Moving を動かすハンドルと、左下の重なり誤差。"""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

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
SCOPE = "test-move-gizmo" + os.environ.get("HEAD3DV1_TEST_PART", "")
os.environ["HEAD3DV1_SETTINGS_SCOPE"] = SCOPE

from PyQt5 import QtCore, QtWidgets  # noqa: E402

import move_gizmo  # noqa: E402
from move_gizmo import (anchor_point, closest_param, parse_metric, perpendicular_frame,  # noqa: E402
                        ray_plane, ring_axes, rotate_about, segment_distances,
                        signed_angle, snap, world_per_pixel, wrap_degrees)


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    QtCore.QSettings("head3Dv1", SCOPE).clear()


# -- 計算 ---------------------------------------------------------------------
def test_snap_and_wrap():
    assert snap(2.4, 1.0) == 2.0
    assert snap(-2.6, 1.0) == -3.0
    assert snap(0.26, 0.1) == pytest.approx(0.3)
    assert snap(0.37, 0.0) == 0.37
    assert wrap_degrees(190.0) == -170.0
    assert wrap_degrees(-180.0) == -180.0
    assert wrap_degrees(180.0) == -180.0


def test_closest_param_on_axis():
    # X 軸に沿った直線と、(5, 0, 10) から真下を見る視線: いちばん近いのは x = 5
    s = closest_param((0, 0, 0), (1, 0, 0), (5, 0, 10), (0, 0, -1))
    assert s == pytest.approx(5.0)
    # 視線と平行なら決まらない
    assert closest_param((0, 0, 0), (0, 0, 1), (0, 0, 10), (0, 0, -1)) is None


def test_ray_plane_and_signed_angle():
    hit = ray_plane((0, 0, 2), (0, 0, 1), (1, 1, 10), (0, 0, -1))
    assert np.allclose(hit, (1, 1, 2))
    assert ray_plane((0, 0, 0), (0, 0, 1), (0, 0, 1), (1, 0, 0)) is None
    assert signed_angle((1, 0, 0), (0, 1, 0), (0, 0, 1)) == pytest.approx(90.0)
    assert signed_angle((1, 0, 0), (0, 1, 0), (0, 0, -1)) == pytest.approx(-90.0)


def test_perpendicular_frame_is_orthonormal():
    for axis in ((1, 0, 0), (0, 0, 1), (0.3, -0.5, 0.8)):
        f = perpendicular_frame(axis)
        assert np.allclose(f.T @ f, np.eye(3))
        assert np.allclose(f[:, 0], np.asarray(axis) / np.linalg.norm(axis))


def _matrix(values, center=(0, 0, 0), base=None):
    from app.core.transform import RigidTransform
    t = RigidTransform(center=tuple(center))
    if base is not None:
        t.base = np.asarray(base, float)
    t.set_values(**values)
    return t.matrix()


VALUES = {"tx": 3.0, "ty": -2.0, "tz": 5.0, "rx": 12.0, "ry": -25.0, "rz": 40.0}


@pytest.mark.parametrize("key", ["rx", "ry", "rz"])
def test_ring_axis_is_the_axis_the_value_turns(key):
    """輪の軸 = その数値だけを変えたときに実際に回る軸 (元コードの Rz Ry Rx)。"""
    before = _matrix(VALUES)[:3, :3]
    after = _matrix({**VALUES, key: VALUES[key] + 7.0})[:3, :3]
    delta = after @ before.T
    axis = ring_axes(VALUES)[key]
    assert np.allclose(delta @ axis, axis)                      # 軸は動かない
    # 回る向きと角度も合う (右ねじに +7 度)
    v = perpendicular_frame(axis)[:, 1]
    assert signed_angle(v, delta @ v, axis) == pytest.approx(7.0)


def test_rotate_about_keeps_anchor_still():
    center = (10.0, 20.0, -5.0)
    base = np.eye(4)
    base[:3, 3] = (40.0, -30.0, 15.0)                            # 「重心を一致させる」のような初期配置
    anchor = anchor_point(VALUES, center, base)
    body = np.linalg.inv(_matrix(VALUES, center, base)) @ np.append(anchor, 1.0)
    new = rotate_about(VALUES, center, base, "ry", 33.0, anchor)
    assert new["ry"] == pytest.approx(33.0)
    assert all(new[k] == VALUES[k] for k in ("rx", "rz"))
    moved = _matrix(new, center, base) @ body
    assert np.allclose(moved[:3], anchor)


def test_rotate_about_center_keeps_translation_with_identity_base():
    """初期配置が恒等なら、ハンドルの点は元コードの回転の中心そのもの (移動量は変わらない)。"""
    center = (10.0, 20.0, -5.0)
    anchor = anchor_point(VALUES, center, np.eye(4))
    assert np.allclose(anchor, np.asarray(center) + (3.0, -2.0, 5.0))
    new = rotate_about(VALUES, center, np.eye(4), "rx", -170.0, anchor)
    assert (new["tx"], new["ty"], new["tz"]) == pytest.approx((3.0, -2.0, 5.0))
    assert new["rx"] == -170.0


def test_parse_metric():
    text = "重なり誤差 平均 0.42 mm / RMS 1.25 mm (重複点 3,060 / 被覆 58%)"
    assert parse_metric(text) == (0.42, 1.25)
    assert parse_metric(text + "   Dice 0.912") == (0.42, 1.25)
    assert parse_metric("重なりなし ー まだ 2 つが離れています") == "none"
    assert parse_metric("") is None
    assert parse_metric(None) is None


def test_world_per_pixel():
    cam = {"position": np.zeros(3), "direction": np.array([0.0, 0.0, -1.0]),
           "view_angle": 90.0, "parallel": False, "parallel_scale": 1.0}
    # 距離 50 で縦の視野は 100、高さ 200 ピクセルなら 1 ピクセル 0.5
    assert world_per_pixel(cam, (0, 0, -50), 200) == pytest.approx(0.5)
    assert world_per_pixel(cam, (0, 0, 10), 200) == 0.0         # カメラの後ろ
    cam["parallel"], cam["parallel_scale"] = True, 30.0
    assert world_per_pixel(cam, (0, 0, 10), 200) == pytest.approx(0.3)


def test_segment_distances():
    d = segment_distances((0, 1), [(-1, 0), (2, 0)], [(1, 0), (3, 0)])
    assert d[0] == pytest.approx(1.0)
    assert d[1] == pytest.approx(np.hypot(2, 1))


# -- 3D ビュー ------------------------------------------------------------------
def _sphere(center, radius):
    import vtk
    s = vtk.vtkSphereSource()
    s.SetCenter(*center)
    s.SetRadius(radius)
    s.SetThetaResolution(24)
    s.SetPhiResolution(24)
    s.Update()
    return s.GetOutput()


def _window(qapp):
    """Fixed と Moving が読み込まれた状態を、元コードと同じ呼び出しで作る。"""
    import mac_window
    from app import config
    from app.core.metrics import SurfaceMetric
    window = mac_window.MacMainWindow()
    # macOS では表示してから初期化する (表示しないと描画先が 100x30 のままで、点を拾えない)
    window.show()
    QtWidgets.QApplication.processEvents()
    window.viewer3d.initialize()
    window.viewer3d.interactor.resize(640, 480)
    window.viewer3d.interactor.GetRenderWindow().SetSize(640, 480)
    fixed, moving = _sphere((0, 0, 0), 50), _sphere((0, 0, 30), 45)
    # 本物の一覧の行と同じく名前を持たせる (手順タブや履歴の帯が表示名を読む)
    window.series_panel.by_role = lambda role: SimpleNamespace(loaded=False, role=role,
                                                               title=f"{role} series")
    window._meshes = {"fixed": {"poly": fixed}, "moving": {"poly": moving}}
    window.viewer3d.set_surface("fixed", fixed, config.COLOR_FIXED)
    window.viewer3d.set_surface("moving", moving, config.COLOR_MOVING, 0.8)
    window._set_rotation_center(moving)
    window.metric = SurfaceMetric(fixed, moving)
    window.align_panel.set_enabled_controls(True)
    window.viewer3d.set_view("前 (A)")
    cam = window.viewer3d.renderer.GetActiveCamera()
    cam.Azimuth(30)
    cam.Elevation(20)
    window.viewer3d.reset_camera()
    if getattr(window, "workflow_steps", None) is not None:
        window.workflow_steps.select("align")     # 移動ハンドルは「位置合わせ」の手順でだけ出る
    window.on_transform_changed()
    return window


@pytest.fixture(autouse=True)
def _button_held(monkeypatch):
    """テストの合成イベントには Qt のボタン状態がないので、押している扱いにする。"""
    import move_gizmo
    monkeypatch.setattr(move_gizmo.MoveGizmo, "_left_button_held", lambda self: True)


def _send(window, event, x, y, shift=0):
    iren = window.viewer3d.interactor.GetRenderWindow().GetInteractor()
    iren.SetEventInformation(int(round(x)), int(round(y)), 0, shift, "\0", 0)
    iren.InvokeEvent(event)


def _arrow_mid(gizmo, key):
    pts = gizmo._projector()(gizmo.handles[key].hit_world)
    return pts.mean(axis=0)


def test_gizmo_shows_in_align_mode_and_hides_center_axes(qapp):
    window = _window(qapp)
    gizmo = window.move_gizmo
    assert gizmo is not None and gizmo.shown
    assert all(h.actor.GetVisibility() for k, h in gizmo.handles.items() if h.shown)
    marker = window.viewer3d._orientation.GetRenderer()
    if marker is not None:
        assert not marker.GetDraw()
    # G (表示の切り替え) で隠すと、真ん中の軸が戻る
    gizmo.action.trigger()
    assert not gizmo.enabled and not gizmo.shown
    if marker is not None:
        assert marker.GetDraw()
    gizmo.action.trigger()
    assert gizmo.shown
    # Moving を隠すとハンドルも消える
    window.show_moving.setChecked(False)
    assert not gizmo.shown
    window.close()


def test_hover_and_drag_translation_is_one_undo_step(qapp):
    window = _window(qapp)
    gizmo = window.move_gizmo
    panel = window.align_panel
    style = gizmo.iren.GetInteractorStyle()
    x, y = _arrow_mid(gizmo, "tx")
    _send(window, "MouseMoveEvent", x, y)
    assert gizmo.hover == "tx"

    undo_before = len(panel.undo_stack._undo)
    _send(window, "LeftButtonPressEvent", x, y)
    assert gizmo.drag is not None and style.GetState() == 0    # 元の回転は始まらない
    tip = gizmo._projector()(gizmo.handles["tx"].hit_world)[1]
    direction = (tip - (x, y)) / np.linalg.norm(tip - (x, y))
    for k in range(1, 6):
        _send(window, "MouseMoveEvent", *((x, y) + direction * 12 * k))
        qapp.processEvents()
    _send(window, "LeftButtonReleaseEvent", *((x, y) + direction * 60))
    values = panel.transform.values()
    assert values["tx"] > 0 and values["tx"] == round(values["tx"])   # 1 mm の刻み
    assert values["ty"] == 0 and values["tz"] == 0
    assert len(panel.undo_stack._undo) == undo_before + 1
    assert panel.rows["tx"].value.value() == pytest.approx(values["tx"])
    assert "重なり誤差" in window.progress.metric.text()
    panel.undo()
    assert panel.transform.values()["tx"] == 0.0
    window.close()


def test_shift_drag_uses_fine_step(qapp):
    window = _window(qapp)
    gizmo = window.move_gizmo
    x, y = _arrow_mid(gizmo, "tz")
    _send(window, "LeftButtonPressEvent", x, y)
    assert gizmo.drag["key"] == "tz"
    values = gizmo.target_values(x, y + 13, fine=True)
    assert values["tz"] != 0 and abs(values["tz"] * 10 - round(values["tz"] * 10)) < 1e-6
    _send(window, "LeftButtonReleaseEvent", x, y)
    window.close()


def test_rotation_drag_changes_only_its_angle(qapp):
    window = _window(qapp)
    gizmo = window.move_gizmo
    panel = window.align_panel
    pts = gizmo._projector()(gizmo.handles["rz"].world)
    i = int(np.argmin(pts[:, 1]))                    # 輪のいちばん下 (手前)
    x, y = pts[i]
    assert gizmo.hit(x, y) == "rz"
    _send(window, "LeftButtonPressEvent", x, y)
    for k in range(1, 6):
        _send(window, "MouseMoveEvent", x + 10 * k, y)
        qapp.processEvents()
    _send(window, "LeftButtonReleaseEvent", x + 50, y)
    values = panel.transform.values()
    assert values["rz"] != 0 and values["rz"] == round(values["rz"])
    assert values["rx"] == 0 and values["ry"] == 0
    # 初期配置が恒等なので、回転の中心は元コードと同じ (移動量は 0 のまま)
    assert (values["tx"], values["ty"], values["tz"]) == pytest.approx((0, 0, 0))
    window.close()


def test_press_outside_handles_reaches_trackball(qapp):
    window = _window(qapp)
    gizmo = window.move_gizmo
    style = gizmo.iren.GetInteractorStyle()
    _send(window, "LeftButtonPressEvent", 8, 8)
    assert gizmo.drag is None and style.GetState() != 0
    _send(window, "LeftButtonReleaseEvent", 8, 8)
    assert style.GetState() == 0
    window.close()


def test_preview_mode_hides_gizmo_and_hud(qapp):
    window = _window(qapp)
    gizmo = window.move_gizmo
    assert gizmo.hud.metric is not None
    window.viewer3d.render()
    assert gizmo.hud.actor.GetVisibility()
    window.mode_tabs.setCurrentIndex(1)                # プレビュー
    window.viewer3d.render()
    assert not gizmo.shown and not gizmo.hud.actor.GetVisibility()
    window.close()


def _start_tx_drag(window):
    gizmo = window.move_gizmo
    x, y = _arrow_mid(gizmo, "tx")
    _send(window, "LeftButtonPressEvent", x, y)
    assert gizmo.drag is not None
    tip = gizmo._projector()(gizmo.handles["tx"].hit_world)[1]
    direction = (tip - (x, y)) / np.linalg.norm(tip - (x, y))
    return gizmo, np.array([x, y]), direction


def test_lost_release_ends_drag_with_one_undo_step(qapp, monkeypatch):
    import move_gizmo
    window = _window(qapp)
    panel = window.align_panel
    gizmo, start, direction = _start_tx_drag(window)
    _send(window, "MouseMoveEvent", *(start + direction * 40))
    gizmo._apply_pending()
    moved = panel.transform.values()["tx"]
    assert moved > 0
    # 離したことが届かず、ボタンを押していないのにマウスが動いた
    monkeypatch.setattr(move_gizmo.MoveGizmo, "_left_button_held", lambda self: False)
    _send(window, "MouseMoveEvent", *(start + direction * 80))
    assert gizmo.drag is None
    assert panel.transform.values()["tx"] == moved
    assert len(panel.undo_stack._undo) == 1
    window.close()


def test_toggle_mid_drag_ends_drag(qapp):
    window = _window(qapp)
    gizmo, start, direction = _start_tx_drag(window)
    gizmo.action.trigger()
    assert gizmo.drag is None
    _send(window, "MouseMoveEvent", *(start + direction * 60))
    assert window.align_panel.transform.values()["tx"] == 0.0
    window.close()


def test_undo_mid_drag_wins_over_the_drag(qapp):
    window = _window(qapp)
    panel = window.align_panel
    gizmo, start, direction = _start_tx_drag(window)
    _send(window, "MouseMoveEvent", *(start + direction * 40))
    gizmo._apply_pending()
    assert panel.transform.values()["tx"] > 0
    panel.undo()                                   # ドラッグ中に Cmd+Z
    _send(window, "MouseMoveEvent", *(start + direction * 60))
    _send(window, "LeftButtonReleaseEvent", *(start + direction * 60))
    assert gizmo.drag is None
    assert panel.transform.values()["tx"] == 0.0
    assert not panel.undo_stack._undo and panel.undo_stack._redo
    window.close()


def test_drag_back_to_start_keeps_history(qapp):
    window = _window(qapp)
    panel = window.align_panel
    panel.undo_stack._redo.append(dict(panel.transform.values(), tx=5.0))
    gizmo, start, direction = _start_tx_drag(window)
    _send(window, "MouseMoveEvent", *(start + direction * 40))
    gizmo._apply_pending()
    _send(window, "LeftButtonReleaseEvent", *start)
    assert panel.transform.values()["tx"] == 0.0
    assert not panel.undo_stack._undo and len(panel.undo_stack._redo) == 1
    window.close()


def test_stationary_click_keeps_exact_values(qapp):
    window = _window(qapp)
    panel = window.align_panel
    panel.transform.set_values(tx=0.1234567891, rz=180.0)
    window.on_transform_changed()
    window.viewer3d.render()
    before = panel.transform.values()
    for key in ("tx", "rz"):
        gizmo = window.move_gizmo
        if key == "tx":
            x, y = _arrow_mid(gizmo, key)
        else:
            pts = gizmo._projector()(gizmo.handles[key].world)
            x, y = pts[int(np.argmin(pts[:, 1]))]
        assert gizmo.hit(x, y) == key
        _send(window, "LeftButtonPressEvent", x, y)
        _send(window, "LeftButtonReleaseEvent", x, y)
        assert panel.transform.values() == before
    assert not panel.undo_stack._undo
    window.close()


def test_camera_change_mid_drag_does_not_move(qapp):
    window = _window(qapp)
    panel = window.align_panel
    gizmo, start, _direction = _start_tx_drag(window)
    window.viewer3d.renderer.GetActiveCamera().Azimuth(45)
    _send(window, "MouseMoveEvent", *start)
    _send(window, "LeftButtonReleaseEvent", *start)
    assert panel.transform.values()["tx"] == 0.0
    assert not panel.undo_stack._undo
    window.close()


def test_edge_on_ring_turns_the_same_way_along_its_line(qapp):
    window = _window(qapp)
    window.viewer3d.set_view("前 (A)")
    window.viewer3d.reset_camera()
    window.viewer3d.render()
    gizmo = window.move_gizmo
    checked = 0
    for key in ("rx", "ry", "rz"):
        pts = gizmo._projector()(gizmo.handles[key].world)
        center = pts.mean(axis=0)
        _, sv, vt = np.linalg.svd(pts - center)
        if sv[1] > 1e-3 * sv[0] * len(pts):
            continue                               # 線に見える (真横から見た) 輪だけを見る
        along = vt[0]
        signs = set()
        for t in np.linspace(-25, 25, 11):
            x, y = center + along * t
            if gizmo.hit(x, y) != key:
                continue
            _send(window, "LeftButtonPressEvent", x, y)
            assert gizmo.drag is not None
            if gizmo.drag["plane"]:
                gizmo._end(apply_last=False)
                continue
            values = gizmo.target_values(*(np.array([x, y]) + along * 10))
            signs.add(np.sign(values[key] - gizmo.drag["start"][key]))
            gizmo._end(apply_last=False)
        assert len(signs) == 1, (key, signs)
        checked += 1
    assert checked
    window.close()


def test_fresh_press_ends_stale_drag(qapp):
    window = _window(qapp)
    panel = window.align_panel
    gizmo, start, direction = _start_tx_drag(window)
    style = gizmo.iren.GetInteractorStyle()
    _send(window, "LeftButtonPressEvent", 8, 8)        # 離したことが届かないまま、外を押した
    assert gizmo.drag is None and style.GetState() != 0
    _send(window, "MouseMoveEvent", 40, 40)
    _send(window, "LeftButtonReleaseEvent", 40, 40)
    assert panel.transform.values()["tx"] == 0.0
    window.close()


def test_undo_after_returning_to_start_stops_drag(qapp):
    window = _window(qapp)
    panel = window.align_panel
    gizmo, start, direction = _start_tx_drag(window)
    _send(window, "MouseMoveEvent", *(start + direction * 40))
    gizmo._apply_pending()
    _send(window, "MouseMoveEvent", *start)
    gizmo._apply_pending()
    panel.undo()                                       # 値は変わらないが、ドラッグの 1 回が消える
    _send(window, "MouseMoveEvent", *(start + direction * 60))
    _send(window, "LeftButtonReleaseEvent", *(start + direction * 60))
    assert gizmo.drag is None
    assert panel.transform.values()["tx"] == 0.0
    window.close()


def test_return_to_start_at_history_limit_keeps_all_entries(qapp):
    window = _window(qapp)
    panel = window.align_panel
    stack = panel.undo_stack
    limit = getattr(stack, "_limit", 200)
    for i in range(limit):
        stack.push(dict(panel.transform.values(), ty=float(i + 1)))
    before = [dict(e) for e in stack._undo]
    gizmo, start, direction = _start_tx_drag(window)
    _send(window, "MouseMoveEvent", *(start + direction * 40))
    gizmo._apply_pending()
    _send(window, "LeftButtonReleaseEvent", *start)
    assert stack._undo == before
    window.close()


def test_release_after_controls_disabled_applies_nothing(qapp):
    window = _window(qapp)
    panel = window.align_panel
    gizmo, start, direction = _start_tx_drag(window)
    panel.set_enabled_controls(False)
    _send(window, "LeftButtonReleaseEvent", *(start + direction * 60))
    assert gizmo.drag is None
    assert panel.transform.values()["tx"] == 0.0
    assert not panel.undo_btn.isEnabled()
    window.close()


def test_toggle_is_in_the_single_view_menu(qapp):
    """G の切り替えが「表示」メニューに入る (後から入る機能も同じ「表示」を使う)。"""
    window = _window(qapp)
    views = [a.menu() for a in window.menuBar().actions()
             if a.menu() is not None and a.text().replace("&", "") == "表示"]
    assert len(views) == 1
    assert window.move_gizmo.action in views[0].actions()
    window.close()


def test_close_detaches(qapp):
    window = _window(qapp)
    gizmo = window.move_gizmo
    window.close()
    assert not gizmo._observers
    assert "set_metric" not in vars(window.progress)


def test_install_skips_unexpected_panel(qapp):
    window = SimpleNamespace(align_panel=SimpleNamespace(), progress=None)
    assert move_gizmo.install_move_gizmo(window) is None


def test_hud_moves_above_the_view_bar(qapp):
    """左下の重なり誤差が、下の真ん中の表示バーに隠れない (結合後に見つかった重なり)。"""
    import vtk
    hud = move_gizmo.MetricHud(vtk.vtkRenderer())
    hud.set_metric(parse_metric("重なり誤差 平均 15.78 mm / RMS 19.08 mm"))
    hud.place(True, 1.0)
    assert hud.points.GetPoint(0)[1] == move_gizmo.HUD_MARGIN      # バーが無ければ左下の角
    width = hud.size[0]
    # バーが横に重なる (バーの左端が誤差表示の右端より左): バーの上へ
    hud.place(True, 1.0, avoid=(width - 20, 400, 300, 34), view_h=446)
    assert hud.points.GetPoint(0)[1] >= 446 - 400
    # 重ならない (バーが右にある): 角のまま
    hud.place(True, 1.0, avoid=(width + 100, 400, 300, 34), view_h=446)
    assert hud.points.GetPoint(0)[1] == move_gizmo.HUD_MARGIN


def test_gizmo_only_on_the_align_step(qapp):
    """手順タブがあるときは、移動ハンドルを「位置合わせ」の手順でだけ出す。"""
    window = _window(qapp)
    steps = window.workflow_steps
    gizmo = window.move_gizmo
    if steps is None:
        pytest.skip("手順タブなし")
    steps.select("align")
    qapp.processEvents()
    assert gizmo.should_show()
    steps.select("load")
    qapp.processEvents()
    assert not gizmo.should_show() and not gizmo.shown
    assert gizmo.hit(*_arrow_mid(gizmo, "tx")) is None              # 見えないハンドルはつかめない
    steps.select("align")
    qapp.processEvents()
    assert gizmo.shown
    window.close()


def test_measuring_hides_gizmo_and_clicks_place_points(qapp):
    """計測中にハンドルの上をクリックすると、ドラッグではなく計測の点になる。"""
    window = _window(qapp)
    gizmo = window.move_gizmo
    measure = window.measure
    if measure is None:
        pytest.skip("計測なし")
    panel = window.align_panel
    x, y = _arrow_mid(gizmo, "tx")
    assert gizmo.hit(x, y) == "tx"
    assert measure.tool3d.pick(int(x), int(y)) is not None      # ハンドルの下に Moving の面
    before = panel.transform.values()

    measure.action.setChecked(True)
    assert gizmo.measuring() and not gizmo.shown              # 計測中はハンドルを隠す
    assert all(not h.actor.GetVisibility() for h in gizmo.handles.values())
    _send(window, "LeftButtonPressEvent", x, y)
    assert gizmo.drag is None
    _send(window, "MouseMoveEvent", x + 2, y)                  # クリックの揺れ (ドラッグ未満)
    _send(window, "LeftButtonReleaseEvent", x + 2, y)
    qapp.processEvents()
    assert measure.tool3d.pending is not None                 # 1 点目が置けた
    assert panel.transform.values() == before                 # Moving は動いていない
    assert len(panel.undo_stack._undo) == 0

    measure.action.setChecked(False)                          # 計測を終えると戻る
    assert gizmo.shown and gizmo.hit(x, y) == "tx"
    window.close()


def test_entering_measure_cancels_drag_without_applying(qapp):
    """ドラッグの途中で計測を始めたら、そのドラッグは取り消す (Moving も履歴も元のまま)。"""
    window = _window(qapp)
    measure = window.measure
    if measure is None:
        pytest.skip("計測なし")
    panel = window.align_panel
    panel.undo_stack.push(panel.transform.values())           # 前からある履歴
    panel.transform.set_values(tx=3.0)
    panel._refresh_values()
    panel._emit()
    redo = [dict(panel.transform.values(), tx=7.0)]
    panel.undo_stack._redo[:] = redo                          # やり直しの履歴も残っている
    undo = list(panel.undo_stack._undo)
    before = panel.transform.values()

    gizmo, start, direction = _start_tx_drag(window)
    _send(window, "MouseMoveEvent", *(start + direction * 40))
    gizmo._apply_pending()
    assert panel.transform.values()["tx"] > before["tx"]      # 動いている途中
    _send(window, "MouseMoveEvent", *(start + direction * 60))   # まだ入れていない動き

    measure.action.setChecked(True)                           # M キー
    qapp.processEvents()
    assert gizmo.drag is None
    assert panel.transform.values() == before                 # 動かし始めの位置に戻る
    assert panel.rows["tx"].value.value() == pytest.approx(before["tx"])
    assert panel.undo_stack._undo == undo and panel.undo_stack._redo == redo
    # 離しても何も起きない
    _send(window, "LeftButtonReleaseEvent", *(start + direction * 80))
    qapp.processEvents()
    assert panel.transform.values() == before
    window.close()


def test_measure_cancels_drag_even_after_controls_were_disabled(qapp):
    """ドラッグ中に操作できなくなってから計測を始めても、動きは残さず、ボタンも押せないまま。"""
    window = _window(qapp)
    measure = window.measure
    if measure is None:
        pytest.skip("計測なし")
    panel = window.align_panel
    before = panel.transform.values()
    gizmo, start, direction = _start_tx_drag(window)
    _send(window, "MouseMoveEvent", *(start + direction * 40))
    gizmo._apply_pending()
    assert panel.transform.values()["tx"] > before["tx"]
    panel.set_enabled_controls(False)                         # 処理が始まった等
    measure.action.setChecked(True)
    qapp.processEvents()
    assert gizmo.drag is None
    assert panel.transform.values() == before
    assert len(panel.undo_stack._undo) == 0
    assert not panel.undo_btn.isEnabled() and not panel.redo_btn.isEnabled()
    window.close()


def test_only_a_committed_drag_is_recorded(qapp):
    """ドラッグ途中の値は履歴の帯と題名の印に記録しない。離して決まったら 1 回だけ記録し、
    取り消したドラッグ (計測を始めたとき) は何も残さない。"""
    window = _window(qapp)
    panel = window.align_panel
    timeline = getattr(window, "timeline", None)
    if timeline is None:
        pytest.skip("履歴の帯なし")
    timeline.clear()
    count = len(timeline.history.events)
    window.setWindowModified(False)

    # 取り消し: 動かしてから計測を始める
    gizmo, start, direction = _start_tx_drag(window)
    _send(window, "MouseMoveEvent", *(start + direction * 40))
    gizmo._apply_pending()
    assert panel.transform.values()["tx"] != 0.0
    gizmo.cancel_drag()
    assert panel.transform.values()["tx"] == 0.0
    assert len(timeline.history.events) == count
    assert not window.isWindowModified()

    # 離して決まった: 1 回だけ
    gizmo, start, direction = _start_tx_drag(window)
    for k in range(1, 4):
        _send(window, "MouseMoveEvent", *(start + direction * 15 * k))
        gizmo._apply_pending()
    assert len(timeline.history.events) == count      # 途中は記録しない
    _send(window, "LeftButtonReleaseEvent", *(start + direction * 45))
    assert panel.transform.values()["tx"] != 0.0
    assert len(timeline.history.events) == count + 1
    assert timeline.history.events[-1]["kind"] == "align"
    assert window.isWindowModified()

    # 元に戻すは今までどおり記録される
    before = len(timeline.history.events)
    panel.undo()
    assert len(timeline.history.events) >= before
    window.close()


def _drag_tx_partway(window):
    gizmo, start, direction = _start_tx_drag(window)
    _send(window, "MouseMoveEvent", *(start + direction * 40))
    gizmo._apply_pending()
    assert window.align_panel.transform.values()["tx"] != 0.0
    return gizmo


def test_save_mid_drag_commits_before_collecting(qapp):
    """ドラッグ中に保存したら、中身を集める前にドラッグを決める (履歴に入り、
    題名の印は保存の開始より前に付く)。"""
    window = _window(qapp)
    timeline = getattr(window, "timeline", None)
    title = getattr(window, "document_title", None)
    if timeline is None or title is None:
        pytest.skip("履歴の帯・題名なし")
    timeline.clear()
    count = len(timeline.history.events)
    gizmo = _drag_tx_partway(window)
    revision = title.revision

    data = window._collect_settings()
    assert gizmo.drag is None
    assert len(timeline.history.events) == count + 1
    assert timeline.history.events[-1]["kind"] == "align"
    assert len(data["mac_timeline"]["events"]) == count + 1   # 決めた値が保存に入る
    assert title.revision != revision                          # _start より前に印が付く
    window.close()


def test_close_mid_drag_commits_then_drops_listeners(qapp):
    window = _window(qapp)
    timeline = getattr(window, "timeline", None)
    if timeline is None:
        pytest.skip("履歴の帯なし")
    timeline.clear()
    count = len(timeline.history.events)
    gizmo = _drag_tx_partway(window)
    window.close()
    assert gizmo.drag is None
    assert len(timeline.history.events) == count + 1          # 自動保存の前に記録した
    assert gizmo.commit_listeners == []


def test_restore_mid_drag_cancels_the_drag(qapp):
    """前のセッションのドラッグを、復元した新しいセッションに記録しない。"""
    window = _window(qapp)
    timeline = getattr(window, "timeline", None)
    if timeline is None:
        pytest.skip("履歴の帯なし")
    timeline.clear()
    gizmo = _drag_tx_partway(window)
    moved = window.align_panel.transform.values()["tx"]

    # 復元に失敗・取り消し (結果が空): 今のセッションのままなので、ドラッグも続ける
    window._on_session_loaded(None)
    assert gizmo.drag is not None
    assert window.align_panel.transform.values()["tx"] == moved

    # 復元できた: 前のセッションのドラッグを取り消してから、元コードが入れ替える
    window._on_session_loaded({"settings": {}, "entries": []})
    assert gizmo.drag is None
    assert window.align_panel.transform.values()["tx"] == 0.0
    assert all(e["kind"] != "align" for e in timeline.history.events)
    window.close()
