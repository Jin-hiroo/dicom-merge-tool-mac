"""measure / timeline / view_bar / move_gizmo の重い所の時間を測る (mac-a の最適化用)。

python bench/bench_mac_a.py [--json out.json] [--macos <別の macos フォルダ>]

各項目は 5 回測って最良の値 (1 回あたりの µs) を出す。VTK の描画を含む項目は
名前に "+render" を付ける。Windows ではネイティブの画面 (QT_QPA_PLATFORM なし) で動かす。
"""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
_MACOS = sys.argv[sys.argv.index("--macos") + 1] if "--macos" in sys.argv else ROOT / "macos"
sys.path.insert(0, str(_MACOS))         # 変える前の版と比べるときは --macos で差し替える
sys.path.insert(1, str(ROOT / "upstream"))
import launcher  # noqa: E402

launcher.configure_paths(Path(tempfile.mkdtemp(prefix="head3Dv1-bench-")))
os.environ["HEAD3DV1_NO_RESTORE"] = "1"
os.environ["HEAD3DV1_SETTINGS_SCOPE"] = "bench-mac-a"

from PyQt5 import QtCore, QtWidgets  # noqa: E402

RUNS = 5
RESULTS = {}


def bench(name, fn, n, setup=None):
    best = None
    for _ in range(RUNS):
        if setup is not None:
            setup()
        t0 = time.perf_counter()
        for i in range(n):
            fn(i)
        dt = (time.perf_counter() - t0) / n
        best = dt if best is None else min(best, dt)
    RESULTS[name] = best * 1e6
    print(f"{name:34s} {best * 1e6:10.1f} us")


def sphere(center, radius, res=48):
    import vtk
    s = vtk.vtkSphereSource()
    s.SetCenter(*center)
    s.SetRadius(radius)
    s.SetThetaResolution(res)
    s.SetPhiResolution(res)
    s.Update()
    return s.GetOutput()


def make_window():
    import mac_window
    from app import config
    from app.core.metrics import SurfaceMetric
    window = mac_window.MacMainWindow()
    window.show()
    QtWidgets.QApplication.processEvents()
    window.viewer3d.initialize()
    window.viewer3d.interactor.resize(800, 600)
    window.viewer3d.interactor.GetRenderWindow().SetSize(800, 600)
    fixed, moving = sphere((0, 0, 0), 50), sphere((0, 0, 30), 45)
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
        window.workflow_steps.select("align")
    window.on_transform_changed()
    window.viewer3d.render()
    return window


# -- 計測 ---------------------------------------------------------------------
def bench_measure(window):
    m = window.measure
    tool = m.tool3d
    m.action.setChecked(True)
    # 画面の真ん中あたりの、サーフェスに当たる点の組
    pairs = [(np.array([330.0, 210.0 + 18 * k]), np.array([470.0, 210.0 + 18 * k]))
             for k in range(10)]
    assert all(tool.pick(int(p[0]), int(p[1])) is not None for ab in pairs for p in ab)
    render = window.viewer3d.render

    def make_all():
        tool.measurements, tool.pending = [], None
        for a, b in pairs:
            tool.click(int(a[0]), int(a[1]))
            tool.click(int(b[0]), int(b[1]))

    window.viewer3d.render = lambda *a, **k: None
    try:
        bench("measure.click (no render)", lambda i: tool.click(
            *map(int, pairs[(i // 2) % len(pairs)][i % 2])), 40,
            setup=lambda: setattr(tool, "measurements", []))
    finally:
        window.viewer3d.render = render
    make_all()
    tool.click(int(pairs[0][0][0]), int(pairs[0][0][1]))     # 2 点目待ちの点もある
    assert len(tool.measurements) >= 9 and tool.pending is not None
    bench("measure.sync (per frame)", lambda i: tool._sync(), 300)
    bench("measure.frame +render", lambda i: render(), 60)
    x, y = (pairs[0][0] + pairs[0][1]) / 2
    iren = window.viewer3d.interactor.GetRenderWindow().GetInteractor()

    def move(i):
        iren.SetEventInformation(int(x) + i % 7, int(y), 0, 0, "\0", 0)
        iren.InvokeEvent("MouseMoveEvent")
    bench("measure.mouse move (band) +render", move, 60)
    m.action.setChecked(False)


def bench_measure_2d(window, qapp):
    from app.core.volume import Volume
    m = window.measure
    tool = m.tool2d
    vol = Volume(np.full((60, 60, 60), 1000, np.int16), (2.0, 2.0, 2.0), (0.0, 0.0, 0.0),
                 np.eye(3))
    window.viewer2d.set_volumes(vol, None, 300)
    window.viewer2d.tabs.setCurrentIndex(0)
    qapp.processEvents()
    m.action.setChecked(True)
    canvas = window.viewer2d._canvases[2]
    rect = tool.image_rect(canvas)
    for k in range(20):
        y = rect.y() + rect.height() * (0.1 + 0.04 * k)
        tool.click(2, QtCore.QPointF(rect.x() + rect.width() * 0.2, y))
        tool.click(2, QtCore.QPointF(rect.x() + rect.width() * 0.8, y))
    assert len(tool.measurements) == 20
    overlay = tool.overlays[2]
    bench("measure2d.paint (20 lines)", lambda i: overlay.grab(), 60)
    m.action.setChecked(False)


# -- 履歴の帯 -----------------------------------------------------------------
def bench_timeline(window):
    import timeline as tl
    t = window.timeline

    def fill(n=150):
        t.history = tl.History()
        for i in range(n):
            kind = i % 3
            if kind == 0:
                t.history.add_load(f"CT {i}", key=f"mac:x{i}")
            elif kind == 1:
                t.history.add_export("STL", f"C:/x/{i}.stl", "CT")
            else:
                t.history.add_merge(f"結合結果 #{i}", "a", "b", None, "", key=f"mac:m{i}")
        t.refresh()

    bench("timeline.add event (150)", lambda i: t.on_exported("STL", f"C:/y/{i}.stl", "T"),
          20, setup=fill)
    fill()
    bench("timeline.refresh (150)", lambda i: t.refresh(), 20)
    fill(300)
    bench("timeline.refresh (300)", lambda i: t.refresh(), 10)
    fill(150)
    bench("timeline.select marker", lambda i: t.bar.set_current(i % 150), 200)


# -- 表示バー -----------------------------------------------------------------
def bench_view_bar(window, qapp):
    import view_bar as vb
    bar = window.view_bar
    bar._sync()
    bench("view_bar.sync (per frame)", lambda i: bar._sync(), 1000)
    bench("view_bar.layout", lambda i: bar.layout_bar(), 1000)
    states = bar.states()
    bench("view_bar.paint image (hover)", lambda i: vb.image_to_vtk(
        vb.paint_bar(states, 2.0, ("fit", "fixed", None)[i % 3])), 60)

    def open_popover(i):
        bar.activate("opacity" if i % 2 else "section")
        bar.opacity_popover.hide()
        bar.clip_popover.hide()
    bench("view_bar.popover open +render", open_popover, 40)
    render = window.viewer3d.render
    window.viewer3d.render = lambda *a, **k: None
    try:
        bench("view_bar.popover open (no render)", open_popover, 40)
    finally:
        window.viewer3d.render = render
    qapp.processEvents()


# -- 移動ハンドル -------------------------------------------------------------
def bench_gizmo(window, qapp):
    g = window.move_gizmo
    window.viewer3d.render()
    assert g.shown
    iren = g.iren
    pts = g._projector()(g.handles["tx"].hit_world)
    mid = pts.mean(axis=0)
    away = np.array([30.0, 30.0])

    def move(x, y):
        iren.SetEventInformation(int(round(x)), int(round(y)), 0, 0, "\0", 0)
        iren.InvokeEvent("MouseMoveEvent")

    bench("gizmo.hit", lambda i: g.hit(*(mid + (i % 5, 0))), 500)
    move(*mid)
    bench("gizmo.hover move (same handle)", lambda i: move(*(mid + (i % 3, 0))), 300)
    bench("gizmo.hover move (empty)", lambda i: move(*(away + (i % 3, 0))), 300)
    bench("gizmo.sync (per frame)", lambda i: g._sync(), 300)
    bench("gizmo.frame +render", lambda i: window.viewer3d.render(), 60)

    tip = g._projector()(g.handles["tx"].hit_world)[1]
    direction = (tip - mid) / np.linalg.norm(tip - mid)
    iren.SetEventInformation(int(round(mid[0])), int(round(mid[1])), 0, 0, "\0", 0)
    iren.InvokeEvent("LeftButtonPressEvent")
    assert g.drag is not None
    bench("gizmo.drag target_values", lambda i: g.target_values(
        *(mid + direction * (5 + i % 40))), 500)
    bench("gizmo.drag move+apply +render", lambda i: (
        move(*(mid + direction * (5 + (i % 40)))), g._apply_pending()), 40)
    iren.InvokeEvent("LeftButtonReleaseEvent")
    window.align_panel.undo()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json")
    parser.add_argument("--macos")
    parser.add_argument("--only", default="", help="gizmo,view_bar,measure,timeline の一部")
    args = parser.parse_args()
    only = set(filter(None, args.only.split(",")))
    import move_gizmo
    move_gizmo.MoveGizmo._left_button_held = lambda self: True
    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = make_window()
    for name, fn in (("gizmo", lambda: bench_gizmo(window, qapp)),
                     ("view_bar", lambda: bench_view_bar(window, qapp)),
                     ("measure", lambda: (bench_measure(window), bench_measure_2d(window, qapp))),
                     ("timeline", lambda: bench_timeline(window))):
        if not only or name in only:
            fn()
    if args.json:
        Path(args.json).write_text(json.dumps(RESULTS, indent=1), encoding="utf-8")
    sys.stdout.flush()
    window.viewer3d.close_viewer()
    window.hide()
    window.deleteLater()
    QtWidgets.QApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
    os._exit(0)


if __name__ == "__main__":
    main()
