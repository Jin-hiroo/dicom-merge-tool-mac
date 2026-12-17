# measure: distance measuring and named views

Branch: `fusion/measure`

## Done

- `macos/measure.py` (new), installed from `MacMainWindow.__init__` with one line after the ViewCube.
  - 3D measuring: ruler button under the ViewCube, the `M` shortcut, or 表示 > 距離を測る.
    Two clicks on a visible surface draw a line with its distance in mm. Several measurements
    stay until cleared (表示 > 計測を消す, Esc, or turning the tool off). Dragging still rotates
    (a click and a drag are told apart by mouse travel). Points stick to the clicked actor,
    so moving the Moving series updates the distance.
  - Mouse handling composes with `view_cube.py`: press/release are observed on the interactor
    style with a higher priority and only consumed for the buttons or while measuring; everything
    else is passed on.
  - Drawing: a separate overlay renderer on layer 2 (above the center axes, below the cube)
    with 2D actors. Labels use the same dark rounded label style as the cube text.
  - 2D measuring on the slice tabs of `viewer2d`: a transparent overlay widget per canvas.
    mm come from the plane extent upstream uses for resampling (`resample.plane_extent`) and the
    image size. A measurement shows only on the slice (axis and position) where it was taken.
  - Named views: camera button under the ViewCube or 表示 > 名前付きビュー.
    現在の視点を保存…, a list of saved views, and 削除. Restoring flies the camera with the same
    duration and easing as the ViewCube. Stored in QSettings (`view/named_views`) and in the
    session settings (`named_views`, merged on restore).
- Tests: `tests/test_measure.py` (16 tests: pure functions plus event-level integration).
- `tests/conftest.py` (new): after each test, deletes closed top-level main windows through Qt.
  Without it, Python's cyclic GC destroys closed `MacMainWindow`s at an arbitrary moment and VTK
  crashes the process. This already happens on the baseline: `gc.collect()` after closing a
  window crashes even without measure. Measure only made it show up sooner in a long run.
- `tests/test_view_cube.py`: one added line. The rollback test counts renderers, so it turns
  measure off the same way it already turns off center axes.
- Screenshots: `docs/fusion-progress/measure/` (the window grab shows the 3D view black because
  Qt cannot grab the GL surface; `measure_3d.png` is the VTK capture of the same view).

## Test result

Full suite: 94 passed, 2 failed (the known Windows-only `test_updater` failures).

## Left / notes

- Measurements are not saved with the session (only named views are).
- Only straight distances; no angle or area tools.
