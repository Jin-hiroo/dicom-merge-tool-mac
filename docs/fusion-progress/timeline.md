# timeline worker: progress

## Done
- `macos/timeline.py`: operation history strip above the progress row.
  - `History` (Qt-free): load / align (collapsed per Fixed+Moving session, last values kept) / merge #n / export (STL, DICOM) / restore. Max 300 events. `to_dict` / `from_dict` tolerate broken data.
  - `TimelineBar`: icons drawn in code, short labels, details in tooltips, first/prev/next/last buttons, horizontal wheel scroll, collapsible (30px open, 20px collapsed; state in QSettings `timeline/collapsed`), right-click to clear.
  - `install_timeline(window)`: wraps `_on_load_done`, `_on_merge_done`, `_on_export_done`, `_on_export_dicom_done`, `_on_session_loaded` on the instance; listens to `align_panel.transform_changed`.
  - Clicking an align marker pushes the current values on upstream's `undo_stack`, sets the transform and emits (same path as upstream reset), so Undo reverts it. Only allowed for the same Fixed/Moving pair, not while busy or in preview mode.
  - Clicking a merge / load marker selects that row in the series list. Merges are never re-run.
  - Persistence: stored in the session manifest under `settings["mac_timeline"]` by wrapping `_collect_settings`; excluded from the startup preferences (`_save_settings`). Restored only with that session.
- `mac_window.py`: one import + one install line + docstring item. `launcher.py`: one self-test check.
- `tests/test_timeline.py`: 24 tests (pure history logic + integration with upstream MainWindow).

## Decisions
- Jumping back to an earlier align marker and then nudging adds a new align marker instead of overwriting the last one.
- Stale markers (pair no longer current / series removed) are grey and explain why in the tooltip.

## Codex review fixes
- Series are matched by a stable key (`uid:<SeriesInstanceUID>` for DICOM, title for merged results), not only by display title.
- Alignment events store the initial placement (`base`) and rotation `center`. A different base starts a new marker and blocks restoring; a changed center is converted (`adjust_for_center`) so the physical pose is the same.
- Clicking a load / merge marker is refused while a task runs (upstream's preview switch would cancel it).
- "Jumped back to an earlier alignment" is tracked separately (`History.align_jump`), so selecting a load marker in between no longer overwrites the newer alignment.
- `History.revision` drives redraws, so the 300-event cap cannot leave markers bound to the wrong event.
- The export target is captured when the export starts (wrapping `_start`), not when it finishes.
- Session data is sanitized more strictly: text fields become strings, non-finite numbers are dropped.

## Left
- Nothing required. Optional: animate the strip when collapsing.
