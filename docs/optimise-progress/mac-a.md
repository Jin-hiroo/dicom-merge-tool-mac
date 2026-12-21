# mac-a progress (measure / timeline / view_bar / move_gizmo)

Branch `perf/optimise-mac-a`. Benchmark: `bench/bench_mac_a.py` (best of 5, µs per call).
Run on Windows with the native Qt platform (`QT_QPA_PLATFORM` unset): VTK crashes under
`offscreen` on this machine. Baseline numbers: `docs/optimise-progress/mac-a-before.json`.
Compare against the baseline modules with `--macos <copy of macos/ at 3146fe3>`.

## Status
- [x] timeline.py: reuse marker buttons, cache icons (commit 1cd0877)
- [x] move_gizmo.py, view_bar.py: cache geometry, persistent VTK arrays, shared helpers (ebf1589)
- [ ] measure.py: vectorised sync, locator for all meshes, cached label fonts
- [ ] tests: merge / parametrise
- [ ] after numbers, line counts

## Tests
Baseline full suite: 260 passed, 2 failed (tests/test_updater.py, outside scope, fail the
same way before any change: missing executable on Windows).
