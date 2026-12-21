# optimise / mac-b: progress

Branch `perf/optimise-mac-b` (base 83226b0). Scope: macos/ series_browser, series_view,
workflow_steps, center_axes, view_cube, mac_style, mac_window, mac_controls, window_title,
launcher, updater, updater_ui, appinfo, check_bundle, make_icon, head3Dv1.spec, build.sh and
their tests. Status: finished (see "Open" for what is left).

## How to run here (Windows, no display)

- `QT_QPA_PLATFORM=offscreen` crashes in VTK OpenGL init; use `QT_QPA_PLATFORM=windows`
  (the native plugin works on this box without a monitor).
- Tests: `QT_QPA_PLATFORM=windows python -m pytest tests -q -p no:cacheprovider -o faulthandler_timeout=60`
- Benchmark: `python bench/bench_mac_b.py [--root CHECKOUT] [--repeat N] [names]`.
  A copy of the base checkout (macos + upstream at 83226b0) was used as `--root` for "before".
- The machine is shared with other workers, so single runs swing by 2x. Numbers below are
  best of N with base and new runs interleaved.

## Tests

- Before any change: 259 passed, 3 failed (Windows-only, outside this scope's code).
- Now (full suite, 64ac6c8): 260 passed, 2 failed. The 2 failures are the same Windows-only
  ones in test_updater (a POSIX path in test_install_problem, `/bin/sh` in
  test_schedule_swap_waits_for_exit_then_replaces); base fails them the same way.
- The 8 GUI test files of this scope pass 3 of 3 runs in a row (106 passed).

## What changed

- conftest: shared path/env setup and `qapp` / `settings` fixtures; the per-file copies are
  gone. It also runs `gc.collect()` after each test (see the crash below).
- mac_style: theme icons written once per content hash (not on every launch); shared
  `repolish` / `set_flag` / `make_icon` / `paint_on` helpers.
- series_view: thumbnail shading with flat indices (bit-identical, about 2x faster);
  wrapped-text cache; per-card pixmap cache (pixel-identical). Thumbnails now run on one
  Python thread (`ThreadPoolExecutor`) with results sent through a relay QObject that lives
  for the whole run.
- series_browser: layout cache keyed by row content; per-row pixmap cache (pixel-identical,
  including the half-pixel guide spill into the row above).
- workflow_steps: build the right pane first and move the panels once (stylesheet polish
  2 passes instead of 5), cached icons. Splitter sizes and shown page layouts unchanged.
- center_axes: skip label placement when the camera and window did not change; batch the
  projection; try all fallback directions in one numpy pass. Label positions identical on
  408 random views (incl. tiny windows that hide labels).
- view_cube: hover patches reused; code compacted.
- Module docstrings shortened (the feature lists repeated the code and tests).

## Two latent bugs found (both also in base)

1. Hang: `ThumbnailCache` owned a `QThreadPool`. Deleting the cache (or its panel) while a
   thumbnail job ran made the destructor wait for the job while holding the GIL, and the
   job needed the GIL: a deadlock (reproduced in 15 lines). Fixed by the Python thread and
   relay above; deleting a cache with jobs queued now returns at once, and Qt disconnects
   the deleted cache from the relay.
2. Crash: leftover parentless widgets (e.g. SeriesPanel kept alive by lambda connections)
   were freed by Python's cyclic GC at arbitrary points, including inside Python callbacks
   while Qt walked every widget in `app.setStyle` / `app.setStyleSheet`
   (heap corruption 0xc0000374). Base only escaped by GC timing; removing the per-file
   fixtures shifted it. conftest now collects after each test, at a safe point.

## Numbers (ms, lower is better; base -> new)

Final run on 2026-12-21, base and new interleaved. In-process paths: best of 10, three
rounds each (best over the rounds). Startup: best of 7, two rounds each.

| path | base | new | change |
|---|---|---|---|
| style_apply (theme on a new window) | 7.9 | 0.3 | -96% |
| browser_refresh (series tree, 42 rows) | 20.7 | 8.5 | -59% |
| browser_paint | 5.7 | 1.6 | -72% |
| browser_resize (*) | 19.2 | 7.4 | -61% |
| thumbs_paint | 2.4 | 0.6 | -75% |
| thumbs_resize (*) | 9.7 | 5.0 | -48% |
| thumbnail_shade (512x512x600) | 21.5 | 12.9 | -40% |
| thumbnail_tint | 1.2 | 1.2 | 0% |
| window: mac-b installs in MacMainWindow | 235.5 | 142.2 | -40% |
| startup: mac-b installs | 162.8 | 137.6 | -15% |
| startup: to first shown window | 3664 | 3654 | 0% |
| axes_place_20 (labels, 20 camera moves) | 48.3 | 40.6 | -16% |
| cube_hover_28 | 241.4 | 170.0 | -30% |
| render_20_frames | 167.1 | 165.0 | -1% |
| cube_hit_25 | 2.3-3.0 | 2.8-3.7 | noise |

(*) the bench switches between two widths, so the row and card caches hit; the first
resize to a new width costs about what a refresh costs.

Why some paths are under 50%:

- Startup: about 3.65 s, of which about 2.3 s is importing VTK, scipy and the upstream app,
  and most of the rest is upstream window setup. This scope's work at startup is about
  140 ms (4%), so even removing it entirely would not get close to 50%.
- thumbnail_shade: the remaining time is numpy work on the sampled volume (projection,
  z-buffer, hole filling); under memory pressure base was 52.6 and new 22.4. tint is
  already about 1 ms.
- render_20_frames, cube_hover_28, axes_place_20: bound by VTK OpenGL drawing the whole
  window (upstream scene, mac-a's layers). Label placement is now skipped entirely when the
  camera and window did not change, which is where most of the hover gain comes from
  (checked by running the new tree with the base view_cube.py: same hover and hit times).
- cube_hit_25: hit() is unchanged and the base view_cube.py gives the same numbers in the
  new tree; the spread between runs (about 1 ms) is larger than the difference.

## Lines (wc -l, files in scope incl. build.sh and head3Dv1.spec)

| | base | now | change |
|---|---|---|---|
| all lines | 9036 | 8491 | -6.0% |
| non-blank lines | 7693 | 7232 | -6.0% |

bench/bench_mac_b.py (316 lines, new) is not counted.

## Open

- Line target (30% fewer) not reached: -6%. There is no dead code left in scope (the only
  test-only helpers are item_for_row and visible_rows); getting to -30% would mean deleting
  most comments and blank lines or removing features or tests.
- Not every path reached 50% (see the notes under the numbers).
- Codex review (global CLAUDE.md) not run: children start no subagents; left to the parent.
