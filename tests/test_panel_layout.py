"""panel_layout.py: 元コードの道具のパネルの組み直しと、断面の重ね合わせの色。"""
import json
from types import SimpleNamespace

import numpy as np
import pytest
from conftest import needs_screen
from PyQt5 import QtCore, QtGui, QtTest, QtWidgets

import panel_layout
from panel_layout import FALLBACK_TINT, StepSegments, overlap_lines, readable_tint, tint_overlay


def test_overlap_lines_splits_the_upstream_text():
    assert overlap_lines("")[0] == "未計算"
    value, detail = overlap_lines("重なり誤差: 平均 3.76 mm / RMS 4.75 mm (重複点 4,322 / 被覆 22%)")
    assert value == "3.76 mm"
    assert "RMS 4.75 mm" in detail and "4,322" in detail and "22%" in detail
    # Dice の結果は後ろに足される
    assert overlap_lines("平均 1.00 mm / RMS 2.00 mm (重複点 10 / 被覆 5%)   Dice 0.91")[1] \
        .endswith("Dice 0.91")
    # 数値の無い知らせは、文の区切りの長い線で分ける
    assert overlap_lines("重なりなし \u2014 近づけてください") == ("重なりなし", "近づけてください")
    # 面の数値が無いまま Dice だけを計算したときは、折り返せる補足の側に出す
    dice = "   Dice = 0.9123 (重複ボクセル 1,234)" * 3
    assert overlap_lines(dice) == ("未計算", dice.strip())


def test_overlap_lines_matches_what_upstream_writes():
    """元コードの書式が変わると大きな数値が出なくなるので、実際の文で確かめる。"""
    from app.core.metrics import SurfaceMetric
    text = SurfaceMetric.format({"mean_mm": 1.234, "rms_mm": 2.5, "n_overlap": 12345,
                                 "coverage": 0.42})
    assert overlap_lines(text) == ("1.23 mm", "RMS 2.50 mm   重複点 12,345   被覆 42%")


@pytest.mark.parametrize("color, expected", [
    ((0.3, 0.75, 0.9), (0.3, 0.75, 0.9)),
    ((0.8, 0.8, 0.8), FALLBACK_TINT),            # 灰色は CT の濃淡と見分けがつかない
    ((0.9, 0.85, 0.75), FALLBACK_TINT),
    ((1.5, -1.0, 0.0), (1.0, 0.0, 0.0)),
])
def test_readable_tint(color, expected):
    assert readable_tint(color) == expected


def test_tint_overlay_red_equals_upstream():
    """赤で塗ったときは元コードと同じ画素になり、閾値未満と範囲外には触れない。"""
    from app.ui.viewer2d import Viewer2D
    gray = np.arange(256, dtype=np.uint8).reshape(16, 16)
    vals = np.where(np.arange(256).reshape(16, 16) % 3 == 0, 500, -500)
    mask = np.arange(256).reshape(16, 16) % 5 != 0
    viewer = SimpleNamespace(_threshold=100, _overlay_alpha=0.4)
    expected, got, tinted = (np.dstack([gray] * 3) for _ in range(3))
    Viewer2D._overlay_red(viewer, expected, gray, vals, mask)
    tint_overlay(viewer, lambda: (1.0, 0.0, 0.0))
    viewer._overlay_red(got, gray, vals, mask)
    assert np.array_equal(got, expected)
    tint_overlay(viewer, lambda: (0.0, 0.0, 1.0))
    viewer._overlay_red(tinted, gray, vals, mask)
    hit = mask & (vals >= 100)
    assert (tinted[~hit] == np.dstack([gray] * 3)[~hit]).all()
    assert (tinted[hit][:, 2] >= tinted[hit][:, 0]).all() and hit.any()


def test_step_segments_follow_the_combo_both_ways(qapp):
    combo = QtWidgets.QComboBox()
    for step in (0.1, 1.0, 10.0):
        combo.addItem(f"{step:g} mm", step)
    combo.setCurrentIndex(1)
    segments = StepSegments(combo, "移動")
    assert segments.group.checkedId() == 1
    segments.group.button(2).click()
    assert combo.currentData() == 10.0
    combo.setCurrentIndex(0)
    assert segments.group.checkedId() == 0


@pytest.fixture
def window(qapp):
    import mac_window
    w = mac_window.MacMainWindow()
    yield w
    w.runner.blockSignals(True)
    if w.move_gizmo is not None:
        w.move_gizmo.detach()           # 予約した描き直しを、消した後のウィンドウで動かさない


def _entry(title, role=""):
    from app.ui.series_panel import SeriesEntry
    entry = SeriesEntry(title, volume=SimpleNamespace(
        shape=(4, 4, 4), shape_xyz=(4, 4, 4), spacing=(1.0, 1.0, 1.0), nbytes=128))
    entry.role = role
    return entry


@needs_screen
def test_every_panel_is_rearranged(window):
    """1 つでも元の並びに戻っていたら、元コードの作りが変わっている。"""
    assert window.panel_layout and all(window.panel_layout.values())


@needs_screen
def test_align_panel_keeps_working(window):
    panel = window.align_panel
    panel.set_enabled_controls(True)
    panel.step_segments[0].group.button(panel.translate_step.count() - 1).click()
    step = panel.translate_step.currentData()
    minus, plus = panel.rows["tx"].findChildren(QtWidgets.QPushButton)
    plus.click()
    assert panel.rows["tx"].value.value() == pytest.approx(step)
    minus.click()
    minus.click()
    assert panel.rows["tx"].value.value() == pytest.approx(-step)
    panel.undo_btn.click()
    assert panel.rows["tx"].value.value() == pytest.approx(0)
    window.progress.set_metric("重なり誤差: 平均 2.50 mm / RMS 3.00 mm (重複点 12 / 被覆 9%)")
    assert panel.overlap.value.text() == "2.50 mm"
    window.progress.set_metric("")
    assert panel.overlap.value.text() == "未計算"


@needs_screen
def test_only_one_primary_action_in_merge(window):
    panel = window.merge_panel
    assert "\u2014" not in panel.grid_label.text()
    for enabled in (True, False):
        panel.set_merge_enabled(enabled, "")
        primary = [b for b in (panel.merge_btn, panel.export_btn, panel.export_dicom_btn)
                   if b.property("primary") and (b is not panel.merge_btn or enabled)]
        assert primary == [panel.merge_btn if enabled else panel.export_btn]


@needs_screen
def test_steps_fit_the_narrowest_pane(window, qapp):
    """横スクロールは出さないので、いちばん狭い幅 (縦のスクロールバー込み) に中身が収まること。"""
    from workflow_steps import RIGHT_MIN_WIDTH
    window.show()                           # 出すまでは見た目が当たらず、幅が決まらない
    window.viewer3d.initialize()
    window.merge_panel.opt_box.setChecked(True)
    bar = QtWidgets.QScrollBar(QtCore.Qt.Vertical, window)
    bar.ensurePolished()
    # 空白の無い長い名前も折り返す
    names = [_entry("BONE_RECONSTRUCTION_3D_MANDIBLE", "fixed"), _entry("M" * 40, "moving")]
    window.workflow_steps.load_panel.update_state(names, names[0], *names)
    for key, page in window.workflow_steps.pages.items():
        window.workflow_steps._show_step(key)
        qapp.processEvents()
        need = page.findChild(QtWidgets.QScrollArea).widget().minimumSizeHint().width()
        assert need + bar.sizeHint().width() <= RIGHT_MIN_WIDTH, key
    window.hide()


@needs_screen
def test_series_actions_only_with_series(window):
    panel = window.series_panel
    assert panel.series_actions.isHidden()
    panel.entries.append(_entry("A"))
    panel._refresh_buttons()
    assert not panel.series_actions.isHidden()
    assert panel.remove_btn.accessibleName()                 # 絵だけのボタンにも名前がある
    panel.entries.clear()


def _tint(viewer):
    rgb = np.zeros((2, 2, 3), np.uint8)
    viewer._overlay_red(rgb, rgb[..., 0], np.full((2, 2), 30000), np.ones((2, 2), bool))
    return tuple(int(v > 0) for v in rgb[0, 0])


@needs_screen
def test_overlay_keeps_the_color_of_the_series_it_shows(window):
    from app.ui.series_panel import ROLE_MOVING
    panel = window.series_panel
    viewers = [window.viewer2d, *window.view_bar.layouts.quad]
    assert len(viewers) > 1
    for viewer in viewers:
        viewer.refresh = lambda: None
    preview = SimpleNamespace(world_bounds=lambda _t=None: np.array([[0.0] * 3, [1.0] * 3]))
    shown, other = _entry("B", ROLE_MOVING), _entry("C")
    shown.color, other.color = (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)
    panel.entries.extend([shown, other])
    window._meshes[ROLE_MOVING] = {"source": shown.volume}
    window.viewer2d.set_volumes(None, preview, 300)
    assert [_tint(v) for v in viewers] == [(0, 0, 1)] * len(viewers)

    # 役割を C に変え、作り直しを取り消した: 出ているのは B なので、断面も 3D も B の色
    shown.role, other.role = "", ROLE_MOVING
    painted = {}
    window.viewer3d.has = lambda key: key == ROLE_MOVING
    window.viewer3d.set_color = painted.__setitem__
    panel.color_changed.emit(1)
    assert painted == {ROLE_MOVING: shown.color}
    assert _tint(viewers[0]) == (0, 0, 1)
    shown.color = (1.0, 0.0, 0.0)                       # B の色を変えれば、断面も変わる
    panel.color_changed.emit(0)
    assert _tint(viewers[0]) == (1, 0, 0) and painted == {ROLE_MOVING: shown.color}

    # その B を消しても断面には B の画像が残る。C の色にはならない
    panel.entries.remove(shown)
    window._meshes.clear()
    del shown
    assert _tint(viewers[0]) == (1, 0, 0)

    # 断面を隠していて一度も重ねて描かないうちに消えても、色は残る
    hidden = _entry("D")
    hidden.color = (0.0, 0.0, 1.0)
    panel.entries.append(hidden)
    window._meshes[ROLE_MOVING] = {"source": hidden.volume}
    window.viewer2d.set_volumes(None, preview, 300)
    hidden.color = (1.0, 0.0, 1.0)
    panel.color_changed.emit(1)
    panel.entries.remove(hidden)
    del hidden
    assert _tint(viewers[0]) == (1, 0, 1)

    window._meshes[ROLE_MOVING] = {"source": other.volume}
    window.viewer2d.set_volumes(None, preview, 300)
    assert [_tint(v) for v in viewers] == [(0, 1, 0)] * len(viewers)
    del window.viewer3d.has, window.viewer3d.set_color
    window._meshes.clear()
    panel.entries.clear()


@needs_screen
def test_numbers_fit_their_boxes(window):
    from PyQt5.QtWidgets import QStyle, QStyleOptionSpinBox
    for segments in window.align_panel.step_segments:
        for button in segments.group.buttons():
            button.ensurePolished()
            assert button.sizeHint().width() <= button.width()
    spin = window.segment_panel.spin
    option = QStyleOptionSpinBox()
    spin.initStyleOption(option)
    room = spin.style().subControlRect(QStyle.CC_SpinBox, option, QStyle.SC_SpinBoxEditField, spin)
    assert spin.fontMetrics().horizontalAdvance("1500 HU") <= room.width()


@needs_screen
def test_progress_shows_only_while_busy(window):
    progress = window.progress
    assert progress.isHidden()
    progress.set_busy(True)
    assert not progress.isHidden() and window.statusBar().isAncestorOf(progress)
    progress.set_busy(False)
    assert progress.isHidden()


@needs_screen
def test_status_messages_lose_only_the_dash_upstream_adds(window):
    import gc
    gc.collect()                                # 替えた showMessage が残っていること
    bar = window.statusBar()
    for text in ("読込完了: A \u2014 1.1 MB", "HU 閾値 300 \u2014 [再セグメント] で反映",
                 "結合完了: 結合 1 \u2014 継ぎ目 Z 軸"):
        window.statusBar().showMessage(text)
        assert "\u2014" not in bar.currentMessage() and text[:4] in bar.currentMessage()
    window.statusBar().showMessage("読込完了: 骨 \u2014 1.0 MB \u2014 1.1 MB")
    assert bar.currentMessage() == "読込完了: 骨 \u2014 1.0 MB  1.1 MB"      # 名前の中の線は残す
    for text in ("セッションを保存しました: C:/set \u2014 1.1 MB",
                 "書き出しました: C:/顎 \u2014 継ぎ目 A/model.stl"):
        window.statusBar().showMessage(text, 30)
        assert bar.currentMessage() == text
    QtTest.QTest.qWait(150)
    assert bar.currentMessage() == ""           # 消えるまでの時間も渡る


def test_unexpected_window_is_left_alone(qapp):
    assert not any(panel_layout.install_panel_layout(SimpleNamespace()).values())


@needs_screen
def test_step_size_is_reachable_from_the_keyboard(window, qapp):
    """矢印キーは Moving を動かすショートカットでもあるが、切替にフォーカスがあれば値を選ぶ。"""
    panel = window.align_panel
    panel.set_enabled_controls(True)
    window.show()
    window.viewer3d.initialize()            # アプリと同じく、出した直後に 3D を初期化する
    window.workflow_steps._show_step("align")
    window.activateWindow()
    if not QtTest.QTest.qWaitForWindowActive(window, 3000):
        pytest.skip("ウィンドウを前に出せない")
    buttons = panel.step_segments[0].group.buttons()
    now = panel.step_segments[0].group.checkedId()
    assert now > 0
    panel.init_mode.setFocus(QtCore.Qt.TabFocusReason)
    QtTest.QTest.keyClick(panel.init_mode, QtCore.Qt.Key_Tab)
    assert qapp.focusWidget() is buttons[now]                # 選ばれている値に止まる
    qapp.processEvents()
    QtTest.QTest.keyClick(buttons[now], QtCore.Qt.Key_Right)
    assert panel.translate_step.currentIndex() == now + 1
    assert panel.rows["tx"].value.value() == 0
    # Tab は画面の並びどおり (切替 -> X の − -> 値 -> ＋)
    minus, plus = panel.rows["tx"].findChildren(QtWidgets.QPushButton)
    assert buttons[-1].nextInFocusChain() is minus
    window.hide()


@needs_screen
def test_clicking_the_step_size_leaves_the_arrow_keys_to_moving(window, qapp):
    """Tab は macOS の既定の設定でも止まり (StrongFocus)、クリックではフォーカスを取らない。"""
    panel = window.align_panel
    panel.set_enabled_controls(True)
    window.show()
    window.viewer3d.initialize()
    window.workflow_steps._show_step("align")
    window.activateWindow()
    if not QtTest.QTest.qWaitForWindowActive(window, 3000):
        pytest.skip("ウィンドウを前に出せない")
    group = panel.step_segments[0].group
    button = group.checkedButton()
    assert button.focusPolicy() == QtCore.Qt.StrongFocus
    assert all(b.focusPolicy() == QtCore.Qt.NoFocus for b in group.buttons() if b is not button)
    panel.reset_btn.setFocus()
    other = next(b for b in group.buttons() if b is not button)
    for target in (button, other, other):
        qapp.sendEvent(target, QtGui.QEnterEvent(QtCore.QPointF(5, 5), QtCore.QPointF(5, 5),
                                                 QtCore.QPointF(5, 5)))
        QtTest.QTest.mouseClick(target, QtCore.Qt.LeftButton)
        assert target.isChecked() and not target.hasFocus()
        qapp.sendEvent(target, QtCore.QEvent(QtCore.QEvent.Leave))
    assert other.focusPolicy() == QtCore.Qt.StrongFocus
    window.hide()


@needs_screen
def test_dice_alone_does_not_widen_the_panel(window):
    panel = window.align_panel
    before = panel.minimumSizeHint().width()
    for _ in range(3):
        window._on_dice_done({"note": "Dice = 0.9123 (重複ボクセル 1,234,567)"})
    assert panel.overlap.detail.text().count("Dice") == 3
    assert panel.minimumSizeHint().width() <= before


def test_a_panel_that_does_not_fit_is_not_taken_apart(qapp):
    from app.ui.align_panel import AlignPanel
    panel = AlignPanel()
    del panel.rows["ty"]
    before = panel.layout().count()
    with pytest.raises(KeyError):
        panel_layout.arrange_align(panel)
    assert panel.layout().count() == before and not panel.translate_step.isHidden()


OLD_TITLE = "骨 \u2014 軟部 \u2014 120 スライス / 512x512"
NEW_TITLE = "骨 \u2014 軟部 · 120 スライス / 512x512"


@needs_screen
def test_only_the_dash_upstream_adds_is_replaced_in_titles(window, tmp_path):
    from app.core import session
    from app.ui.series_panel import SeriesEntry
    panel = window.series_panel
    assert "\u2014" not in window.windowTitle() and "head3Dv1" in window.windowTitle()
    info = SimpleNamespace(label=lambda: OLD_TITLE, cols=512, rows=512, n_slices=120,
                           pixel_spacing=(1.0, 1.0), slice_spacing=1.0, nbytes=1)
    panel.add_entries([SeriesEntry(OLD_TITLE, info=info), _entry(OLD_TITLE)])
    # 読み込んだシリーズの名前は DICOM の説明そのもの (履歴の照合にも使う) なので変えない
    assert [e.title for e in panel.entries] == [NEW_TITLE, OLD_TITLE]
    # 前の版で保存したセッション: 尋ねる窓・進捗・復元した一覧のどれも同じ
    (tmp_path / session.MANIFEST).write_text(json.dumps({"format": session.FORMAT, "version": 1, "entries": [
        {"kind": "dicom", "title": OLD_TITLE, "was_loaded": False},
        {"kind": "dicom", "title": OLD_TITLE, "was_loaded": True}]}), encoding="utf-8")
    assert session.peek(tmp_path)["titles"] == [NEW_TITLE, OLD_TITLE]
    messages = []
    data = session.load_session(tmp_path, progress_cb=lambda _p, m: messages.append(m))
    assert [r["title"] for r in data["entries"]] == [NEW_TITLE, OLD_TITLE]
    assert messages[0].endswith(NEW_TITLE) and messages[1].endswith(OLD_TITLE)
    for broken in (None, [None], [{"kind": "dicom", "title": 3}], "x"):
        (tmp_path / session.MANIFEST).write_text(json.dumps(
            {"format": session.FORMAT, "version": 1, "entries": broken}), encoding="utf-8")
        assert session.is_session(tmp_path)              # 壊れていても、読むだけでは落ちない
    panel.entries.clear()


@needs_screen
def test_values_follow_the_reset_after_a_merge(window):
    """結合の後に残った値が、次の位置合わせに混ざらない。"""
    panel = window.align_panel
    panel.set_enabled_controls(True)
    panel.rows["tx"].value.setValue(12)
    assert panel.transform.values()["tx"] == 12
    panel.transform.reset()                     # 元コードの _on_merge_done と同じ順
    panel.clear_history()
    assert panel.rows["tx"].value.value() == 0 and not panel.undo_btn.isEnabled()
    panel.rows["ty"].value.setValue(3)
    assert panel.transform.values()["tx"] == 0 and panel.transform.values()["ty"] == 3


def test_overlap_stays_in_the_footer_when_the_panel_kept_its_layout(qapp):
    from app.ui.progress_bar import ProgressBar
    host = QtWidgets.QMainWindow()
    host.setCentralWidget(QtWidgets.QWidget())
    host.progress = ProgressBar()
    host.runner = SimpleNamespace(busy=False)
    QtWidgets.QVBoxLayout(host.centralWidget()).addWidget(host.progress)
    panel_layout.arrange_status(host, metric_elsewhere=False)
    host.progress.set_busy(True)
    host.progress.set_busy(False)
    assert not host.progress.isHidden() and not host.progress.metric.isHidden()


def _cube(name):
    from app.core.volume import Volume
    arr = np.full((16, 16, 16), -1000, dtype=np.int16)
    arr[4:12, 4:12, 4:12] = 1000
    return Volume(array=arr, spacing=(1.0, 1.0, 1.0), origin=(0, 0, 0),
                  direction=np.eye(3), name=name)


@pytest.fixture
def merging(window, qapp, monkeypatch):
    """A (Fixed) と B (Moving) を出し、C も読み込んだ本物のウィンドウ。

    cancel に入れた役割の面の作り直しは、取り消したことになる。merged は結合された組。
    """
    from app.ui.series_panel import SeriesEntry
    from app.workers import tasks
    panel, make, cancel, merged = window.series_panel, window._mesh_worker, set(), []

    def mesh_worker(key, entry):
        worker = make(key, entry)
        if key in cancel:
            worker.cancel()
        return worker

    class MergeWorker(tasks.FunctionWorker):
        def __init__(self, fixed, moving, *_args, **_kwargs):
            super().__init__(lambda **_: None)
            merged.append((fixed.name, moving.name))

    def settle():
        for _ in range(500):
            qapp.processEvents()
            if not window.runner.busy:
                return
            QtTest.QTest.qWait(10)
        raise AssertionError("処理が終わらない")

    def assign(name, role):
        panel.list.setCurrentRow([e.title for e in panel.entries].index(name))
        panel._assign(role)
        settle()

    def dialog(*args, **_):                     # 誰も閉じられない窓で止まらせない
        raise AssertionError(f"知らせの窓が出た: {args[1:3]}")

    for name in ("information", "critical", "warning"):
        monkeypatch.setattr(QtWidgets.QMessageBox, name, staticmethod(dialog))
    monkeypatch.setattr(tasks, "MergeWorker", MergeWorker)
    monkeypatch.setattr(window, "_mesh_worker", mesh_worker)
    monkeypatch.setattr(window, "_confirm", lambda *_: True)
    panel.add_entries([SeriesEntry(n, volume=_cube(n)) for n in "ABC"])
    assign("A", "fixed")
    assign("B", "moving")
    yield SimpleNamespace(window=window, panel=window.merge_panel, cancel=cancel, merged=merged,
                          settle=settle, assign=assign)
    settle()
    panel.entries.clear()


def _blocked(m) -> bool:
    """結合できず、理由と直すボタンが出ているか。ボタンを通らずに頼んでも結合しないこと。"""
    blocked = not m.panel.merge_btn.isEnabled()         # 押す前から正しいこと
    assert blocked == (not m.panel.merge_notice.isHidden())
    if blocked:
        assert m.panel.merge_btn.toolTip() == panel_layout.MERGE_STALE
        assert not m.panel.export_btn.property("primary")
    for ask in (m.panel.merge_requested.emit, m.window.on_merge):
        before = len(m.merged)
        ask()
        m.settle()
        assert len(m.merged) == before + (not blocked)
    return blocked


@needs_screen
def test_merge_waits_until_the_screen_shows_the_chosen_pair(merging):
    m = merging
    assert not _blocked(m) and set(m.merged) == {("A", "B")}
    m.cancel.add("moving")
    m.assign("C", "moving")                     # 作り直しを取り消した: 画面は B のまま
    assert _blocked(m)
    m.panel.redraw_btn.click()                  # もう一度取り消しても変わらない
    m.settle()
    assert _blocked(m)
    m.cancel.clear()
    m.panel.redraw_btn.click()
    m.settle()
    m.merged.clear()
    assert not _blocked(m) and set(m.merged) == {("A", "C")}


@needs_screen
def test_merge_opens_again_when_the_old_choice_comes_back(merging):
    m = merging
    m.cancel.add("moving")
    m.assign("C", "moving")
    assert _blocked(m)
    m.assign("B", "moving")                     # 出ているシリーズに戻した
    assert not _blocked(m) and set(m.merged) == {("A", "B")}


@needs_screen
def test_output_size_belongs_to_the_pair_that_will_be_merged(merging):
    from app.core.volume import Volume
    m = merging
    grid, spin = m.panel.grid_label, m.window.segment_panel.spin
    before = grid.text()
    big = Volume(array=np.zeros((60, 60, 60), np.int16), spacing=(1.0, 1.0, 1.0),
                 origin=(0, 0, 0), direction=np.eye(3), name="C")
    m.window.series_panel.entries[2].volume = big
    m.cancel.update(("fixed", "moving"))
    m.assign("C", "moving")
    m.window.on_transform_changed()             # 止めている間に動かした: 大きさは A と C のもの
    assert grid.text() != before
    spin.setValue(spin.value() + 50)
    m.assign("B", "moving")                     # 面は A と B のままなので、また結合できる
    assert not _blocked(m) and grid.text() == before


@needs_screen
def test_merge_waits_for_the_slices_and_the_placement_too(merging):
    """両方の面の元が合っていても、描き終えていなければ断面と初期配置は前の組のまま。"""
    m = merging
    m.window.segment_panel.spin.setValue(m.window.segment_panel.threshold + 50)
    m.cancel.add("moving")
    m.assign("C", "fixed")                      # Fixed は C になり、Moving (B) で取り消した
    meshes = m.window._meshes
    assert [meshes[r]["source"].name for r in ("fixed", "moving")] == ["C", "B"]
    assert _blocked(m)


@needs_screen
def test_slices_replaced_on_the_way_back_from_preview_block_merging(merging):
    """途中の組の断面が出たままなら、役割と面が元の組に戻っていても結合させない。"""
    m = merging
    steps, spin = m.window.workflow_steps, m.window.segment_panel.spin
    spin.setValue(spin.value() + 50)
    m.cancel.add("moving")
    m.assign("C", "fixed")                      # 3D は C と B、断面は A と B
    for on in (True, False):                    # 戻ると、断面も C と B になる
        steps.set_preview(on)
        m.settle()
    m.assign("A", "fixed")
    meshes = m.window._meshes
    assert [meshes[r]["source"].name for r in ("fixed", "moving")] == ["A", "B"]
    assert _blocked(m)
    m.cancel.clear()
    m.panel.redraw_btn.click()
    m.settle()
    assert not _blocked(m)


@needs_screen
def test_leaving_preview_while_it_is_drawn_does_not_vouch_for_the_pair(merging):
    """プレビューの面ができたときに位置合わせに戻っていても、役割の組を描いたことにしない。"""
    m = merging
    steps, spin = m.window.workflow_steps, m.window.segment_panel.spin
    spin.setValue(spin.value() + 50)
    m.cancel.add("fixed")
    m.assign("C", "fixed")                      # 画面は A と B のまま
    steps.set_preview(True)
    assert m.window.runner.busy
    steps.select("align")                       # 作り終わる前に戻る
    m.settle()
    assert _blocked(m)
    m.cancel.clear()
    m.cancel.add("moving")
    m.panel.redraw_btn.click()                  # C の面だけができ、断面は描き直されない
    m.settle()
    assert _blocked(m)


@needs_screen
@pytest.mark.parametrize("preview", [False, True])
def test_a_failed_redraw_never_leaves_other_slices_on_screen(merging, monkeypatch, preview):
    """元コードは断面の計算に失敗すると前の絵を残す。別のシリーズの絵なら、空にする。"""
    m = merging
    steps = m.window.workflow_steps
    viewers = [m.window.viewer2d, *m.window.view_bar.layouts.quad]
    shown = {}
    for viewer in viewers:
        for axis, canvas in viewer._canvases.items():
            monkeypatch.setattr(canvas, "set_image", lambda image, k=(id(viewer), axis):
                                shown.__setitem__(k, image))
    if preview:                                 # C だけを出してから、A と B に戻る
        m.window.series_panel.list.setCurrentRow(2)
        steps.set_preview(True)
        m.settle()
    for viewer in viewers:
        viewer.refresh()
    assert any(image is not None for image in shown.values())

    def fail(*_args, **_kwargs):
        raise MemoryError
    for viewer in viewers:
        monkeypatch.setattr(viewer, "_sample", fail)
    if preview:
        steps.set_preview(False)
        m.settle()
    else:
        m.assign("C", "moving")
    assert len(shown) == sum(len(v._canvases) for v in viewers)
    assert all(image is None for image in shown.values())


@needs_screen
def test_placement_worked_out_for_another_pair_blocks_merging(merging):
    m = merging
    spin, mode = m.window.segment_panel.spin, m.window.align_panel.init_mode
    m.cancel.update(("fixed", "moving"))
    m.assign("C", "moving")
    mode.setCurrentIndex((mode.currentIndex() + 1) % mode.count())     # A と C で決まる
    spin.setValue(spin.value() + 50)
    m.assign("B", "moving")                     # 面は A と B のまま、初期配置だけが違う
    meshes = m.window._meshes
    assert [meshes[r]["source"].name for r in ("fixed", "moving")] == ["A", "B"]
    assert _blocked(m)
    m.cancel.clear()
    m.panel.redraw_btn.click()
    m.settle()
    assert not _blocked(m)
    mode.setCurrentIndex((mode.currentIndex() + 1) % mode.count())     # 出ている組なら止めない
    assert not _blocked(m)


@needs_screen
def test_roles_changed_during_preview_are_drawn_before_merging(merging):
    m = merging
    m.window.workflow_steps.set_preview(True)
    m.settle()
    m.assign("C", "moving")
    assert m.panel.merge_notice.isHidden() and not m.panel.merge_btn.isEnabled()
    m.window.workflow_steps.set_preview(False)
    m.settle()
    assert _blocked(m)
    m.panel.redraw_btn.click()
    assert m.panel.merge_notice.isHidden()      # 作っている間は出さない
    m.settle()
    assert not _blocked(m)


@needs_screen
def test_a_series_that_is_not_loaded_cannot_be_merged(merging):
    m = merging
    m.window.series_panel.by_role("moving").volume = None
    m.window._update_actions()
    m.window.on_merge()
    assert not m.merged and not m.panel.merge_btn.isEnabled()
    assert m.panel.merge_btn.toolTip() == panel_layout.MERGE_UNLOADED
    assert m.panel.merge_notice.isHidden()      # 作り直しても直らない
