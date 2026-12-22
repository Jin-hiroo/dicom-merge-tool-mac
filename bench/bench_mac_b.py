"""mac-b の範囲 (起動・シリーズ一覧・サムネイル・ビューキューブ・XYZ 軸・見た目) の速さを測る。

    python bench/bench_mac_b.py [--root CHECKOUT] [--repeat 5] [名前 ...]

どれも 5 回 (--repeat) 測って最も速い値 (ms) を出す。--root で別の checkout
(変更前のコミットなど) を測れる。名前を省くと全部を測る。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# MacMainWindow.__init__ から呼ぶ、この範囲 (mac-b) の取り付け
MINE = ("apply_app_theme", "mark_primary_buttons", "hide_collapsed_frame", "make_view_toolbar_wrap",
        "install_series_view", "clarify_series_buttons", "install_view_cube", "install_center_axes",
        "clarify_view_toolbar", "trim_labels", "clarify_nudge_buttons", "match_view_background",
        "install_workflow_steps", "install_document_title", "fit_to_screen",
        "install_update_action")


def time_installs(module, spent):
    """module の MINE を、かかった時間を spent に足す包みに替える。"""
    for name in MINE:
        fn = getattr(module, name, None)
        if fn is None:
            continue

        def timed(*a, _fn=fn, **k):
            t0 = time.perf_counter()
            try:
                return _fn(*a, **k)
            finally:
                spent[0] += time.perf_counter() - t0
        setattr(module, name, timed)


def best(fn, repeat, setup=None):
    times = []
    for _ in range(repeat):
        if setup is not None:
            setup()
        t0 = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t0) * 1000)
    return min(times)


# ---------------------------------------------------------------------------
# 起動 (まっさらなプロセスで、import から最初のウィンドウを出すまで)
# ---------------------------------------------------------------------------
STARTUP = r"""
import os, sys, tempfile, time
t0 = time.perf_counter()
sys.path.insert(0, {macos!r})
os.environ["HEAD3DV1_NO_RESTORE"] = "1"
os.environ["HEAD3DV1_SETTINGS_SCOPE"] = "bench-mac-b"
os.environ["HEAD3DV1_DATA_DIR"] = tempfile.mkdtemp()
import launcher
launcher.configure_paths(launcher.default_data_dir())
from PyQt5 import QtCore, QtWidgets
from app.ui.main_window import DARK_QSS
spent = [0.0]
if {mac}:
    sys.path.insert(0, {bench!r})
    import bench_mac_b, mac_window
    bench_mac_b.time_installs(mac_window, spent)
    from mac_window import MacMainWindow as Window
else:
    from app.ui.main_window import MainWindow as Window
t_import = time.perf_counter()
QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_ShareOpenGLContexts, True)
app = QtWidgets.QApplication(["bench"])
app.setStyleSheet(DARK_QSS)
w = Window()
t_init = time.perf_counter()
w.show()
w.viewer3d.initialize()
app.processEvents()
t_shown = time.perf_counter()
print("RESULT", (t_import - t0) * 1000, (t_init - t_import) * 1000, (t_shown - t0) * 1000,
      spent[0] * 1000, flush=True)
w.viewer3d.close_viewer()
os._exit(0)
"""


def startup(root: Path, repeat: int, mac: bool):
    code = STARTUP.format(macos=str(root / "macos"), mac=mac, bench=str(HERE))
    rows = []
    for _ in range(repeat):
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), timeout=300)
        line = next((ln for ln in out.stdout.splitlines() if ln.startswith("RESULT")), None)
        if line is None:
            raise RuntimeError(out.stderr[-2000:])
        rows.append([float(v) for v in line.split()[1:]])
    out = {"import": min(r[0] for r in rows), "window_init": min(r[1] for r in rows),
           "to_shown": min(r[2] for r in rows)}
    if mac:
        out["mac_b_installs"] = min(r[3] for r in rows)
    return out


# ---------------------------------------------------------------------------
# 同じプロセスで測るもの
# ---------------------------------------------------------------------------
def in_process(root: Path, repeat: int, names):
    sys.path.insert(0, str(root / "macos"))
    os.environ["HEAD3DV1_NO_RESTORE"] = "1"
    os.environ["HEAD3DV1_SETTINGS_SCOPE"] = "bench-mac-b"
    import launcher
    launcher.configure_paths(Path(tempfile.mkdtemp(prefix="bench-mac-b-")))
    import numpy as np
    from PyQt5 import QtCore, QtWidgets

    from app.core.volume import Volume
    from app.ui.main_window import DARK_QSS
    from app.ui.series_panel import SeriesEntry, SeriesPanel
    import mac_style
    import series_browser as sb
    import series_view

    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_ShareOpenGLContexts, True)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["bench"])
    app.setStyleSheet(DARK_QSS)
    results = {}

    def want(name):
        return not names or name in names

    # -- 見た目の仕上げ (Fusion・色・フォント・スタイルシート) ------------------
    if want("style_apply"):
        theme = Path(tempfile.mkdtemp(prefix="bench-theme-"))
        results["style_apply"] = best(
            lambda: mac_style.apply_app_theme(app, theme), repeat,
            setup=lambda: app.setStyleSheet(DARK_QSS))
    mac_style.apply_app_theme(app, Path(tempfile.mkdtemp(prefix="bench-theme-")))

    # -- サムネイル (512x512x600 int16 の memmap) ---------------------------------
    if want("thumbnail"):
        raw = Path(tempfile.mkdtemp(prefix="bench-vol-")) / "vol.raw"
        arr = np.memmap(raw, dtype=np.int16, mode="w+", shape=(600, 512, 512))
        z, y, x = np.ogrid[:600, :512, :512]
        for k0 in range(0, 600, 60):          # 60 スライスずつ (メモリを使い切らない)
            zz = z[k0:k0 + 60]
            r = ((x - 256) / 200.0) ** 2 + ((y - 256) / 170.0) ** 2 + ((zz - 300) / 280.0) ** 2
            arr[k0:k0 + 60] = np.where((r < 1.0) & (r > 0.8), 1200, -1000).astype(np.int16)
        arr.flush()
        vol = Volume(array=arr, spacing=(0.5, 0.5, 0.6), origin=(0, 0, 0), direction=np.eye(3),
                     path=raw)
        shade = {}

        def run_shade():
            shade["r"] = series_view.render_shade(vol.array, vol.spacing, vol.direction, 250)
        results["thumbnail_shade"] = best(run_shade, repeat)
        results["thumbnail_tint"] = best(lambda: series_view.tint(shade["r"], (0.9, 0.85, 0.7)),
                                         repeat)
        del arr, vol

    # -- シリーズ一覧 (木と、サムネイルのカード) ------------------------------------
    if want("browser") or want("thumbs"):
        def small():
            a = np.full((24, 24, 24), -1000, np.int16)
            a[4:20, 4:20, 4:20] = 1000
            return Volume(array=a, spacing=(1.0, 1.0, 1.0), origin=(0, 0, 0),
                          direction=np.eye(3))
        entries = [SeriesEntry(f"CT シリーズ {i} 頭部から頸部 {i * 7}", volume=small())
                   for i in range(30)]
        prev = entries[0]
        for i in range(1, 12):
            m = SeriesEntry(f"結合結果 #{i}", volume=small(), merged=True)
            sb.record_sources(m, [prev, entries[i]])
            entries.append(m)
            prev = m
        settings = QtCore.QSettings("head3Dv1", "bench-mac-b")
        settings.clear()
        panel = SeriesPanel()
        view = series_view.SeriesView(panel, settings=settings)
        panel.add_entries(entries)
        panel.resize(320, 900)
        panel.show()
        app.processEvents()

        def refresh():
            panel.refresh()
            app.processEvents()
            view.tree.viewport().repaint()
        if want("browser"):
            results["browser_refresh"] = best(refresh, repeat)
            results["browser_paint"] = best(lambda: view.tree.viewport().repaint(), repeat)
            results["browser_resize"] = best(
                lambda: (panel.resize(panel.width() + (1 if panel.width() % 2 else -1), 900),
                         app.processEvents(), view.tree.viewport().repaint()), repeat)
        if want("thumbs"):
            view.set_mode(series_view.MODE_THUMBS)
            app.processEvents()
            view.list.viewport().repaint()
            view.cache.wait()
            app.processEvents()
            view.list.viewport().repaint()
            results["thumbs_paint"] = best(lambda: view.list.viewport().repaint(), repeat)
            results["thumbs_resize"] = best(
                lambda: (panel.resize(panel.width() + (1 if panel.width() % 2 else -1), 900),
                         app.processEvents(), view.list.viewport().repaint()), repeat)
            view.set_mode(series_view.MODE_LIST)
        panel.close()
        settings.clear()

    # -- メインウィンドウ (作る時間、描画 1 回、ビューキューブの強調) ----------------
    if want("window") or want("render") or want("cube"):
        from app.ui.main_window import MainWindow
        import mac_window

        def make(cls):
            w = cls()
            w.show()
            w.viewer3d.initialize()
            app.processEvents()
            return w

        def dispose(w):
            w.viewer3d.close_viewer()
            w.hide()
            w.deleteLater()
            app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
            app.processEvents()

        if want("window"):
            spent = [0.0]
            time_installs(mac_window, spent)
            installs = []
            for cls, key in ((MainWindow, "window_upstream"), (mac_window.MacMainWindow,
                                                               "window_mac")):
                times = []
                for _ in range(repeat):
                    spent[0] = 0.0
                    t0 = time.perf_counter()
                    w = make(cls)
                    times.append((time.perf_counter() - t0) * 1000)
                    installs.append(spent[0] * 1000)
                    dispose(w)
                results[key] = min(times)
            results["window_mac_overhead"] = results["window_mac"] - results["window_upstream"]
            results["window_mac_b_installs"] = min(installs[repeat:])

        if want("render") or want("cube"):
            w = make(mac_window.MacMainWindow)
            viewer = w.viewer3d
            viewer.interactor.GetRenderWindow().SetSize(900, 700)
            cam = viewer.renderer.GetActiveCamera()
            if want("render"):
                def frames():
                    for _ in range(20):
                        cam.Azimuth(7)
                        cam.Elevation(3)
                        cam.OrthogonalizeViewUp()
                        viewer.render()
                results["render_20_frames"] = best(frames, repeat)
                axes = w.center_axes
                if axes is not None:
                    marker_cam = axes.renderer.GetActiveCamera()

                    def place():               # 軸の印のカメラを回して、字を置き直す
                        for _ in range(20):
                            marker_cam.Azimuth(7)
                            axes._place_labels()
                    results["axes_place_20"] = best(place, repeat)
            if want("cube") and w.view_cube is not None:
                cube = w.view_cube
                targets = [(a, b, c) for a in (-1, 0, 1) for b in (-1, 0, 1)
                           for c in (-1, 0, 1) if (a, b, c) != (0, 0, 0)]
                targets += ["home", None]

                def hover():
                    for t in targets:
                        cube.set_hover(t)
                results["cube_hover_28"] = best(hover, repeat)
                x0, y0, x1, y1 = cube.renderer.GetViewport()
                sw, sh = cube.window.GetSize()
                pts = [(int((x0 + (x1 - x0) * fx) * sw), int((y0 + (y1 - y0) * fy) * sh))
                       for fx in (0.1, 0.3, 0.5, 0.7, 0.9) for fy in (0.1, 0.3, 0.5, 0.7, 0.9)]
                results["cube_hit_25"] = best(lambda: [cube.hit(x, y) for x, y in pts], repeat)
            dispose(w)
    return results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=HERE.parent)
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("names", nargs="*")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    names = set(args.names)
    results = {}
    if not names or "startup" in names:
        results["startup_mac"] = startup(root, args.repeat, mac=True)
        results["startup_upstream"] = startup(root, args.repeat, mac=False)
    names.discard("startup")
    if not args.names or names:
        results.update(in_process(root, args.repeat, names))
    def rounded(v):
        return {k: rounded(x) for k, x in v.items()} if isinstance(v, dict) else round(v, 1)
    print(json.dumps(rounded(results), indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
