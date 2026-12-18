"""center_axes.py: 3D ビューの真ん中の XYZ 軸。"""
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
os.environ["HEAD3DV1_SETTINGS_SCOPE"] = "test-center-axes"

import vtk  # noqa: E402
from PyQt5 import QtCore, QtWidgets  # noqa: E402
from vtkmodules.util import numpy_support  # noqa: E402

import center_axes  # noqa: E402
from center_axes import (Obstacle, clear_distance, convex_hull, fits, place_label,  # noqa: E402
                         preferred_direction)
from view_cube import up_for  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    QtCore.QSettings("head3Dv1", "test-center-axes").clear()


def test_convex_hull():
    hull = convex_hull([(0, 0), (2, 0), (2, 2), (0, 2), (1, 1), (1, 0)])
    assert {tuple(p) for p in hull} == {(0, 0), (2, 0), (2, 2), (0, 2)}


def _box(x0, y0, x1, y1):
    return Obstacle([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])


def test_clear_distance_stops_just_past_the_line():
    line = _box(0, -4, 50, 4)                                       # 右へ伸びる軸
    t = clear_distance((0, 0), (1, 0), (10, 14), [line], 3)
    assert t == pytest.approx(50 + 3 + 5)                          # 枠の左端が先 + すき間
    # 横にある別の軸は、字が当たらなければ遠ざける理由にならない
    side = _box(0, 20, 5, 80)
    assert clear_distance((0, 0), (1, 0), (10, 14), [line, side], 3) == pytest.approx(t)
    # 字の通り道をふさぐ形があれば、その先まで出す
    block = _box(60, -30, 70, 30)
    t = clear_distance((0, 0), (1, 0), (10, 14), [line, block], 3)
    assert t == pytest.approx(70 + 3 + 5)


def test_clear_distance_accepts_exact_gap():
    # 2x2 の枠は原点のままで、x=2 から始まる形とちょうど gap=1 離れている
    assert clear_distance((0, 0), (1, 0), (2, 2), [_box(2, -5, 5, 5)], 1) == 0
    assert fits((0, 0), (2, 2), [_box(2, -5, 5, 5)], 1)
    assert not fits((0.5, 0), (2, 2), [_box(2, -5, 5, 5)], 1)


def test_preferred_direction():
    assert preferred_direction((40, 0), 50) == pytest.approx((1, 0))
    assert preferred_direction((2, 1), 50) is None                # ほぼ点: 向きは決めない


def test_place_label_finds_room_for_end_on_axis():
    others = [_box(0, -3, 60, 3), _box(-3, 0, 3, 60)]                # 右と上にほかの軸
    c = place_label((0, 0), None, (10, 14), others, 3, (-100, -100, 100, 100))
    assert c is not None and fits(c, (10, 14), others, 3)
    assert np.hypot(*c) < 20                                       # 原点のすぐそば


def test_place_label_rechecks_after_clamp():
    # 右へ伸びる軸の先は領域の外。収めると軸に重なるので、別の向きに置く
    line = _box(0, -2, 95, 2)
    area = (-100, -100, 100, 100)
    c = place_label((0, 0), (1, 0), (10, 14), [line], 3, area)
    assert c is not None and fits(c, (10, 14), [line], 3)
    assert area[0] + 5 <= c[0] <= area[2] - 5 and area[1] + 7 <= c[1] <= area[3] - 7
    # 置ける場所がどこにもなければ None (字を出さない)
    assert place_label((0, 0), (1, 0), (10, 14), [_box(-50, -50, 50, 50)], 3,
                       (-20, -20, 20, 20)) is None
    # 字が領域より大きければ、はみ出させずに置かない
    assert place_label((5, 5), (1, 0), (14, 8), [], 3, (0, 0, 10, 10)) is None


def test_place_label_keeps_snapped_label_inside():
    # 収めた後に丸めると領域の外に 0.5 ピクセル出る位置: 内側へ 1 ピクセル戻す
    area = (0, 0, 20, 20)
    c = place_label((15, 15), (1, 1), (10, 10), [], 3, area,
                    snap=lambda c: np.floor(c) + 0.5)
    assert c is not None
    assert np.all(c - 5 >= area[:2]) and np.all(c + 5 <= area[2:])


def test_fits_tolerates_rounding_error():
    # ちょうど gap の所から 1e-13 だけ形に近い: 誤差なので離れているとみなす
    assert fits((1e-13, 0), (2, 2), [_box(2, -5, 5, 5)], 1)
    assert clear_distance((1e-13, 0), (0, 1), (2, 2), [_box(2, -5, 5, 5)], 1) == 0
    # 誤差より大きく近ければ重なっている
    assert not fits((1e-3, 0), (2, 2), [_box(2, -5, 5, 5)], 1)


def _window(qapp):
    import mac_window
    window = mac_window.MacMainWindow()
    window.show()                                       # macOS では表示してから初期化する
    qapp.processEvents()
    window.viewer3d.initialize()
    window.viewer3d.interactor.GetRenderWindow().SetSize(640, 480)
    return window


def _marker_camera(marker):
    cam = marker.GetRenderer().GetActiveCamera()
    return np.array([*cam.GetPosition(), cam.GetViewAngle(), cam.GetParallelScale(),
                     *marker.GetRenderer().GetViewport()])


def test_axes_are_centered_at_fixed_size(qapp):
    window = _window(qapp)
    axes = window.center_axes
    assert axes is not None
    viewer = window.viewer3d
    marker = viewer._orientation
    assert marker.GetEnabled()
    assert not marker.GetOrientationMarker().GetAxisLabels()     # 字は自分で置く
    assert marker.GetZoom() == pytest.approx(center_axes.AXES_ZOOM)
    # Fusion の軸の印のような、矢じりのない平らな色の細い線
    axes_actor = marker.GetOrientationMarker()
    assert axes_actor.GetShaftType() == axes_actor.LINE_SHAFT
    assert axes_actor.GetNormalizedTipLength() == pytest.approx((0, 0, 0))
    for prop in axes._shaft_props():
        assert not prop.GetLighting()
        assert prop.GetLineWidth() == pytest.approx(center_axes.AXIS_LINE_WIDTH * axes._pixel_ratio())
    # ビューキューブは軸より手前に描く (狭い窓で重なっても押せる)
    assert window.view_cube.renderer.GetLayer() > axes.renderer.GetLayer()
    assert axes.window.GetNumberOfLayers() > window.view_cube.renderer.GetLayer()

    # 窓の大きさや縦横の比を変えても、真ん中に一定のピクセル数の正方形で置く。
    # 描き直し 1 回目から軸のカメラが新しい領域に合っている (2 回目と変わらない)
    ratio = axes._pixel_ratio()
    for size in ((640, 480), (320, 900), (1200, 900)):
        axes.window.SetSize(*size)
        viewer.render()
        first = _marker_camera(marker)
        viewer.render()
        assert _marker_camera(marker) == pytest.approx(first)
        w, h = axes.window.GetSize()
        x0, y0, x1, y1 = marker.GetViewport()
        side = min(center_axes.AXES_SIZE * ratio, w, h)       # 狭い窓では窓に収める
        assert (x1 - x0) * w == pytest.approx(side)
        assert (y1 - y0) * h == pytest.approx(side)
        assert (x0 + x1) / 2 == pytest.approx(0.5) and (y0 + y1) / 2 == pytest.approx(0.5)
    window.close()


def test_projector_matches_vtk(qapp):
    """まとめて写す計算が、VTK の WorldToDisplay と同じ点になる。"""
    window = _window(qapp)
    axes = window.center_axes
    viewer = window.viewer3d
    _look(viewer, (1, -1, 0.7))
    viewer.render()
    project = axes._projector()
    ren = axes.renderer
    for point in ((0, 0, 0), (1, 0, 0), (0.2, 0.9, -0.4)):
        ren.SetWorldPoint(*point, 1.0)
        ren.WorldToDisplay()
        assert project(point)[0] == pytest.approx(ren.GetDisplayPoint()[:2], abs=1e-6)
    window.close()


def _grab(window) -> np.ndarray:
    grab = vtk.vtkWindowToImageFilter()
    grab.SetInput(window)
    grab.ReadFrontBufferOff()
    grab.Update()
    image = grab.GetOutput()
    w, h, _ = image.GetDimensions()
    data = numpy_support.vtk_to_numpy(image.GetPointData().GetScalars())
    return data.reshape(h, w, -1)[:, :, :3].astype(int)


def _look(viewer, direction, roll: float = 0.0):
    cam = viewer.renderer.GetActiveCamera()
    focal = np.asarray(cam.GetFocalPoint())
    d = np.asarray(direction, float)
    d /= np.linalg.norm(d)
    cam.SetPosition(*(focal + d * cam.GetDistance()))
    cam.SetViewUp(*up_for(d))
    if roll:
        cam.Roll(roll)


def _views():
    """斜め、ほぼ真っすぐ手前、真っすぐ手前を含む視点。"""
    views = []
    for axis in range(3):
        for sign in (1, -1):
            for tilt in (0, 8, 15, 30):            # 軸からの傾き (度)
                for turn in (0, 120, 240):
                    e = np.zeros(3)
                    e[axis] = sign
                    a, b = np.eye(3)[(axis + 1) % 3], np.eye(3)[(axis + 2) % 3]
                    t, r = np.radians(tilt), np.radians(turn)
                    views.append(np.cos(t) * e + np.sin(t) * (np.cos(r) * a + np.sin(r) * b))
    views += [np.array(v, float) for v in ((1, -1, 1), (-1, -1, 1), (1, 1, -1), (-1, 1, 1))]
    return views


def test_labels_never_touch_arrows(qapp):
    """描いた絵で、字と矢印が重ならないことを確かめる (どの向きから見ても)。"""
    window = _window(qapp)
    axes = window.center_axes
    viewer = window.viewer3d
    parts = axes._shaft_props()                     # 線 (矢じりは長さ 0 で描かない)

    def shot(arrows: bool, labels: bool):
        for prop in parts:
            prop.SetOpacity(1.0 if arrows else 0.0)
        for label in axes.labels:                  # 見せる・隠すは置き場所の計算が決める
            label.GetTextProperty().SetOpacity(1.0 if labels else 0.0)
        viewer.render()
        return _grab(axes.window)

    def grow(mask):
        out = mask.copy()
        out[1:] |= mask[:-1]
        out[:-1] |= mask[1:]
        out[:, 1:] |= mask[:, :-1]
        out[:, :-1] |= mask[:, 1:]
        return out

    worst = []
    cases = [((640, 480), d, 0.0) for d in _views()]
    # 横長でとても低い窓: 領域に収めると線に重なりやすい
    cases += [((640, 80), d, 0.0) for d in ((0, 0, 1), (0, -1, 0), (1, -1, 1), (1, -1, 0))]
    # 奇数の大きさ、少し回したカメラ (丸めと線の太さで重なったことがある)
    cases += [((641, 481), (2, -1, 2), 0.0), ((639, 479), (0, 0, 1), 5.0),
              ((639, 479), (1, -1, 0.3), -7.0), ((641, 481), (-1, 2, -1), 12.0),
              ((639, 551), (47, -10, 3), -4.0)]       # 線の太さを考えないと重なる
    # 細い窓: 領域に収めて丸めると、字の端が領域の外で切れたことがある
    cases += [((119, 640), (0, 0, 1), 0.0)]
    for size, direction, roll in cases:
        axes.window.SetSize(*size)
        _look(viewer, direction, roll)
        blank = shot(False, False)
        arrow = np.abs(shot(True, False) - blank).max(axis=2) > 24
        label = np.abs(shot(False, True) - blank).max(axis=2) > 24
        shown = [a for a in axes.labels if a.GetVisibility()]
        if size == (640, 480):
            assert len(shown) == 3 and label.any()          # 字がちゃんと出ている
        # 線を 1 ピクセル太らせても重ならない
        overlap = int((grow(arrow) & label).sum())
        # 字どうしも重ならない (置いた枠で確かめる。枠の真ん中は置く点からずれる)
        boxes = [(np.asarray(a.GetPosition()) + axes._offsets[i],
                  np.asarray(axes._sizes[i]) / 2)
                 for i, a in enumerate(axes.labels) if a.GetVisibility()]
        # 字は軸の印の領域の中に収まっている (端で切れない)
        vx0, vy0, vx1, vy1 = axes.renderer.GetViewport()
        w, h = axes.window.GetSize()
        for c, half in boxes:
            if not (np.all(c - half >= (np.floor(vx0 * w), np.floor(vy0 * h)))
                    and np.all(c + half <= (np.ceil(vx1 * w), np.ceil(vy1 * h)))):
                overlap += 100
        for j in range(len(boxes)):
            for k in range(j + 1, len(boxes)):
                (cj, hj), (ck, hk) = boxes[j], boxes[k]
                if np.all(np.abs(cj - ck) < hj + hk):
                    overlap += 1000
        worst.append((overlap, size, tuple(np.round(direction, 2)), roll))
    shot(True, True)
    window.close()
    assert max(worst)[0] == 0, sorted(worst, reverse=True)[:5]


def test_label_stays_at_its_own_line(qapp):
    """計算の誤差で、置けるはずの字が別の向きへ飛ばない (641x481、(2,-1,2) から)。"""
    window = _window(qapp)
    axes = window.center_axes
    viewer = window.viewer3d
    axes.window.SetSize(641, 481)
    _look(viewer, (2, -1, 2))
    viewer.render()
    project = axes._projector()
    origin = project((0, 0, 0))[0]
    tips = project(np.eye(3))
    for i, actor in enumerate(axes.labels):
        center = np.asarray(actor.GetPosition()) + axes._offsets[i]
        along = tips[i] - origin
        if np.linalg.norm(along) < 40:                  # ほぼ点に見える軸は向きが自由
            continue
        out = center - origin
        cos = out @ along / (np.linalg.norm(out) * np.linalg.norm(along))
        assert cos > 0.95, (i, cos)                     # 自分の線の延長上にある
        assert np.linalg.norm(center - tips[i]) < 30    # 線の先のすぐそば
    window.close()


def test_install_failure_restores_marker(qapp, monkeypatch):
    """作る途中で失敗したら、元の左下の軸の印 (字も見た目も) に戻す。"""
    import mac_window
    calls = []
    original = center_axes.CenterAxes._add_label

    def flaky(self, *args):
        calls.append(args)
        if len(calls) == 2:                          # X を足した後、Y で失敗
            raise RuntimeError("late failure")
        return original(self, *args)
    monkeypatch.setattr(center_axes.CenterAxes, "_add_label", flaky)
    window = mac_window.MacMainWindow()
    assert window.center_axes is None
    marker = window.viewer3d._orientation
    axes = marker.GetOrientationMarker()
    assert axes.GetAxisLabels()
    props = marker.GetRenderer().GetViewProps()
    assert not any(isinstance(props.GetItemAsObject(i), vtk.vtkTextActor)   # 字は残さない
                   for i in range(props.GetNumberOfItems()))
    window.close()


def test_style_failure_restores_look(qapp, monkeypatch):
    import mac_window

    def broken(self, ratio):
        raise RuntimeError("no wide lines")
    registered = []
    observe = center_axes.CenterAxes._observe

    def record(self, obj, *args, **kwargs):
        observe(self, obj, *args, **kwargs)
        registered.append(self._observers[-1])
    monkeypatch.setattr(center_axes.CenterAxes, "_set_line_width", broken)
    monkeypatch.setattr(center_axes.CenterAxes, "_observe", record)
    window = mac_window.MacMainWindow()
    assert window.center_axes is None
    marker = window.viewer3d._orientation
    axes = marker.GetOrientationMarker()
    plain = vtk.vtkAxesActor()                         # 元コードと同じ、手を入れていない軸
    assert axes.GetAxisLabels()
    assert axes.GetShaftType() == plain.GetShaftType()
    assert axes.GetNormalizedTipLength() == pytest.approx(plain.GetNormalizedTipLength())
    assert axes.GetNormalizedShaftLength() == pytest.approx(plain.GetNormalizedShaftLength())
    for got, want in ((axes.GetXAxisShaftProperty(), plain.GetXAxisShaftProperty()),
                      (axes.GetZAxisTipProperty(), plain.GetZAxisTipProperty())):
        assert got.GetColor() == pytest.approx(want.GetColor())
        assert got.GetLighting() == want.GetLighting()
        assert got.GetOpacity() == want.GetOpacity()
    assert marker.GetZoom() == pytest.approx(1.0)
    # 付けた監視はすべて外れている (キューブの監視は残っていてよい)
    for obj, tag in registered:
        assert obj.GetCommand(tag) is None
    assert registered                                     # 確かめる監視が実際にあった
    window.close()
