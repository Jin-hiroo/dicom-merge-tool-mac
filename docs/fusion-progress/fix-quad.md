# fix-quad: 2D slice measurement in every layout

Branch `fix/quad` (from `feat/fusion-workbench` at 7ed4605). Fixes review finding 4 (P2): slice
measurement did nothing in the Quad layout.

## Cause

`Measure2D` (macos/measure.py) put its event filters, overlays and `set_image` wrappers only on the
original `viewer2d` canvases. Quad (macos/view_bar.py) shows three separate `QuadSlice` viewers
(subclasses of upstream `Viewer2D`), so clicks there never reached the tool.

## What changed

- `Measure2D` keeps every slice canvas under a key: the original viewer2d canvases by axis
  (0, 1, 2, unchanged), extra ones as `(name, axis)`. `add_viewer(viewer, name, axes)` adds the
  event filter, overlay and `set_image` wrapper for each canvas, and wraps that viewer's
  `set_volumes` / `clear` (clear measurements and drop that viewer's geometry when the volumes
  change).
- mm geometry is per canvas: when a canvas gets an image, the tool records (slice position, plane
  extent, image size) from the bounds and slider of the viewer that drew it. A Quad canvas
  therefore measures with the spacing of the plane it shows.
- `ViewLayouts._attach_measure` (view_bar.py, Quad part) hands each `QuadSlice`'s one plane canvas
  to `window.measure.tool2d` as `("quad", axis)`. Measure is installed before the view bar, so
  the hook lives on the view bar side.
- `MeasureController.close()` now also calls `Measure2D.detach()`: removes the event filters from
  all canvases (main and Quad), hides overlays, empties the dicts and sets a `_detached` flag so
  wrappers and late events do nothing after the window closes.

## Decision: measurements across layout switches

2D measurements are stored in slice-plane mm (axis, slice position, two in-plane points), not per
canvas. They are drawn on every canvas that currently shows the same slice (same axis and
position), so they carry across layout switches: a measurement made in Quad's Axial shows up in
the 3D + 断面 Axial tab at the same slice position, and the other way round. This matches the
existing rule for slice changes (hidden on another slice, shown again when you come back). Esc,
turning measuring off and 計測を消す clear them on all canvases. A volume change clears them, as
before.

Codex review: one P3, fixed. If one Quad slice is destroyed before the window closes, a repaint
or the close sequence touched its deleted overlay (a `RuntimeError` in a Qt callback aborts the
app). Now each canvas and overlay's `destroyed` signal unregisters that key (`_forget`), and
`MeasureController.close()` detaches the 2D tool before unchecking the action.

## Tests

tests/test_measure.py (all fail without the fix):
- `test_quad_slices_measure_with_their_own_geometry`: real mouse clicks on a Quad canvas place
  points; anisotropic spacing (1, 2, 3) gives 117 mm vertically on Sagittal and 39 mm across on
  Axial; Esc clears.
- `test_quad_measurements_carry_across_layouts_and_clear`: a Quad measurement shows on the
  viewer2d Axial tab after switching to 3D + 断面; 計測を消す clears a Quad pending point.
- `test_quad_volume_change_clears_and_waits_for_new_image`: a volume change while Quad is hidden
  makes the stale Quad image unmeasurable until Quad redraws it.
- `test_destroyed_quad_slice_is_forgotten`: deleting one Quad slice, then clicking another and
  closing, does not touch the deleted widgets.
- `test_close_detaches_from_quad_canvases`: after closing, clicks, resizes and `clear()` on the
  Quad canvases no longer touch the tool.

Full suite: all pass except the 2 known Windows failures in tests/test_updater.py. `launcher.py
--self-test` passes.

## Open items

- `test_named_views_fly_persist_and_session` failed once in a combined run and passed on reruns.
  The likely cause is parallel workers on this machine sharing the QSettings scope
  `test-measure`. It is not related to this change.
