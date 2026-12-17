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
- Tests: `tests/test_measure.py` (25 tests: pure functions plus event-level integration).
- `tests/conftest.py` (new): after each test, deletes closed top-level main windows through Qt.
  Without it, Python's cyclic GC destroys closed `MacMainWindow`s at an arbitrary moment and VTK
  crashes the process. This already happens on the baseline: `gc.collect()` after closing a
  window crashes even without measure. Measure only made it show up sooner in a long run.
- `tests/test_view_cube.py`: one added line. The rollback test counts renderers, so it turns
  measure off the same way it already turns off center axes.
- Screenshots: `docs/fusion-progress/measure/` (the window grab shows the 3D view black because
  Qt cannot grab the GL surface; `measure_3d.png` is the VTK capture of the same view).

## Test result

Full suite: 103 passed, 2 failed (the known Windows-only `test_updater` failures).

## Codex review (round 1) and fixes

1. Measurements survived series replacement: 3D measurements whose surface actor left the
   renderer are dropped on the next render; 2D measurements are cleared when `set_volumes`
   gets other volumes or `clear()` runs.
2. 2D geometry was recomputed from the current volumes while upstream may keep an old image:
   geometry is now remembered per canvas when `set_image` installs an image.
3. A drag with a single move event did not rotate, and a displaced release placed a point:
   the threshold-crossing move is passed on after starting rotation; release checks distance.
4. Queued button callback could run after the window was deleted: it now uses a single-shot
   timer owned by the 3D view, stopped on detach.
5. Camera validation: parallel scale and view angle must be finite and in range; overflow caught.
6. Picker and locator cache kept removed meshes: released on clear, surface change and detach.
7. The 削除 submenu piled up on each menu refresh: old submenus are removed first.
8. The clear action stayed disabled after the first point: pending changes notify the controller.
9. The gap between the two buttons acted as a button: hit testing is limited to the icons.

## Codex review (round 2) and fixes

1. A stale 2D image (left after a failed redraw with new volumes) could still be measured and
   joined to the new series: geometry is forgotten whenever the volumes change.
2. Hidden surfaces (e.g. while previewing another series) kept their labels visible: those
   measurements are kept but not drawn; a hidden first point is replaced by the next click.
3. The picker kept references to removed meshes: a fresh picker is made for every pick.
4. Re-segmentation rebuilds the actors and so clears 3D measurements: kept on purpose (points
   were on the old mesh) and documented in the module docstring.

## Left / notes

- Measurements are not saved with the session (only named views are).
- Only straight distances; no angle or area tools.
