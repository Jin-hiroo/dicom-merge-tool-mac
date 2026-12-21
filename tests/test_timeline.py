"""timeline.py: 操作の履歴 (まとめ方・保存と復元・印を押したときの動き)。"""
import json
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "macos"))

if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") \
        and not os.environ.get("QT_QPA_PLATFORM"):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

import launcher  # noqa: E402

# 他のテストが先に済ませていれば (同じプロセスで 1 回しかできない) そのまま使う
if "app.core.session" not in sys.modules:
    launcher.configure_paths(Path(tempfile.mkdtemp(prefix="head3Dv1-test-")))
os.environ["HEAD3DV1_NO_RESTORE"] = "1"
os.environ["HEAD3DV1_SETTINGS_SCOPE"] = "test-timeline"

from PyQt5 import QtCore, QtWidgets  # noqa: E402

import timeline as tl  # noqa: E402
from timeline import History, event_label  # noqa: E402

SCOPE = "test-timeline"


def _vals(**kw):
    v = dict.fromkeys(tl.TRANSFORM_KEYS, 0.0)
    v.update(kw)
    return v


# -- 中身 (Qt なし) -----------------------------------------------------------
def test_alignment_collapses_per_pair():
    h = History()
    h.add_load("A")
    h.add_load("B")
    h.record_transform(_vals(tx=1), "A", "B")
    h.record_transform(_vals(tx=2), "A", "B")
    h.record_transform(_vals(tx=2, rz=5), "A", "B")
    assert [e["kind"] for e in h.events] == ["load", "load", "align"]
    assert h.events[-1]["values"]["rz"] == 5.0 and h.events[-1]["steps"] == 3
    # 組が変われば新しい印
    h.record_transform(_vals(ty=1), "M", "C")
    assert [e["kind"] for e in h.events][-2:] == ["align", "align"]
    assert h.current == len(h.events) - 1
    # ほかの印を挟むと新しい位置合わせ
    h.add_export("STL", "/tmp/a.stl")
    h.record_transform(_vals(tx=2), "M", "C")
    assert [e["kind"] for e in h.events][-3:] == ["align", "export", "align"]
    # 同じ名前のシリーズは鍵で見分ける
    h = History()
    h.record_transform(_vals(tx=1), "CT", "CT", "uid:1", "uid:2")
    h.record_transform(_vals(tx=2), "CT", "CT", "uid:1", "uid:3")
    assert len(h.events) == 2
    assert tl.same_pair(h.events[0], "CT", "CT", "uid:1", "uid:2")
    assert not tl.same_pair(h.events[0], "CT", "CT", "uid:1", "uid:3")
    # 初期配置 (base) が変われば新しい印
    h = History()
    eye = list(np.eye(4).ravel())
    moved = list(np.eye(4).ravel())
    moved[3] = 10.0
    h.record_transform(_vals(tx=1), "A", "B", base=eye)
    h.record_transform(_vals(tx=2), "A", "B", base=eye, center=[1, 2, 3])
    h.record_transform(_vals(tx=3), "A", "B", base=moved)
    assert len(h.events) == 2 and h.events[0]["center"] == [1, 2, 3]


def test_moving_to_markers():
    # 前の位置合わせへ戻って動かすと新しい印。戻る前の最後の印 (tx=5) は書き換えない
    h = History()
    h.record_transform(_vals(tx=1), "A", "B")
    h.add_load("C")
    h.record_transform(_vals(tx=5), "A", "B")
    assert h.move_to(0)
    h.record_transform(_vals(tx=7), "A", "B")
    assert h.events[2]["values"]["tx"] == 5.0
    assert h.events[3]["values"]["tx"] == 7.0 and h.current == 3
    # 読込の印を押した (一覧で選んだだけ) ときは、位置合わせが続く
    h = History()
    h.add_load("A")
    h.record_transform(_vals(tx=1), "A", "B")
    h.move_to(0)
    h.record_transform(_vals(tx=3), "A", "B")
    assert len(h.events) == 2 and h.events[1]["values"]["tx"] == 3.0 and h.current == 1
    # 戻ったあとで読込の印を押しても、戻ったことは消えない
    h = History()
    h.add_load("A")
    h.record_transform(_vals(tx=1), "A", "B")
    h.add_merge("結合結果 #1")
    h.record_transform(_vals(tx=5), "A", "B")
    h.move_to(1)
    h.move_to(0)
    h.record_transform(_vals(tx=2), "A", "B")
    assert h.events[3]["values"]["tx"] == 5.0          # 新しい方は消えない
    assert h.events[-1]["values"]["tx"] == 2.0 and len(h.events) == 5


def test_restores_in_a_row_collapse_and_history_is_capped():
    h = History()
    h.add_load("A")
    h.add_restore("2026-01-01T10:00:00")
    h.add_restore("2026-01-02T10:00:00")
    assert [e["kind"] for e in h.events] == ["load", "restore"]
    assert h.events[-1]["saved_at"] == "2026-01-02T10:00:00"
    h = History()
    for i in range(tl.MAX_EVENTS + 5):
        h.add_load(str(i))
    assert len(h.events) == tl.MAX_EVENTS
    assert h.events[0]["title"] == "5" and h.current == tl.MAX_EVENTS - 1
    # いっぱいの履歴が一番古いものを捨てたら、数と位置が同じでも revision は変わる
    before = (h.revision, h.current, len(h.events))
    h.record_transform(_vals(tx=1), "A", "B")
    assert (h.current, len(h.events)) == before[1:] and h.revision != before[0]

def test_merge_number_and_labels():
    h = History()
    h.add_merge("結合結果 #3 (3 シリーズ)", "F", "M", _vals(tz=4), "継ぎ目 Z 軸")
    h.add_merge("名前なし")
    assert tl.event_label(h.events[0]) == "結合 #3"
    assert tl.event_label(h.events[1]) == "結合 #2"          # 番号が無ければ数える
    tip = tl.event_tooltip(h.events[0])
    assert "+4.00" in tip and "継ぎ目 Z 軸" in tip
    limit = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(4300)                # 環境変数で外されていても確かめる
    try:
        assert tl.merge_number("結合結果 #" + "9" * 5000, 7) == 7   # int にできない桁数
    finally:
        sys.set_int_max_str_digits(limit)
    h.add_export("STL", "/home/me/out/head.stl", "結合結果 #3")
    assert tl.event_label(h.events[-1]) == "STL"
    assert "head.stl" in tl.event_tooltip(h.events[-1])
    h.add_load("とても長いシリーズの名前です")
    assert len(tl.event_label(h.events[-1])) == tl.LABEL_CHARS


def test_round_trip_through_json():
    h = History()
    h.add_load("A")
    h.record_transform(_vals(tx=1.5, rx=-3), "A", "B")
    h.add_merge("結合結果 #1 (2 シリーズ)", "A", "B", _vals(tx=1.5))
    h.move_to(1)
    data = json.loads(json.dumps(h.to_dict()))
    back = History.from_dict(data)
    assert back.events == h.events and back.current == 1
    d = h.to_dict()                                    # 写しを返す
    d["events"][1]["values"]["tx"] = 99
    assert h.events[1]["values"]["tx"] == 1.5


def test_from_dict_drops_broken_items():
    data = {"version": 1, "current": 99, "events": [
        {"kind": "load", "title": "A", "time": "x"},
        {"kind": "align", "values": {"tx": 1}},                  # 値が足りない
        {"kind": "nope"}, "junk", None,
        {"kind": "align", "values": _vals(ty="2"), "steps": "x", "fixed": None},
    ]}
    h = History.from_dict(data)
    assert [e["kind"] for e in h.events] == ["load", "align"]
    assert h.events[1]["values"]["ty"] == 2.0 and h.events[1]["steps"] == 1
    assert "fixed" not in h.events[1]
    assert h.current == 1                                        # 範囲に収める
    assert History.from_dict({"version": 2, "events": [{"kind": "load"}]}).events == []
    assert History.from_dict({"version": "?"}).events == []
    assert History.from_dict(None).current == -1
    assert History.from_dict({"version": 1e999}).events == []          # int にできない
    big = History.from_dict({"version": 1, "current": 1e999, "events": [{"kind": "load"}]})
    assert big.current == 0
    huge = History.from_dict({"version": 1, "events": [
        {"kind": "load", "title": "A"},
        {"kind": "align", "values": _vals(tx=10 ** 400)},              # float にできない
        {"kind": "align", "values": _vals(), "center": [10 ** 400, 0, 0]}]})
    assert [e["kind"] for e in huge.events] == ["load", "align"]
    assert "center" not in huge.events[1]


def test_adjust_for_center_keeps_the_same_matrix():
    from app.core.transform import RigidTransform
    vals = _vals(tx=3, ty=-2, tz=1, rx=10, ry=-20, rz=30)
    old_c, new_c = (5.0, 6.0, 7.0), (-4.0, 2.0, 9.0)
    moved = tl.adjust_for_center(vals, old_c, new_c)
    a = RigidTransform(**vals, center=old_c).matrix()
    b = RigidTransform(**moved, center=new_c).matrix()
    assert np.allclose(a, b)


def test_from_dict_coerces_text_and_rejects_non_finite():
    data = {"version": tl.FORMAT_VERSION, "current": 0, "events": [
        {"kind": "export", "format": 5, "path": 123},
        {"kind": "align", "values": _vals(tx=float("nan"))},
        {"kind": "align", "values": _vals(tx=1), "base": [1, 2]},
    ]}
    h = History.from_dict(data)
    assert [e["kind"] for e in h.events] == ["export", "align"]
    assert h.events[0]["path"] == "123" and "base" not in h.events[1]
    tl.event_tooltip(h.events[0])                      # 描くときに落ちない


# -- ウィンドウに付けたとき -----------------------------------------------------
@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    QtCore.QSettings("head3Dv1", SCOPE).clear()
    yield app
    QtCore.QSettings("head3Dv1", SCOPE).clear()


class _Info:
    cols, rows, n_slices = 16, 16, 16
    pixel_spacing = (1.0, 1.0)
    slice_spacing = 1.0
    nbytes = 16 ** 3 * 2


def _volume(name):
    from app.core.volume import Volume
    arr = np.full((16, 16, 16), -1000, np.int16)
    arr[4:12, 4:12, 4:12] = 1000
    return Volume(array=arr, spacing=(1.0, 1.0, 1.0), origin=(0, 0, 0),
                  direction=np.eye(3), name=name)


@pytest.fixture
def window(qapp, monkeypatch):
    from app.ui.main_window import MainWindow
    monkeypatch.setattr(QtWidgets.QMessageBox, "information",
                        staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Ok))
    w = MainWindow()
    # 設定の保存先は、先に読み込まれた別のテストが環境変数で決めていることがある
    w._qsettings().remove(tl.COLLAPSED_SETTING)
    w.rebuild_previews = lambda: None          # メッシュ化 (別スレッド) は走らせない
    timeline = tl.install_timeline(w)
    assert timeline is not None
    w.timeline = timeline
    yield w
    w._qsettings().remove(tl.COLLAPSED_SETTING)
    w.close()


def _load(w, title):
    from app.ui.series_panel import SeriesEntry
    w.series_panel.add_entries([SeriesEntry(title=title, info=_Info())])
    w._loading_index = len(w.series_panel.entries) - 1
    w._on_load_done(_volume(title))


def _set_moving(w, index):
    from app.ui.series_panel import ROLE_MOVING
    for e in w.series_panel.entries:
        if e.role == ROLE_MOVING:
            e.role = ""
    w.series_panel.entries[index].role = ROLE_MOVING
    w.series_panel.refresh()
    w.series_panel.roles_changed.emit()


def test_bar_sits_above_the_progress_row(window):
    bar = window.timeline_bar
    layout = window.progress.parentWidget().layout()
    i_bar, i_progress = layout.indexOf(bar), layout.indexOf(window.progress)
    assert 0 <= i_bar < i_progress
    # 区切り線は帯と進捗の行の間に残る
    between = layout.itemAt(i_bar + 1).widget()
    assert isinstance(between, QtWidgets.QFrame) and between is not window.progress
    assert bar.height() <= tl.BAR_HEIGHT


def test_press_on_a_marker_whose_event_changes_activates_nothing(qapp):
    from PyQt5.QtTest import QTest
    h, bar = History(), tl.TimelineBar()
    for i in range(tl.MAX_EVENTS):
        h.add_load(f"CT {i}")
    bar.set_events(h.events, h.current)
    clicked = []
    bar.marker_clicked.connect(clicked.append)
    pressed = bar.buttons()[-2]                                   # CT 298
    QTest.mousePress(pressed, QtCore.Qt.LeftButton)
    h.add_load("CT 300")                      # 履歴が一杯なので、印の中身がひとつずつずれる
    bar.set_events(h.events, h.current)
    assert not pressed.held
    QTest.mouseRelease(pressed, QtCore.Qt.LeftButton)            # 押した部品が離すのを受ける
    QTest.mouseRelease(bar.buttons()[-2], QtCore.Qt.LeftButton)  # 同じ所の印も選ばない
    assert clicked == [] and bar.buttons()[-2].text() == event_label(h.events[-2])
    bar.deleteLater()


@pytest.mark.parametrize("visible", [False, True], ids=["hidden", "visible"])
@pytest.mark.parametrize("keep", [0, 1], ids=["clear", "shrink"])
def test_release_of_removed_marker_does_not_activate_new_event(qapp, keep, visible):
    from PyQt5.QtTest import QTest
    h, bar = History(), tl.TimelineBar()
    if keep:
        h.add_load("CT A")
    h.add_load("CT B")
    bar.set_events(h.events, h.current)
    bar.setVisible(visible)
    clicked = []
    bar.marker_clicked.connect(clicked.append)
    pressed = bar.buttons()[-1]
    QTest.mousePress(pressed, QtCore.Qt.LeftButton)
    if keep:
        h.events.pop()
        h.move_to(0)
    else:
        h.clear()
    bar.set_events(h.events, h.current)
    assert not pressed.held
    h.add_load("CT C")                         # 古い印が消える前に同じ番号を使う
    bar.set_events(h.events, h.current)
    QTest.mouseRelease(pressed, QtCore.Qt.LeftButton)
    assert clicked == []
    QTest.mouseClick(bar.buttons()[-1], QtCore.Qt.LeftButton)
    assert clicked == [keep]
    bar.deleteLater()


def test_records_and_restores_alignment(window, qapp):
    w = window
    _load(w, "CT A")
    _load(w, "CT B")
    _set_moving(w, 1)
    a = w.align_panel
    a._on_nudge("tx", 1.0)
    a._on_nudge("tx", 1.0)
    a._on_nudge("rz", 1.0)
    h = w.timeline.history
    assert [e["kind"] for e in h.events] == ["load", "load", "align"]
    first = dict(h.events[2]["values"])
    assert first["tx"] == 2 * a.current_step("tx") and first["rz"] != 0

    # 読込の印を押すと一覧で選ばれる (セッションは切れない)
    w.timeline.activate(0)
    assert w.series_panel.list.currentRow() == 0
    a._on_nudge("ty", 1.0)
    assert len(h.events) == 3

    # 別の印 (書き出し) を挟んでから動かすと新しい位置合わせの印
    w._on_export_done({"path": "/tmp/x/out.stl", "triangles": 1, "points": 1,
                       "bounds_mm": [1, 1, 1], "file_bytes": 1})
    a.reset()
    assert [e["kind"] for e in h.events][-2:] == ["export", "align"]
    assert h.events[3]["path"].endswith("out.stl")

    # 前の位置合わせの印を押すと、その値に戻る。記録は増えず、元に戻すで取り消せる
    before = len(h.events)
    w.timeline.activate(2)
    assert a.transform.values()["rz"] == h.events[2]["values"]["rz"]
    assert a.transform.values()["ty"] == h.events[2]["values"]["ty"]
    assert len(h.events) == before and h.current == 2
    assert w.timeline_bar.buttons()[2].isChecked()
    a.undo()                                       # 元コードの元に戻す
    assert a.transform.values() == pytest.approx(dict.fromkeys(tl.TRANSFORM_KEYS, 0.0))
    # 元に戻したのも位置合わせの操作なので、戻った先ではなく新しい印になる
    assert len(h.events) == before + 1


def test_merge_marker_selects_the_result(window):
    w = window
    _load(w, "CT A")
    _load(w, "CT B")
    _set_moving(w, 1)
    w.align_panel._on_nudge("tz", 1.0)
    tz = w.align_panel.transform.tz
    w._on_merge_done({"volume": _volume("結合結果 #1 (2 シリーズ)"),
                      "info": {"seam_axis": "Z", "overlap_mm": 10.0}})
    h = w.timeline.history
    merge = h.events[-1]
    assert merge["kind"] == "merge" and merge["number"] == 1
    assert merge["values"]["tz"] == tz                  # 結合前の値 (結合後は 0 に戻る)
    assert (merge["fixed"], merge["moving"]) == ("CT A", "CT B")

    # 組が変わったので、前の位置合わせは押しても戻らない
    stale = w.timeline.stale_indexes()
    assert 2 in stale and len(h.events) - 1 not in stale
    w.series_panel.list.setCurrentRow(0)
    w.timeline.activate(len(h.events) - 1)
    assert w.series_panel.current_entry().title == "結合結果 #1 (2 シリーズ)"
    w.timeline.activate(2)
    assert w.align_panel.transform.tz == 0.0

    # 一覧から消すと印は「戻せない」になる
    w.series_panel.remove_entry(len(w.series_panel.entries) - 1)
    assert len(h.events) - 1 in w.timeline.stale_indexes()


def test_saved_with_the_session_not_the_preferences(window):
    w = window
    _load(w, "CT A")
    settings = w._collect_settings()
    assert settings[tl.SETTINGS_KEY]["events"][0]["title"] == "CT A"
    json.dumps(settings)                                # マニフェストに書ける

    w._save_settings()
    raw = w._qsettings().value("panels/settings")
    assert raw and tl.SETTINGS_KEY not in json.loads(raw)

    # セッションを復元すると、その履歴に入れ替わり、復元の印が付く
    saved = settings[tl.SETTINGS_KEY]
    _load(w, "CT B")
    w._on_session_loaded({"settings": {tl.SETTINGS_KEY: saved}, "entries": [],
                          "saved_at": "2026-12-01T09:00:00", "folder": "/tmp/s"})
    kinds = [e["kind"] for e in w.timeline.history.events]
    assert kinds == ["load", "restore"]
    # 履歴を持たない (古い) セッションなら復元の印だけ
    w._on_session_loaded({"settings": {}, "entries": [], "saved_at": ""})
    assert [e["kind"] for e in w.timeline.history.events] == ["restore"]


def test_collapse_is_remembered(window):
    bar = window.timeline_bar
    bar.set_collapsed(True)
    assert bar.height() == tl.COLLAPSED_HEIGHT and bar.scroll.isHidden()
    value = window._qsettings().value(tl.COLLAPSED_SETTING)
    assert str(value).lower() == "true"
    bar.set_collapsed(False)
    assert bar.height() == tl.BAR_HEIGHT and not bar.scroll.isHidden()


def test_install_gives_up_quietly_on_unexpected_window(qapp):
    assert tl.install_timeline(QtWidgets.QMainWindow()) is None


def test_marker_does_not_change_selection_while_busy(window, monkeypatch):
    w = window
    _load(w, "CT A")
    _load(w, "CT B")
    w.series_panel.list.setCurrentRow(1)
    monkeypatch.setattr(w.timeline, "_busy", lambda: True)
    w.timeline.activate(0)
    assert w.series_panel.list.currentRow() == 1


def test_export_records_the_target_from_when_it_started(window, monkeypatch):
    from app.ui.series_panel import ROLE_FIXED
    w = window
    _load(w, "CT A")
    _load(w, "CT B")
    w.series_panel.entries[0].role = ROLE_FIXED
    monkeypatch.setattr(w.runner, "start", lambda worker: True)
    w._start(type("ExportWorker", (), {})(), w._on_export_done, "書き出し中")
    w.series_panel.entries[0].role = ""
    w.series_panel.entries[1].role = ROLE_FIXED            # 途中で対象が変わっても
    w._on_export_done({"path": "C:/x/a.stl", "triangles": 1, "points": 1,
                       "bounds_mm": [1, 1, 1], "file_bytes": 10})
    event = w.timeline.history.events[-1]
    assert event["kind"] == "export" and event["target"] == "CT A"


# -- 行の見分け方 (結合結果の名前の使い回し、古いセッション) ----------------------
MERGED = "結合結果 #1 (2 シリーズ)"
NOTE = "継ぎ目 Z 軸 / 重複 10.0 mm"


def _merge(w, title=MERGED):
    w._on_merge_done({"volume": _volume(title),
                      "info": {"seam_axis": "Z", "overlap_mm": 10.0}})
    return len(w.series_panel.entries) - 1


def _set_roles(w, fixed, moving):
    from app.ui.series_panel import ROLE_FIXED, ROLE_MOVING
    for e in w.series_panel.entries:
        e.role = ""
    if fixed is not None:
        w.series_panel.entries[fixed].role = ROLE_FIXED
    w.series_panel.entries[moving].role = ROLE_MOVING
    w.series_panel.refresh()
    w.series_panel.roles_changed.emit()


def test_merge_marker_does_not_select_a_replacement_with_the_same_name(window):
    """結合結果を消して別の組を結合すると、元コードは同じ名前 (結合結果 #1) を使い回す。
    古い結合の印はその新しい結果を指してはいけない。"""
    w = window
    _load(w, "CT A")
    _load(w, "CT B")
    _set_moving(w, 1)
    row = _merge(w)
    h = w.timeline.history
    first = len(h.events) - 1
    assert h.events[first]["key"].startswith(tl.KEY_ROW)

    w.series_panel.remove_entry(row)
    _load(w, "CT C")
    _set_moving(w, len(w.series_panel.entries) - 1)
    _merge(w)                                       # 同じ名前の別の結合結果
    second = len(h.events) - 1
    assert h.events[second]["title"] == h.events[first]["title"]

    stale = w.timeline.stale_indexes()
    assert first in stale and second not in stale
    w.series_panel.list.setCurrentRow(0)
    w.timeline.activate(first)
    assert w.series_panel.list.currentRow() == 0    # 新しい結果を選ばない
    w.timeline.activate(second)
    assert w.series_panel.current_entry().title == MERGED


def test_alignment_on_a_merged_input_does_not_apply_to_a_replacement(window):
    """結合結果を Fixed にした位置合わせは、同じ名前・同じ初期配置の別の結合結果では戻せない。"""
    w = window
    _load(w, "CT A")
    _load(w, "CT B")
    _set_moving(w, 1)
    merged = _merge(w)                              # 結合結果が Fixed になる
    _load(w, "CT C")
    c = len(w.series_panel.entries) - 1
    _set_roles(w, merged, c)
    w.align_panel._on_nudge("tx", 1.0)
    h = w.timeline.history
    align = len(h.events) - 1
    assert h.events[align]["kind"] == "align"
    assert align not in w.timeline.stale_indexes()

    w.series_panel.remove_entry(merged)
    _merge(w)                                       # 同じ名前の結合結果を作り直す
    replacement = len(w.series_panel.entries) - 1
    c = next(i for i, e in enumerate(w.series_panel.entries) if e.title == "CT C")
    _set_roles(w, replacement, c)
    assert align in w.timeline.stale_indexes()
    w.timeline.activate(align)
    assert w.align_panel.transform.values()["tx"] == 0.0


def test_extreme_saved_center_is_not_applied(window):
    """合わせ直すと無限大になる中心の位置合わせは、戻さずに断る。"""
    w = window
    _load(w, "CT A")
    _load(w, "CT B")
    _set_moving(w, 1)
    w.align_panel._on_nudge("tx", 1.0)
    h = w.timeline.history
    align = len(h.events) - 1
    assert h.events[align]["kind"] == "align"
    h.events[align]["values"] = _vals(rz=180.0)
    h.events[align]["center"] = [1.5e308, 0.0, 0.0]
    before = w.align_panel.transform.values()
    w.timeline.activate(align)
    assert w.align_panel.transform.values() == before

    # 中心が逆向きに極端でも、桁あふれを例外にする設定で落ちずに断る
    with np.errstate(all="raise"):
        out = tl.adjust_for_center(_vals(rz=180.0), [1.5e308, 0, 0], [-1.5e308, 0, 0])
    assert tl.clean_values(out) is None


def _legacy_session(volume_title=MERGED):
    """鍵の仕組みを変える前に保存したセッション (行の鍵 mac: を持たない)。"""
    vals = _vals(tx=3)
    events = [
        {"kind": "load", "title": "CT A", "key": "uid:1.2.1", "time": ""},
        {"kind": "align", "values": vals, "steps": 1, "fixed": "CT A", "moving": "CT B",
         "fixed_key": "uid:1.2.1", "moving_key": "uid:1.2.2", "time": ""},
        # 消された結合結果 (名前は後の結合で使い回された)
        {"kind": "merge", "title": MERGED, "number": 1, "fixed": "CT X",
         "moving": "CT Y", "note": NOTE, "time": ""},
        {"kind": "merge", "title": MERGED, "number": 1, "fixed": "CT A",
         "moving": "CT B", "note": NOTE, "time": ""},
        # 結合結果を名前で指していた位置合わせ
        {"kind": "align", "values": vals, "steps": 1, "fixed": MERGED, "moving": "CT B",
         "fixed_key": "title:" + MERGED, "moving_key": "uid:1.2.2", "time": ""},
    ]
    entries = [
        {"title": "CT A", "info": _Info(), "dicom": {"folder": "/x", "series_uid": "1.2.1"}},
        {"title": "CT B", "info": _Info(), "dicom": {"folder": "/x", "series_uid": "1.2.2"}},
        {"title": volume_title, "merged": True, "volume": _volume(volume_title),
         "meta": {"seam_axis": "Z", "overlap_mm": 10.0, "source_count": 2,
                  "mac_uid": "m1",
                  "mac_sources": [{"uid": "a", "title": "CT A"},
                                  {"uid": "b", "title": "CT B"}]}},
    ]
    settings = {tl.SETTINGS_KEY: {"version": 1, "current": 4, "events": events}}
    return {"settings": json.loads(json.dumps(settings)), "entries": entries,
            "saved_at": "2026-12-01T09:00:00", "folder": "/tmp/s"}


def test_legacy_session_markers_resolve_only_when_established(window):
    w = window
    w._on_session_loaded(_legacy_session())
    h = w.timeline.history
    assert [e["kind"] for e in h.events] == ["load", "align", "merge", "merge", "align",
                                             "restore"]
    # 記録された元の組・継ぎ目が合う方だけが結合結果の行を指す
    assert h.events[3]["key"] == tl.KEY_ROW + "m1"
    assert h.events[2]["key"] == tl.KEY_NONE

    _set_roles(w, 0, 1)                             # DICOM の組 (SeriesInstanceUID で分かる)
    stale = w.timeline.stale_indexes()
    assert 0 not in stale and 1 not in stale
    assert 2 in stale and 3 not in stale
    _set_roles(w, 2, 1)                             # 名前でしか指していない結合結果
    assert 4 in w.timeline.stale_indexes()

    w.series_panel.list.setCurrentRow(0)
    w.timeline.activate(3)
    assert w.series_panel.current_entry().title == MERGED

    # 一度確かめた印は、その行を消した後の同じ名前の結合結果を指さない
    w.series_panel.remove_entry(2)
    _set_moving(w, 1)
    _merge(w)
    assert 3 in w.timeline.stale_indexes()

    # 保存し直しても鍵は残る (確かめられなかった印も戻らないまま)
    again = json.loads(json.dumps(w._collect_settings()[tl.SETTINGS_KEY]))
    keys = [e.get("key") for e in again["events"] if e["kind"] == "merge"]
    assert keys[:2] == [tl.KEY_NONE, tl.KEY_ROW + "m1"]


def test_legacy_merge_without_recorded_sources_stays_stale(window):
    data = _legacy_session()
    del data["entries"][2]["meta"]["mac_sources"]   # ブラウザの記録が無い
    window._on_session_loaded(data)
    h = window.timeline.history
    assert h.events[3]["key"] == tl.KEY_NONE
    assert 3 in window.timeline.stale_indexes()


# -- 題名の未保存の印 ---------------------------------------------------------
@pytest.fixture
def titled_window(qapp, monkeypatch):
    import window_title as wt
    from app.ui.main_window import MainWindow
    monkeypatch.setattr(QtWidgets.QMessageBox, "information",
                        staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Ok))
    w = MainWindow()
    w._qsettings().remove(tl.COLLAPSED_SETTING)
    w.rebuild_previews = lambda: None
    w.document_title = wt.install_document_title(w)     # MacMainWindow と同じ順
    w.timeline = tl.install_timeline(w)
    assert w.document_title is not None and w.timeline is not None
    yield w
    w._qsettings().remove(tl.COLLAPSED_SETTING)
    w.close()


def test_timeline_changes_mark_the_document_modified(titled_window, tmp_path):
    w = titled_window
    doc = w.document_title
    _load(w, "CT A")
    w._on_session_saved({"folder": str(tmp_path / "case01"), "entries": 1, "volumes": 0,
                         "bytes": 0})
    assert not w.isWindowModified()

    # 書き出しは履歴 (セッションに保存される) を変える
    w._on_export_done({"path": "C:/x/a.stl", "triangles": 1, "points": 1,
                       "bounds_mm": [1, 1, 1], "file_bytes": 10})
    assert w.isWindowModified()

    doc.set_document("case01")
    w.timeline.clear()                              # 履歴を消す
    assert w.isWindowModified()
    doc.set_document("case01")
    w.timeline.clear()                              # 空の履歴を消しても変わらない
    assert not w.isWindowModified()

    # 保存のための収集と、保存の完了では印を付けない
    _load(w, "CT B")
    doc.set_document("case01")
    w._collect_settings()
    w._on_session_saved({"folder": str(tmp_path / "case01"), "entries": 2, "volumes": 0,
                         "bytes": 0})
    assert not w.isWindowModified()

    # 復元は利用者の変更ではない
    w.setWindowModified(True)
    w._on_session_loaded(_legacy_session())
    assert not w.isWindowModified()
    assert w.timeline.history.events[-1]["kind"] == "restore"


def test_legacy_merges_with_identical_records_stay_stale(window):
    """同じ記録 (名前・元の組・継ぎ目) の結合結果が 2 つあり片方が消されていると、
    どちらの印が残った行のものか分からない。どちらの印にも行を付けない。"""
    data = _legacy_session()
    events = data["settings"][tl.SETTINGS_KEY]["events"]
    events[2].update(fixed="CT A", moving="CT B")
    window._on_session_loaded(data)
    h = window.timeline.history
    assert h.events[2]["key"] == tl.KEY_NONE and h.events[3]["key"] == tl.KEY_NONE
    stale = window.timeline.stale_indexes()
    assert 2 in stale and 3 in stale


def test_legacy_dicom_key_prefers_the_single_loaded_duplicate(window):
    """同じフォルダを 2 回読んだ (同じ SeriesInstanceUID の行が 2 つある) とき、古い読込の
    印は読み込み済みの方を選ぶ。どちらとも言えなければ選ばない。"""
    data = _legacy_session()
    dup = dict(data["entries"][0], volume=_volume("CT A"))
    data["entries"].insert(1, dup)                  # 2 行目が読み込み済みの同じシリーズ
    window._on_session_loaded(data)
    window.series_panel.list.setCurrentRow(3)
    window.timeline.activate(0)
    assert window.series_panel.list.currentRow() == 1

    window.series_panel.entries[1].volume = None    # どちらも読み込んでいない
    assert 0 in window.timeline.stale_indexes()
    # 位置合わせの組も、どちらの行のものか分からなければ戻せない
    _set_roles(window, 0, 2)
    assert 1 in window.timeline.stale_indexes()


def test_changes_during_a_running_save_stay_unsaved(titled_window, tmp_path, monkeypatch):
    """保存の中身は始めたときに集まる。保存の処理中に変えたものは、完了しても未保存のまま。"""
    w = titled_window
    _load(w, "CT A")
    monkeypatch.setattr(w.runner, "start", lambda worker: True)
    info = {"folder": str(tmp_path / "case01"), "entries": 1, "volumes": 0, "bytes": 0}
    save = type("SaveSessionWorker", (), {})

    w._start(save(), w._on_session_saved, "保存中")
    w._on_session_saved(info)                       # 途中で何も変えていない
    assert not w.isWindowModified()

    w._start(save(), w._on_session_saved, "保存中")
    w.timeline.clear()                              # 保存の処理中に履歴を消した
    w._on_session_saved(info)
    assert w.isWindowModified()
    assert w.windowTitle().startswith("case01")


def test_legacy_merge_matching_compares_rows_by_identity(monkeypatch):
    """古い結合の印の突き合わせで、行を値で比べない (SeriesEntry の == はボリュームの配列を
    比べて例外になる)。印ごとに別の行が 1 つずつ当てはまれば、それぞれに付ける。"""
    class Row:
        merged = True

        def __init__(self, uid):
            self.title = "結合結果 #2"
            self.meta = {"mac_uid": uid}

        def __eq__(self, other):
            raise ValueError("The truth value of an array is ambiguous")

        __hash__ = object.__hash__

    first, second = Row("a"), Row("b")
    owner = {"one": first, "two": second}
    monkeypatch.setattr(tl, "_legacy_merge_matches",
                        lambda event, entry: owner[event["which"]] is entry)
    h = tl.History()
    h.events = [{"kind": tl.KIND_MERGE, "title": "結合結果 #2", "which": "one"},
                {"kind": tl.KIND_MERGE, "title": "結合結果 #2", "which": "two"}]
    tl.resolve_legacy_merges(h, [first, second])
    assert [e["key"] for e in h.events] == [tl.entry_key(first), tl.entry_key(second)]
