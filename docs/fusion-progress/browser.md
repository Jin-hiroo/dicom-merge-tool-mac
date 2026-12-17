# browser: series list as a Fusion-style Browser tree

Branch: `fusion/browser` (worktree `C:/Users/hatod/.t3/worktrees/dicom-merge-tool-mac/t3-d3fdcbe0-d62062d9a4d1d05c`).

## Done

- `macos/series_browser.py` (new): provenance records, tree building, `BrowserTree` (QTreeWidget) with its own delegate (indent, chevron, eye, swatch, name, badges, dim second line), `install_series_browser(window, view)` (eye wiring + merge hook).
- `macos/series_view.py`: Fusion-like header (`シリーズ` + count, list/grid icon switch, `+` add button), list mode shows the tree and hides upstream's QListWidget, thumbnail mode keeps the upstream list as cards (unchanged). Upstream's group title (`setTitle("")`) and the info box (`panel.detail`) are hidden; the big `＋ 追加` button only shows while the list is empty. Second line is now voxel size + memory (`0.5×0.5×1 mm · 750 KB`, unloaded: `未読込 · 約 120 MB`); full details (voxel counts etc.) are in the row tooltip.
- `macos/mac_window.py`: one line in `install_series_view` (`install_series_browser(window, view)`) and the module docstring item 5.
- Tests: `tests/test_series_browser.py` (new, 17 tests), `tests/test_series_view.py` (2 tests adapted to the tree / new status text).
- Screenshots: `docs/fusion-progress/browser/*.png`.

## Decisions

- Upstream stores no provenance (merged entries only carry `meta = info` with `source_count`). The Mac layer records it in `entry.meta`:
  - `meta["mac_uid"]`: stable id per row, assigned lazily on every refresh (duplicates are re-assigned).
  - `meta["mac_sources"] = [{"uid", "title"}, ...]` on the merged result, written by a wrapper around `window._on_merge_done` (Fixed / Moving are read before upstream clears the roles). Upstream's `on_merge` looks up `self._on_merge_done` at call time, so an instance attribute works.
  - Upstream's session save/restore already serializes `entry.meta` for both DICOM and merged records (autosave and explicit save), so provenance survives restarts without touching QSettings or upstream. Tested with a real `session.save_session` / `load_session` round trip.
- Why a separate QTreeWidget instead of indenting the QListWidget: upstream appends merged results to the end, so sources sit above their result; QListView in ListMode cannot reorder rows visually. The tree is a mirror: each real item stores upstream's row index (1:1), and selection is synced both ways (`tree.currentItemChanged` -> `list.setCurrentRow`, `list.currentRowChanged` -> tree). Upstream keeps using `list.currentRow()` for roles, load, color and remove. The tree is rebuilt after every upstream `refresh()` (same wrapper as before).
- Placement: a row lives under the first (in list order) merged result that lists it. A second result that also used it shows a grey "別の結果の中" reference child. Sources no longer in the list show as grey "削除済み" children. Ghost items have no item flags (not selectable, never current), so the visible selection always matches upstream's row. Cycles / junk records are tolerated.
- Roots are in upstream list order. Merge chains deeper than `MAX_DEPTH` (32) are cut: the deeper row becomes a root and its old parent shows a grey reference, so every live row appears. Indentation stops growing after `MAX_VISUAL_DEPTH` (6).
- Collapse state is per `mac_uid` in QSettings `mac/browser_collapsed`. IDs from other sessions are kept (pruned to the current list only past 500). Selecting a row hidden in a collapsed branch (e.g. from code) expands it on screen but does not change the saved state (upstream selects row 0 for a moment while restoring a session); collapsing a branch that contains the current row selects the collapsed row (Explorer behavior), so role/remove buttons never act on a hidden row.
- Eye: upstream has no per-row check state; 3D visibility is `show_fixed` / `show_moving` checkboxes in the view toolbar. The eye draws that state for the Fixed / Moving row and `toggle()`s the checkbox on click (upstream signal path unchanged). Rows without a role show a faint dot (not clickable). In preview mode the open eye (not clickable) is on the series whose preview surface is actually in the 3D view: `track_preview_surface` wraps `viewer3d.set_surface` / `remove_surface`, because upstream's `_preview_entry` changes when a mesh starts and stays wrong if it is cancelled. Clicking the eye or chevron never changes the selection. Repaints on checkbox toggle and mode tab change.
- Double-click on a tree row loads an unloaded series (same rule as before). Double-click does not expand (chevron only).

## Notes for merging with other workers

- steps worker (panel chrome): this branch sets the series QGroupBox title to `""` and gives it `browserHeader=true` plus a local stylesheet `QGroupBox[browserHeader="true"] { margin-top:0px; }`, because the header now lives inside the card. If steps adds its own section headers for group boxes, either skip the series panel or drop this header label.
- viewbar worker: if `show_fixed` / `show_moving` get hidden or moved, the eye still works as long as the checkbox objects exist on the window (it only calls `isChecked` / `toggle` / `toggled`).
- timeline worker: if it also wraps `window._on_merge_done`, both wrappers compose (each calls the previous attribute).

## Left / ideas

- No right-click context menu on tree rows (Fusion has one); upstream buttons below the list still do roles / color / remove.
- Thumbnail mode stays flat (no nesting), only the 結合 badge.

## Codex review (fixed)

1. Ghost rows could become the current item while upstream kept the previous row, so Remove hit a hidden row: ghosts now have no flags.
2. Session restore could erase the saved collapse state, and saving in one session dropped IDs from another: auto-expansion is no longer saved, other IDs are kept.
3. Deep merge chains (more than 32) dropped rows: they are promoted to roots; indentation is capped.
4. The preview eye pointed at a series whose mesh was cancelled: it follows the installed surface.
5. A rebuild could scroll the selected result off screen: it now scrolls to it if hidden.
