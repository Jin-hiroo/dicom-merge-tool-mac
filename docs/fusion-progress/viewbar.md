# viewbar: floating view bar and viewport layouts

Branch `fusion/viewbar`. Module: `macos/view_bar.py` (`install_view_bar(window)`), tests: `tests/test_view_bar.py`.

## Done

- Floating bar at the bottom center of the 3D view: fit all, Fixed / Moving eye toggles (drawn in the series' actual color, muted when hidden), Moving transparency (popover with upstream's `moving_opacity`), section plane (popover with upstream's `clip_check` / `clip_axis` / `clip_slider`, icon highlighted while active), display style menu (surface / wireframe / points, also applied to surfaces upstream creates later), layout menu.
- Upstream widgets are re-parented into the popovers, not rebuilt, so upstream signals stay the source of truth. The upstream toolbar row is hidden (`keep_hidden`). If the bar cannot be built, the old toolbar stays (mac_controls still wraps it).
- Layouts: 3D only, 3D + slices (upstream default), slices only, quad (3D, Axial, Coronal, Sagittal). Quad uses three extra `Viewer2D` subclasses (`QuadSlice`) that receive the same calls upstream sends to `viewer2d` (`set_volumes`, `set_transform`, `set_threshold`, `clear`, overlay alpha) and render only while quad is shown. Stored in QSettings (`view/layout`), menu 表示 > レイアウト, shortcuts Alt+1..4 (checked against upstream shortcuts in a test).
- The bar avoids the ViewCube (moves left, or hides if the view is too small).

## Decisions

- The bar is drawn inside VTK (QPainter image as a texture on a layer-3 renderer), not as a Qt widget over the VTK view: on macOS the VTK view is its own NSView, so overlaid Qt widgets are not transparent or get hidden (same reason as view_cube.py). Popovers are Qt `Popup` windows, which are separate windows and overlay fine on macOS.
- Mouse: a Qt event filter on the QVTK interactor consumes only presses on the bar; everything else passes through to VTK and other features (ViewCube).
- The 3D QVTK widget is never re-parented (on macOS that recreates the native view). Layouts only show / hide parts of upstream's central splitter.
- Lifetime: the bar holds the main window through a weak reference, its event filter / redraw are no-ops after `detach`, and on close it drops QVTK's `parent.destroyed -> close` connection after `close_viewer` already finalized the render window. Without this, a closed window collected by Python's cyclic GC ran QVTK `closeEvent` on a wrapper whose attributes were already cleared (infinite `__getattr__` recursion), which PyQt turns into a process abort (0xC0000409). Seen in tests; would also have been possible at app exit.

## Codex review (commit 750e163) and fixes

1. Launcher GUI self-test expected the old FlowLayout toolbar: self-test now checks the bar when it is installed (launcher.py, small change). `launcher.py --self-test` passes.
2. Layout restore rendered VTK before `show()` / `initialize()`: the bar and layouts now render only after VTK is initialized.
3. Quad slices did not share slice positions with the main 2D view: slice sliders are now linked both ways per axis.
4. VTK's W / S keys changed actors without updating the style menu: the bar re-reads the actor representation after key presses.
5. Without a ViewCube, hiding the toolbar removed the fallback view buttons: the bar is not installed when the ViewCube is missing.
6. A late install failure left upstream controls in popovers: controls are moved into popovers last, so a failure leaves them in the toolbar.
7. A right press on the bar during a left drag swallowed the left release: swallowing is now tracked per button, and presses during a drag started outside go to VTK.

Each fix has a regression test.

## Tests

- `tests/test_view_bar.py`: 20 tests (pure layout math, painting, VTK image flip, toolbar replacement, click handling, display style, layouts + persistence, quad following upstream calls, shortcut clashes). GUI tests delete their windows deterministically after each test.
- `tests/test_view_cube.py::test_late_install_failure_is_rolled_back` now also disables `install_view_bar` (it counts renderers).
- Full suite: 98 passed, 2 known Windows-only failures in `test_updater.py`.

## Left / not verified

- Not run on a real Mac. The macOS reasoning (VTK-drawn bar, Popup popovers, no re-parenting) is from the existing view_cube.py notes.
- Screenshots: `docs/fusion-progress/viewbar/*.png`.
