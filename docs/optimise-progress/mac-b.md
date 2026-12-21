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
- After the review fixes (full suite, native Qt platform): 264 passed, 2 failed. The 2
  failures are the same Windows-only ones in test_updater (a POSIX path in
  test_install_problem, `/bin/sh` in test_schedule_swap_waits_for_exit_then_replaces); base
  fails them the same way. (Before the fixes: 260 passed; the 4 new tests make 264.)
- The 8 GUI test files of this scope pass 2 of 2 runs in a row after the fixes (110 passed).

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

## Review fixes (Codex review of the merged branch)

3. Thumbnails after quit: the shared executor ran every queued job after Qt had quit and the
   cache was gone (five 150 ms jobs: the process ended about 800 ms after quit). Now a
   cache's queued jobs are cancelled when the cache is freed (`weakref.finalize`; Qt's
   `destroyed` signal crashed when it fired inside garbage collection), and `aboutToQuit`
   shuts the executor down with `wait=False, cancel_futures=True` (a new one is made if
   thumbnails are asked for again). Same scenario now: about 190 to 260 ms from quit to exit
   (the one running job plus interpreter teardown). The deadlock fix is unchanged.
   Test: test_queued_thumbnails_are_dropped_with_their_cache_and_on_quit.
4. Icon cache key: `repr(code.co_consts)` held a nested function's address, so every launch
   wrote a new folder. The key now serialises the drawing code without addresses (bytecode,
   names, constants, sets sorted) and is the same across processes and hash seeds. The icons
   go back to a fixed folder (`theme/`, as in base) with a `.icons-<key>` stamp; one
   directory listing checks the stamp and all 12 PNGs (a missing PNG is redrawn). When it
   redraws, old stamps and legacy icons are cleaned up (see review round 2).
   Tests: test_icon_key_is_the_same_every_launch, test_icon_cleanup_only_removes_generated_files.
5. Font in cache keys: `QFont.key()` leaves out letter and word spacing, stretch,
   capitalization, kerning, hinting and style strategy. `series_view.font_key()` adds them
   and is used by the wrap cache, the row layout and pixmap caches and the card cache.
   Test: test_wrap_cache_tells_letter_spacing_apart (+5 px spacing gives 3 lines, not the
   cached 2).
6. BrowserTree defaults: without color_fn / is_previewed it again uses upstream's
   color_for_key and the panel's preview entry, as in base.
   Test: test_tree_without_callbacks_uses_upstream_color_and_preview.

Each new test fails on the code before the fixes.

Touched paths after the fixes (ms, best of 10 x3 rounds, base / previous head b415f44 /
fixed tree interleaved; the machine was at about 70% CPU from other sessions, so absolute
values are higher than in the table below):

| path | base | previous head | fixed |
|---|---|---|---|
| style_apply (best of 15 x3) | 19.0 | 0.6 | 0.7 |
| thumbnail_shade | 51.2 | 25.0 | 25.2 |
| thumbnail_tint | 4.1 | 2.3 | 2.1 |
| browser_refresh | 29.6 | 9.8 | 10.8 |
| browser_paint | 8.4 | 1.9 | 2.2 |
| browser_resize | 30.7 | 9.1 | 10.3 |
| thumbs_paint | 4.1 | 1.1 | 0.9 |
| thumbs_resize | 15.8 | 7.7 | 6.6 |

The speed-ups hold (fixed vs base: -96% style, -51% shade, -64% refresh, -74% paint,
-66% resize, -78% card paint, -58% card resize); the fixed tree is within run-to-run noise
of the previous head. The cached icon check costs about 0.15 ms more than the old single
`.done` stat (0.49 vs 0.35 ms, once per launch), the price of noticing missing PNGs.

## Review round 2

- Icon cleanup matches only old `.icons-<12 hex digits>` stamps. In legacy folders marked
  with `.done` it removes only the generated PNG names and marker, then uses `rmdir`.
- Rebuilds recheck after cleanup and use a unique temporary file and `os.replace` for
  each PNG and finally the stamp. Two interleavings with a second process are tested.
  A further 100 simultaneous two-process rebuilds passed after adding bounded retries
  for temporary Windows access errors.
- Font keys include both family APIs. After `aboutToQuit`, each cache clears cancelled
  jobs on its Qt thread so the same cache can retry.
- All five regression cases failed on 3eb9452 and passed after the fixes. Native Windows
  Qt suite ran with 268 passes and the same two updater failures. After the Windows
  retry change the eight GUI files passed again (114 tests).

`bench/bench_mac_b.py --repeat 10 style_apply browser thumbnail thumbs`, best ms across
six interleaved rounds, reversing order after three. The largest increase against
3eb9452 was 0.1 ms, within the variation between runs.

| Path | Base 83226b0 | 3eb9452 | Round 2 |
|---|---|---|---|
| style_apply | 11.1 | 0.4 | 0.5 |
| browser_refresh | 16.8 | 8.4 | 8.5 |
| browser_paint | 4.5 | 1.5 | 1.4 |
| browser_resize | 16.4 | 8.4 | 8.2 |
| thumbs_paint | 2.2 | 0.8 | 0.8 |
| thumbs_resize | 9.4 | 5.8 | 4.9 |
| thumbnail_shade | 21.1 | 13.5 | 12.9 |
| thumbnail_tint | 1.2 | 1.3 | 1.2 |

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
| all lines | 9036 | 8633 | -4.5% |
| non-blank lines | 7693 | 7351 | -4.4% |

(Before the review fixes: 8491 / 7232, -6.0%. The fixes and their 4 tests added 142 lines.)

bench/bench_mac_b.py (316 lines, new) is not counted.

## Open

- Line target (30% fewer) not reached: -4.5%. There is no dead code left in scope (the only
  test-only helpers are item_for_row and visible_rows); getting to -30% would mean deleting
  most comments and blank lines or removing features or tests.
- Not every path reached 50% (see the notes under the numbers).
- Codex review (global CLAUDE.md) not run: children start no subagents; left to the parent.
