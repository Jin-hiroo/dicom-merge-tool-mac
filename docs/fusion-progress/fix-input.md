# fix-input: mouse and keyboard routing between the 3D overlays and the Browser

Branch `fix/input` (from `feat/fusion-workbench` at 7ed4605). Worker `input` of thread-batch `fusion-fix`.

## What changed and why

### 2. P1: arrow keys in the Browser changed the alignment

Upstream makes the arrow keys, PageUp and PageDown (plain and with Shift) application-wide `QShortcut`s that nudge
Moving (`MainWindow._install_shortcuts`). In the Browser tree, Up did not move the selection and Moving moved 1 mm,
on every step.

- `macos/series_browser.py`: `NavKeyGuard`, installed by `install_series_browser` (`window.nav_key_guard`).
  It follows `QApplication.focusChanged`. While the focus widget is an item view, line edit, text edit or
  spin box (`NAV_WIDGETS`), it puts an event filter on that one widget and accepts the `ShortcutOverride` for
  those keys (no modifier or Shift; the macOS `KeypadModifier` is ignored). Qt then sends the key to the widget
  as an ordinary key press and does not fire the shortcut.
- Why this option: upstream's shortcuts stay as they are, so nudging still works from the 3D view, buttons and
  the align panel's combo boxes. The filter is only on the focused widget, not on the whole application, so
  Python is not called for every event.
- Side effect, on purpose: in the align panel's value spin boxes, Up/Down now step that field (like any spin box)
  instead of nudging Y. The brief asks for this for "any item view / text field".

### 3. P2: the gizmo took measurement clicks

- `macos/move_gizmo.py`: `MoveGizmo.measuring()` reads `window.measure.tool3d.active`.
  - Decision: while measuring, the handles are **hidden**, not dimmed (`should_show()` is False). Dimmed handles
    still look grabbable and still cover the surface points under them. When measuring ends they come back.
  - `_on_press` also ignores presses while measuring (does not depend on the last render having hidden the handles).
  - New `cancel_drag()`: stops the drag, drops the motion not yet applied, puts the transform back to the values
    at the start of the drag and restores the undo / redo history (through the existing "returned to start" path
    in `_end`). If something else changed the values during the drag (undo, a key nudge), that change wins and
    nothing is reverted. If the controls were disabled during the drag (busy), it still reverts (the gizmo owns
    the last value) but only emits `transform_changed`, so the undo / redo buttons stay disabled.
- `macos/measure.py`: `MeasureController.set_active(True)` calls `window.move_gizmo.cancel_drag()` before
  measuring starts (M key, ruler button or menu).

### 5. P2: a hidden view bar still blocked gizmo handles

- `macos/view_bar.py`: when the bar has no place (`rect is None`), its renderer is turned off with `SetDraw(0)`
  and `rect` is cleared; it is turned on again when it has a place. It also starts with `SetDraw(0)` until the
  first placement.
- `macos/move_gizmo.py` `_covered`: a higher-layer renderer only counts as a control if it draws
  (`GetDraw()`) and has at least one visible prop (`VisibleActorCount() > 0`). This keeps the existing viewport
  test (ViewCube, measure buttons, bar) but no longer treats an empty or switched-off renderer as covering.
  A full rewrite to per-control hit regions was not done: the viewport test is what the controls draw into,
  and the only remaining difference is the bar's 6 px shadow margin.

### 6. P2: the bar covered the measure / named-view buttons in short views

- `macos/measure.py`: new pure function `button_rect(view_w, view_h, cube)` and `Measure3D.button_rect()`
  (logical pixels, top-left origin). `_place_buttons` now uses it, so the drawn buttons and the rect the bar
  avoids come from one place (same numbers as before).
- `macos/view_bar.py`: `place_bar` accepts one rect or a list of rects to avoid. `ViewBar._avoid` returns the
  ViewCube rect and the measure buttons rect. The bar moves left past everything it overlaps; if it does not fit,
  it is hidden (same fallback as a too-narrow view).
- Fallback decision: when nothing fits, the bar is hidden. Showing upstream's old toolbar instead is not possible
  any more at that point (its controls were moved into the bar's popovers) and toggling the toolbar would change
  the 3D view height and could oscillate. So that nothing becomes unreachable, the bar also adds
  表示 > Moving の透過… / 断面… / 表示スタイル (`ViewBar.add_to_menu_bar`); with no bar, the popovers open from
  the bottom center of the 3D view. Fixed / Moving visibility stays in the Browser eye icons, layouts in
  表示 > レイアウト / Alt+1..4.

## Tests (each fails on 7ed4605)

- `tests/test_series_browser.py`: `test_arrow_keys_go_to_browser_tree_not_to_nudge` (tree, spin box, button with
  upstream-shaped ApplicationShortcuts), `test_main_window_browser_tree_keeps_arrow_keys` (real main window: Up in
  the tree does not move Moving; Up in the 3D view still does).
- `tests/test_move_gizmo.py`: `test_measuring_hides_gizmo_and_clicks_place_points`,
  `test_entering_measure_cancels_drag_without_applying`.
- `tests/test_view_bar.py`: `test_place_bar_avoids_cube_and_measure_buttons`,
  `test_short_view_bar_leaves_measure_buttons_clickable` (320 x 168), `test_hidden_bar_does_not_block_gizmo_handles`.

- Added after the Codex review: `test_measure_cancels_drag_even_after_controls_were_disabled`,
  `test_view_menu_reaches_bar_controls_when_bar_is_hidden`.

Full suite: 2 failed (the known Windows-only `test_updater` failures), the rest pass.
`tests/test_measure.py::test_named_views_fly_persist_and_session` failed twice in full-file runs and passed on
re-run and alone: the test uses the fixed QSettings scope `head3Dv1/test-measure`, which other workers' test
processes on this machine clear at the same time. Not related to this change.

## Codex review

1. P2 fixed: a drag canceled after the controls became disabled stayed applied and on the undo stack.
2. P2 fixed: with the bar hidden, opacity / section / style were unreachable (menu entries added).
3. P3 not fixed (open item): a canceled gizmo drag leaves an alignment entry in the Timeline.

## Open items

- Timeline (timeline.py, not owned here): the gizmo applies values live, and the Timeline records every
  `transform_changed`. A canceled drag therefore leaves an alignment entry with the start values (after a load
  entry it is a new entry, which can push out an old one at the history limit). The same already happens on
  7ed4605 when a drag returns to its start, and on undo. A fix belongs in the Timeline / gizmo contract
  (e.g. record gizmo changes only when the drag commits).
- Not checked on a real Mac (Windows only). The keypad-modifier handling follows Qt's documented macOS behaviour.
