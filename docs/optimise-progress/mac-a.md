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
| measure.click (no render) | 3,711 | 377 (now about 3,500, see follow-up) | 90% (now 0%) |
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
- `measure.click`: back to the original speed after the follow-up (the faster picking changed
  which point a click hits on small meshes).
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
  meshes over 5000 cells are picked through a `vtkStaticCellLocator` reused until the mesh
  changes (smaller meshes use the plain picker, as before); label font and size cached;
  duplicated helpers removed.
- tests: measure tests that each built a window merged into one scenario per feature (all
  assertions kept); pure History tests grouped by behaviour.

## Size (`wc -l`, code + tests in scope)
| file | before | after | before (non-blank) | after (non-blank) |
|---|---:|---:|---:|---:|
| macos/measure.py | 1527 | 1405 | 1353 | 1238 |
| macos/timeline.py | 1312 | 1181 | 1136 | 1015 |
| macos/view_bar.py | 1307 | 1218 | 1160 | 1076 |
| macos/move_gizmo.py | 1272 | 1134 | 1128 | 997 |
| tests/test_measure.py | 820 | 685 | 700 | 588 |
| tests/test_timeline.py | 739 | 721 | 612 | 610 |
| tests/test_view_bar.py | 490 | 490 | 407 | 407 |
| tests/test_move_gizmo.py | 758 | 758 | 642 | 642 |
| total | 8225 | 7592 (7.7% fewer) | 7138 | 6573 (7.9% fewer) |

The 30% target is NOT met. Comments and docstrings are only about 8% of these files; the code
is UI logic without dead branches I could find, and most tests are regression tests for bugs
found in review (lost releases, undo during drag, stale slice images, destroyed canvases).
Getting to 30% would mean deleting those tests or features. Not done; the parent should decide.

## Tests
- Full suite before: 260 passed, 2 failed. After the first pass: 239 passed, 2 failed (21 tests
  merged into others). After the follow-up: 240 passed, 3 failed (2 new regression tests; the
  third failure is the flaky `test_named_views_fly_persist_and_session` described below, and the
  four in-scope files pass together: 111 passed). The 2 failures are `tests/test_updater.py` (missing executable on Windows), outside
  scope, same as before any change.
- `test_measure.py::test_named_views_fly_persist_and_session` failed once when run alongside
  other workers: QSettings for the `test-measure` scope live in the shared Windows registry and
  another worktree's run cleared them. Passes when run alone.
- Not run here: anything that needs macOS (none of the four test files skip on Windows).

## Follow-up: fixes for the parent's Codex review
1. HIGH, measure.py `_locator`: the cell locator for every mesh changed picks on small meshes
   (240-cell sphere, radius 10, 600x600 parallel view, scale 15: (498,300) missed instead of
   hitting [9.9, 0, 1.417], (394,462) gave Z 3.2583 instead of 3.2212). The 5000-cell cutoff is
   restored. `test_small_mesh_picks_like_the_plain_picker` checks both points against a plain
   `vtkCellPicker`; it failed with exactly those numbers before the fix.
2. MEDIUM, timeline.py: a reused marker could turn a press on one event into a click on another
   (full history, press "CT 298", append, release: "CT 299" activated). Markers are now `_Marker`
   buttons that remember their history item and whether the left button is held (until release,
   even after the cursor leaves and `isDown()` turns false). When the item under a held marker
   changes, `set_events` disconnects it, drops it and puts a fresh marker in its place, so the
   press is cancelled like in the old rebuild-everything code.
   `test_press_on_a_marker_whose_event_changes_activates_nothing` sends the release both to the
   pressed button and to the marker now in its place; it emitted 298 before the fix.
3. LOW, test_measure.py slice test: turning measurement off right after moving to another slice
   is checked again (measurements and pending cleared), then measurement is turned back on and a
   new measurement made, so the following Moving-only check still clears something. The
   ineffective final check after `viewer2d.clear()` was removed.

Benchmarks for the touched paths (`mac-a-followup.json`, base and after in the same busy session,
about 2x slower than the quiet runs above):

| path | base (us) | after (us) | time saved |
|---|---:|---:|---:|
| measure.click (no render), 3 alternating runs, best | 3,453 | 3,478 | 0% |
| measure.sync (per frame) | 10,853 | 1,939 | 82% |
| timeline.add event (150) | 205,369 | 6,088 | 97% |
| timeline.refresh (150) | 183,651 | 3,088 | 98% |
| timeline.refresh (300) | 345,251 | 4,895 | 99% |
| timeline.select marker | 645 | 549 | 15% |

The benchmark meshes have 4416 cells, under the cutoff, so click now takes the original picking
path and the earlier 90% saving is gone; that path is unchanged from base. The timeline savings
hold.

## Review round 2
`TimelineBar._drop` now disconnects each removed marker and clears its held state before Qt
deletes it. Before the fix, releasing the old button selected index 0 after a clear or index 1
after a shrink. All four cases (visible and hidden bars) now pass, including a fresh click on
the new marker. The Windows suite had 244 passes, 1 skip and the 2 known updater failures.

`python bench/bench_mac_a.py --only timeline` (best per path across three runs) measured
4,039 µs for add (150), 2,911 µs for refresh (150) and 5,716 µs for refresh (300).
These calls still take 95% to 97% less time than the original baseline above.

## Open issues
- Line count target (30%) missed, see above.
