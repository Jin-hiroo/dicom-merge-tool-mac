# mac-a progress (measure / timeline / view_bar / move_gizmo)

Branch `perf/optimise-mac-a` (base 3146fe3 adds the benchmark; no change under `upstream/`).

## How to measure
`python bench/bench_mac_a.py [--only gizmo,view_bar,measure,timeline] [--json out.json]
[--macos <copy of macos/ at 3146fe3>]`: best of 5 runs, µs per call, Qt/VTK in a real window.
Run on Windows with the native Qt platform (`QT_QPA_PLATFORM` unset): VTK crashes under
`offscreen` on this machine. The machine is shared with other workers, so timings swing by up
to 2x between runs. "before" = the faster of `mac-a-before.json` (first run, quiet machine)
and `mac-a-before-rerun.json`; "after" = best of the runs in `mac-a-after.json`.

## Speed
| path | before (us) | after (us) | time saved |
|---|---:|---:|---:|
| gizmo.hit | 1,168 | 193 | 83% |
| gizmo.hover move (same handle) | 1,313 | 243 | 81% |
| gizmo.hover move (empty) | 1,609 | 279 | 83% |
| gizmo.sync (per frame) | 4,375 | 670 | 85% |
| gizmo.frame +render | 14,903 | 8,069 | 46% |
| gizmo.drag target_values | 196 | 75 | 62% |
| gizmo.drag move+apply +render | 8,708 | 7,620 | 12% |
| view_bar.sync (per frame) | 48 | 21 | 56% |
| view_bar.layout | 6 | 3 | 46% |
| view_bar.paint image (hover) | 3,347 | 1,751 | 48% |
| view_bar.popover open +render | 16,671 | 5,564 | 67% |
| view_bar.popover open (no render) | 5,317 | 5,009 | 6% |
| measure.click (no render) | 3,711 | 377 | 90% |
| measure.sync (per frame) | 6,243 | 957 | 85% |
| measure.frame +render | 16,785 | 9,801 | 42% |
| measure.mouse move (band) +render | 16,904 | 10,037 | 41% |
| measure2d.paint (20 lines) | 4,293 | 2,644 | 38% |
| timeline.add event (150) | 88,623 | 2,313 | 97% |
| timeline.refresh (150) | 91,810 | 1,384 | 98% |
| timeline.refresh (300) | 213,486 | 2,709 | 99% |
| timeline.select marker | 338 | 212 | 37% |

Paths under 50% and why:
- `+render` paths: the VTK render of the two meshes (about 7 to 9 ms) is the floor; the Python
  work around it (sync of measure / gizmo / bar) is 76 to 85% faster.
- `gizmo.drag move+apply`: dominated by upstream `metrics.evaluate` (thread pool) and the
  render; my part (`_place`) halved under the profiler.
- `view_bar.popover open (no render)`: native `QWidget.show()/hide()` of the popup window.
- `measure2d.paint`: Qt text and antialiased shape drawing; only caching pre-rendered label
  images would go further, which moves glyphs by up to a pixel, so not done.
- `view_bar.layout` (3 µs) and `timeline.select marker`: already tiny.

## What changed
- timeline.py: marker buttons are reused and only changed fields are written; icons cached per
  kind and state; row keys memoised while computing stale markers.
- move_gizmo.py: handle points written into persistent VTK arrays; ring orientation and anchor
  recomputed only when the transform values change; colours rewritten only when the look
  changes; hover hit test projects every handle segment in one batch; matrices via GetData.
- view_bar.py: static shadow/body/separators drawn once per size; placement cached for the same
  view size and obstacles; popover no longer renders twice; change check uses raw widget values
  and builds `states()` only to repaint. Shared helpers (texture image, textured quad, menu,
  pixel ratio, `vtk_matrix`, `project_points`) live here and are used by measure and gizmo.
- measure.py: per-frame overlay projects all points in one numpy batch, lines and dots are
  built from numpy arrays, label quads/textures replaced only when the text changes; all
  surfaces are picked through a cached `vtkStaticCellLocator` (only meshes over 5000 cells used
  one before); label font and size cached; duplicated helpers removed.
- tests: measure tests that each built a window merged into one scenario per feature (all
  assertions kept); pure History tests grouped by behaviour.

## Size (`wc -l`, code + tests in scope)
| file | before | after | before (non-blank) | after (non-blank) |
|---|---:|---:|---:|---:|
| macos/measure.py | 1527 | 1404 | 1353 | 1237 |
| macos/timeline.py | 1312 | 1156 | 1136 | 994 |
| macos/view_bar.py | 1307 | 1218 | 1160 | 1076 |
| macos/move_gizmo.py | 1272 | 1134 | 1128 | 997 |
| tests/test_measure.py | 820 | 654 | 700 | 559 |
| tests/test_timeline.py | 739 | 703 | 612 | 594 |
| tests/test_view_bar.py | 490 | 490 | 407 | 407 |
| tests/test_move_gizmo.py | 758 | 758 | 642 | 642 |
| total | 8225 | 7517 (8.6% fewer) | 7138 | 6506 (8.9% fewer) |

The 30% target is NOT met. Comments and docstrings are only about 8% of these files; the code
is UI logic without dead branches I could find, and most tests are regression tests for bugs
found in review (lost releases, undo during drag, stale slice images, destroyed canvases).
Getting to 30% would mean deleting those tests or features. Not done; the parent should decide.

## Tests
- Full suite before: 260 passed, 2 failed. After: 239 passed, 2 failed (21 tests merged into
  others). The 2 failures are `tests/test_updater.py` (missing executable on Windows), outside
  scope, same as before any change.
- `test_measure.py::test_named_views_fly_persist_and_session` failed once when run alongside
  other workers: QSettings for the `test-measure` scope live in the shared Windows registry and
  another worktree's run cleared them. Passes when run alone.
- Not run here: anything that needs macOS (none of the four test files skip on Windows).

## Open issues
- Codex review of this branch has not been run by the worker.
- Line count target (30%) missed, see above.
