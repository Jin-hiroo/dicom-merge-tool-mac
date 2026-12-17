# fusion-ui / steps: progress note

Branch `fusion/steps`. Worker scope: workflow step tabs, panel chrome, collapsible side panels, window title and modified dot.

## Done

- `macos/workflow_steps.py` (new): `install_workflow_steps(window)`.
  - Step tab row at the top of the window: 読込 / セグメント / 位置合わせ / 結合・書出し, each with a small painted icon and a muted `›` between them.
  - The right side is rebuilt as a header strip (step name + `»` collapse button) and a `QStackedWidget` with one scroll page per step. Upstream's `segment_panel`, `align_panel` and `merge_panel` are moved into their pages (their group-box titles are cleared and they get `pane="true"` so no header strip is drawn twice). Load has a new compact `LoadPanel`: primary "＋ DICOM フォルダを追加…" (emits `series_panel.add_folder_requested`), a one-line next-action hint, the selected series (`entry.detail()`), and the Fixed / Moving summary.
  - Each page ends with a "次へ: <step> ›" button (disabled with the reason as tooltip when the next step is not usable).
  - Availability comes from the pure function `step_reasons()`, which reuses `MacMainWindow._why_disabled` (busy is deliberately ignored so the tabs do not flicker during meshing). Dimmed steps keep their tooltip; clicking one does not switch and shows the reason in the status bar. Load is always available, so going back is never blocked.
  - Refresh: wraps the instance attribute `window._update_actions` (upstream calls it by name after every task, mode change and role change) plus `series_panel.selection_changed` / `roles_changed`.
  - Collapsible panes: the left pane gets a header strip ("シリーズ", taken from the series panel's group-box title, with `«`); the right pane has `»`. A collapsed pane shows an opener at the matching end of the step row. State is stored in `QSettings` (`layout/left_collapsed`, `layout/right_collapsed`) through `window._qsettings()`. Selecting a step re-opens the right pane.
- `macos/window_title.py` (new): `install_document_title(window)`. Title is `<session name or 名称未設定>[*] - head3Dv1`. Wraps the instance attributes `_on_session_saved`, `_start_restore`, `_on_session_loaded` (upstream looks them up by name when it starts the task), and `_on_scan_done` / `_on_load_done` / `_on_merge_done` (non-empty result marks modified). User-action signals `align_panel.transform_changed`, `series_panel.roles_changed` / `remove_requested` / `color_changed`, `segment_panel.apply_requested` mark modified. Session save clears the dot and uses the folder name; restore uses the folder name (autosave restore stays 名称未設定).
- `macos/mac_style.py`: one blue-grey family (BG `#2b3039`, header strip `#353b46`, step row `#23272f`, inputs `#22262d`), hard-coded greys replaced by constants. Group boxes are no longer bordered cards: a 28px header strip (thick top border) with the bold title on it; nested group boxes are a thin rule plus title. QSS block for `#stepBar`, `#paneHeader`, load-panel labels. New `match_view_background(viewer3d)` sets the VTK gradient to `#262a32` to `#3b414c` so the 3D view sits in the same family.
- `macos/mac_window.py`: three install lines at the end of `__init__` plus docstring items 7 and 8.
- Tests: `tests/test_workflow_steps.py`, `tests/test_window_title.py`.

## Decision: steps vs upstream `mode_tabs`

Steps are "what am I doing", `mode_tabs` is "what does the 3D view show". Upstream hides the Fixed / Moving role buttons in preview mode, so tying preview to the Load or Segment step would make it impossible to assign roles there. So:

- `mode_tabs` is hidden (`keep_hidden`) and replaced by a "プレビュー" toggle at the right end of the step row. The toggle only calls `mode_tabs.setCurrentIndex`, so upstream's `on_mode_changed` still does all the mode work through its own signal.
- Selecting Align turns preview off. Turning preview on while in Align moves to Load.
- Merge / Export stays usable in preview (upstream exports the previewed series and hides the merge widgets itself).

## Shared files touched

`macos/mac_window.py` (imports + 3 lines in `__init__` + docstring), `macos/mac_style.py` (colour constants, group-box QSS, one QSS block, `match_view_background`). The series panel itself is not changed except that its group-box title moves into the new left header strip (`setTitle("")` + `pane` property).

## Screenshots

`docs/fusion-progress/steps/*.png` (Windows, Fusion style, synthetic volumes).

## Left / ideas

- Auto-advance is not implemented (optional in the brief).
- 2D slice canvases keep upstream's black background (medical convention; owned by upstream inline styles).

## Codex review (fixed)

- Undo / Redo stopped working when the Align page was hidden (its buttons own the shortcuts) while upstream's app-wide arrow nudges still moved the series. Window-level Undo / Redo shortcuts now press the Align buttons while that page is not shown (disabled while it is shown, to avoid an ambiguous shortcut).
- Changing persisted settings (threshold, initial placement, blend, export options, ...) did not mark the document modified. Their change signals are now connected; `_apply_settings` and session restore are excluded.
- The restored session's title came from the folder remembered at `_start_restore`, which a rejected second restore could overwrite. It now comes from the worker result (`data["folder"]`).
- Preview toggle is disabled while a task runs (upstream would cancel save / merge / export).
- In preview, the Merge / Export step needs a previewed, loaded series (`_export_target`), otherwise it is dimmed with a reason.
- `tests/test_window_title.py` uses its own `HEAD3DV1_SETTINGS_SCOPE`.
