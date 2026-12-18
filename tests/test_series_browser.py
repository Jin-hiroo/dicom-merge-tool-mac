"""series_browser.py: 結合結果が元のシリーズを含む木、目のアイコン、結合の元の記録。"""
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

if "app.core.session" not in sys.modules:
    launcher.configure_paths(Path(tempfile.mkdtemp(prefix="head3Dv1-test-")))

from PyQt5 import QtCore, QtGui, QtTest, QtWidgets  # noqa: E402

from app.core import session  # noqa: E402
from app.core.volume import Volume  # noqa: E402
from app.ui.series_panel import ROLE_FIXED, ROLE_MOVING, SeriesEntry, SeriesPanel  # noqa: E402
import series_browser as sb  # noqa: E402
import series_view  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def settings():
    s = QtCore.QSettings("head3Dv1", "test-series-browser")
    s.clear()
    yield s
    s.clear()


def _vol(path=None):
    arr = np.full((8, 8, 8), -1000, np.int16)
    return Volume(array=arr, spacing=(1.0, 1.0, 1.0), origin=(0, 0, 0),
                  direction=np.eye(3), path=path)


def _example():
    """結合結果 #2 = #1 + CT3、#1 = CT1 + CT2 (元コードの一覧の順)。"""
    ct1, ct2, ct3 = (SeriesEntry(f"CT シリーズ {i}", volume=_vol()) for i in (1, 2, 3))
    m1 = SeriesEntry("結合結果 #1", volume=_vol(), merged=True)
    m2 = SeriesEntry("結合結果 #2", volume=_vol(), merged=True)
    assert sb.record_sources(m1, [ct1, ct2])
    assert sb.record_sources(m2, [m1, ct3])
    return [ct1, ct2, ct3, m1, m2]


def _shape(nodes):
    return [(n.row if n.row is not None else (n.ghost, n.title), _shape(n.children))
            for n in nodes]


# ---------------------------------------------------------------------------
# 木の組み立て (Qt を使わない部分)
# ---------------------------------------------------------------------------
def test_merged_results_nest_their_sources():
    entries = _example()
    roots = sb.build_tree(entries)
    # #2 の下に #1 と CT3、#1 の下に CT1 と CT2。根は #2 だけ
    assert _shape(roots) == [(4, [(3, [(0, []), (1, [])]), (2, [])])]
    depth = {n.row: n.depth for n in sb.iter_nodes(roots)}
    assert depth == {4: 0, 3: 1, 0: 2, 1: 2, 2: 1}
    # 全部の行がちょうど 1 回ずつ出る (元コードの行と 1 対 1)
    rows = sorted(n.row for n in sb.iter_nodes(roots) if n.row is not None)
    assert rows == list(range(len(entries)))


def test_roots_keep_list_order_and_unrelated_rows_stay_flat():
    a, b = SeriesEntry("a"), SeriesEntry("b")
    assert _shape(sb.build_tree([a, b])) == [(0, []), (1, [])]


def test_removed_source_becomes_grey_child():
    entries = _example()
    del entries[0]                                   # CT1 を一覧から削除
    roots = sb.build_tree(entries)
    m1 = next(n for n in sb.iter_nodes(roots) if n.row == 2)
    assert [(c.row, c.ghost, c.title) for c in m1.children] == [
        (None, sb.GHOST_REMOVED, "CT シリーズ 1"), (0, "", "CT シリーズ 2")]


def test_source_used_twice_is_placed_once():
    ct1, ct2, ct3 = SeriesEntry("1"), SeriesEntry("2"), SeriesEntry("3")
    m1, m2 = SeriesEntry("m1", merged=True), SeriesEntry("m2", merged=True)
    sb.record_sources(m1, [ct1, ct2])
    sb.record_sources(m2, [ct1, ct3])
    ct1.title = "1 (読込済み)"                    # 参照の項目は今の名前で出す
    roots = sb.build_tree([ct1, ct2, ct3, m1, m2])
    assert _shape(roots) == [(3, [(0, []), (1, [])]),
                             (4, [((sb.GHOST_ELSEWHERE, "1 (読込済み)"), []), (2, [])])]


def test_broken_records_and_cycles_do_not_crash():
    a, b = SeriesEntry("a", merged=True), SeriesEntry("b", merged=True)
    sb.record_sources(a, [b])
    sb.record_sources(b, [a])                        # 普通は起きない輪
    roots = sb.build_tree([a, b])
    rows = [n.row for n in sb.iter_nodes(roots) if n.row is not None]
    assert sorted(rows) == [0, 1]
    c = SeriesEntry("c", merged=True)
    c.meta[sb.SOURCES_KEY] = ["junk", {"uid": 3}, {"uid": ""}, None]
    d = SeriesEntry("d", merged=True)
    d.meta[sb.SOURCES_KEY] = "not a list"
    assert _shape(sb.build_tree([c, d])) == [(0, []), (1, [])]
    assert not sb.record_sources(c, [None, c])        # 自分自身は元にならない


def test_uids_are_stable_and_unique():
    a, b = SeriesEntry("a"), SeriesEntry("b")
    first = sb.assign_uids([a, b])
    assert first == sb.assign_uids([a, b])            # 2 回目も同じ
    b.meta[sb.UID_KEY] = a.meta[sb.UID_KEY]           # 写しなどで重なったら付け直す
    again = sb.assign_uids([a, b])
    assert again[0] == first[0] and again[1] != first[0]


def test_provenance_survives_session_save_and_restore(tmp_path):
    raw = tmp_path / "m1.raw"
    arr = np.memmap(raw, dtype=np.int16, mode="w+", shape=(8, 8, 8))
    arr[:] = 0
    arr.flush()
    ct1 = SeriesEntry("CT 1", info=object(), dicom_ref={"folder": "x", "series_uid": "1"})
    ct2 = SeriesEntry("CT 2", info=object(), dicom_ref={"folder": "x", "series_uid": "2"})
    vol = Volume(array=arr, spacing=(1, 1, 1), origin=(0, 0, 0), direction=np.eye(3),
                 path=raw)
    m1 = SeriesEntry("結合結果 #1", volume=vol, merged=True, meta={"source_count": 2})
    sb.record_sources(m1, [ct1, ct2])
    folder = tmp_path / "session"
    assert session.save_session(folder, [ct1, ct2, m1], {}, copy_volumes=False)
    data = session.load_session(folder)
    restored = [SeriesEntry(title=r["title"], merged=r["merged"], meta=r.get("meta", {}))
                for r in data["entries"]]
    assert _shape(sb.build_tree(restored)) == [(2, [(0, []), (1, [])])]
    assert restored[2].meta["source_count"] == 2      # 元コードの meta は残る


# ---------------------------------------------------------------------------
# 木の部品
# ---------------------------------------------------------------------------
def _panel(settings, entries=()):
    panel = SeriesPanel()
    view = series_view.SeriesView(panel, settings=settings)
    if entries:
        panel.add_entries(list(entries))
    panel.resize(300, 700)
    panel.show()
    QtWidgets.QApplication.processEvents()
    return panel, view


def test_tree_selection_maps_to_upstream_rows(qapp, settings):
    entries = _example()
    panel, view = _panel(settings, entries)
    tree = view.tree
    assert view.mode == series_view.MODE_LIST
    assert tree.isVisible() and not panel.list.isVisible()
    assert panel.list.count() == len(entries)               # 元コードの行はそのまま
    assert tree.visible_rows() == [4, 3, 0, 1, 2]           # 親が上、子は字下げして下

    seen = []
    panel.selection_changed.connect(seen.append)
    tree.setCurrentItem(tree.item_for_row(1))               # 木で選ぶ → 元コードの行
    assert panel.list.currentRow() == 1 and seen[-1] == 1
    panel.list.setCurrentRow(2)                             # 元コードで選ぶ → 木
    assert tree.currentItem() is tree.item_for_row(2)

    # 役割のボタンは元コードの行に効く
    tree.setCurrentItem(tree.item_for_row(0))
    panel.fixed_btn.click()
    assert entries[0].role == ROLE_FIXED
    assert tree.currentItem() is tree.item_for_row(0)       # 作り直しても選択は残る
    panel.close()


def test_collapse_hides_children_and_is_remembered(qapp, settings):
    entries = [SeriesEntry("x", volume=_vol())] + _example()   # 行 0 は木に関係ない行
    panel, view = _panel(settings, entries)
    tree = view.tree
    panel.list.setCurrentRow(0)
    assert tree.visible_rows() == [0, 5, 4, 1, 2, 3]
    tree.item_for_row(4).setExpanded(False)                 # #1 を畳む
    assert tree.visible_rows() == [0, 5, 4, 3]
    uid = entries[4].meta[sb.UID_KEY]
    assert uid in settings.value(sb.COLLAPSED_KEY)

    # 作り直しても (次に開いても) 畳んだまま
    panel.refresh()
    assert tree.visible_rows() == [0, 5, 4, 3]
    panel2, view2 = _panel(settings, entries)
    panel2.list.setCurrentRow(0)
    assert view2.tree.visible_rows() == [0, 5, 4, 3]
    # 畳まれた中の行を選ぶと開いて見せるが、覚えている状態は変えない
    # (セッションを開くとき元コードが途中で行 0 などを選んでも、畳んだ記録が消えない)
    panel2.list.setCurrentRow(1)
    assert view2.tree.visible_rows() == [0, 5, 4, 1, 2, 3]
    assert uid in settings.value(sb.COLLAPSED_KEY)
    panel2.list.setCurrentRow(0)
    panel2.refresh()
    assert view2.tree.visible_rows() == [0, 5, 4, 3]
    # ほかの一覧 (別のセッション) で畳み直しても、前の一覧の記録は消えない
    other = _example()
    panel3, view3 = _panel(settings, other)
    view3.tree.item_for_row(4).setExpanded(False)
    saved = settings.value(sb.COLLAPSED_KEY)
    assert uid in saved and other[4].meta[sb.UID_KEY] in saved
    panel3.close()
    for p in (panel, panel2):
        p.close()


def test_chevron_click_toggles_without_selecting(qapp, settings):
    entries = _example()
    panel, view = _panel(settings, entries)
    tree = view.tree
    panel.list.setCurrentRow(4)
    item = tree.item_for_row(3)                             # #1 (#2 の下)
    chevron = sb.row_geometry(tree.visualItemRect(item), 1)["chevron"].center()
    assert tree.part_at(chevron)[0] == "chevron"
    QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, pos=chevron)
    assert not item.isExpanded() and tree.visible_rows() == [4, 3, 2]
    assert panel.list.currentRow() == 4                    # 矢印を押しても選択は変えない
    QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, pos=chevron)
    assert item.isExpanded()

    # 選んでいる行を畳んで隠したら、畳んだ行が選ばれる
    panel.list.setCurrentRow(0)
    item.setExpanded(False)
    assert panel.list.currentRow() == 3
    panel.close()


def test_double_click_on_tree_loads_unloaded(qapp, settings):
    class Info:
        cols, rows, n_slices = 8, 8, 8
        pixel_spacing = (1.0, 1.0)
        slice_spacing = 1.0
        nbytes = 1024

    entries = [SeriesEntry("loaded", volume=_vol()), SeriesEntry("not yet", info=Info())]
    panel, view = _panel(settings, entries)
    requested = []
    panel.load_requested.connect(requested.append)
    for row in (0, 1):
        item = view.tree.item_for_row(row)
        view.tree.setCurrentItem(item)
        view._on_tree_double_click(item)
    assert requested == [1]
    assert "ダブルクリックで読み込む" in view.tree.tooltip_at(
        view.tree.visualItemRect(view.tree.item_for_row(1)).center())
    panel.close()


def test_header_replaces_title_info_box_and_add_button(qapp, settings):
    panel, view = _panel(settings)
    assert panel.title() == ""
    assert panel.detail.isHidden()                          # 情報欄は 2 行目とツールチップへ
    assert not panel.add_btn.isHidden()                     # 空のときは大きな追加ボタン
    asked = []
    panel.add_folder_requested.connect(lambda: asked.append(1))
    view.add_button.click()
    assert asked == [1]
    panel.add_entries([SeriesEntry("a", volume=_vol())])
    assert panel.add_btn.isHidden() and view.count_label.text() == "1"
    # サムネイルでは元コードの一覧 (カード) を見せ、木は隠す
    view.mode_buttons[series_view.MODE_THUMBS].click()
    qapp.processEvents()
    assert panel.list.isVisible() and not view.tree.isVisible()
    view.set_mode(series_view.MODE_LIST)
    panel.close()


# ---------------------------------------------------------------------------
# 目のアイコンと結合の元の記録 (メインウィンドウにつなぐ部分)
# ---------------------------------------------------------------------------
class _FakeWindow:
    """元コードの MainWindow のうち、ここで使うところだけ。"""

    def __init__(self, panel):
        self.series_panel = panel
        self.show_fixed = QtWidgets.QCheckBox("Fixed")
        self.show_moving = QtWidgets.QCheckBox("Moving")
        for box in (self.show_fixed, self.show_moving):
            box.setChecked(True)
        self.preview_mode = False
        self._preview_entry = None
        self.merged = []

    def _on_merge_done(self, result):              # 元コードと同じ流れ
        if result is None:
            return
        for e in self.series_panel.entries:
            e.role = ""
        entry = SeriesEntry(title=result, volume=_vol(), merged=True, role=ROLE_FIXED)
        self.series_panel.add_entries([entry])
        self.merged.append(entry)


def test_eye_follows_and_toggles_upstream_visibility(qapp, settings):
    a, b, c = (SeriesEntry(t, volume=_vol()) for t in ("a", "b", "c"))
    a.role, b.role = ROLE_FIXED, ROLE_MOVING
    panel, view = _panel(settings, [a, b, c])
    window = _FakeWindow(panel)
    assert sb.install_series_browser(window, view)
    tree = view.tree
    assert tree.eye_state(a)[0] == sb.EYE_ON
    assert tree.eye_state(c)[0] == sb.EYE_NONE and tree.eye_state(c)[1] is None

    panel.list.setCurrentRow(2)
    eye = sb.row_geometry(tree.visualItemRect(tree.item_for_row(1)), 0)["eye"].center()
    assert tree.part_at(eye)[0] == "eye"
    QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, pos=eye)
    assert not window.show_moving.isChecked()               # 元コードのチェックを切り替える
    assert tree.eye_state(b)[0] == sb.EYE_OFF
    assert panel.list.currentRow() == 2                    # 目を押しても選択は変えない
    # 役割の無い行の目は押しても何も起きない
    eye_c = sb.row_geometry(tree.visualItemRect(tree.item_for_row(2)), 0)["eye"].center()
    QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, pos=eye_c)
    assert window.show_fixed.isChecked() and not window.show_moving.isChecked()

    window.preview_mode = True                             # プレビューでは選んだ 1 件だけ
    window._preview_entry = c
    assert tree.eye_state(c)[:2] == (sb.EYE_ON, None)
    assert tree.eye_state(a)[0] == sb.EYE_NONE
    panel.close()


def test_merge_records_sources_and_nests_result(qapp, settings):
    a, b, c = (SeriesEntry(t, volume=_vol()) for t in ("a", "b", "c"))
    panel, view = _panel(settings, [a, b, c])
    window = _FakeWindow(panel)
    sb.install_series_browser(window, view)

    a.role, b.role = ROLE_FIXED, ROLE_MOVING
    window._on_merge_done("結合結果 #1")
    m1 = window.merged[-1]
    assert [s["uid"] for s in sb.sources_of(m1)] == [sb.entry_uid(a), sb.entry_uid(b)]
    assert view.tree.visible_rows() == [2, 3, 0, 1]      # 根は元コードの一覧の順

    # 結合結果を Fixed のまま、もう 1 回結合する
    c.role = ROLE_MOVING
    window._on_merge_done("結合結果 #2")
    assert view.tree.visible_rows() == [4, 3, 0, 1, 2]

    window._on_merge_done(None)                            # 失敗・取り消しでは何も記録しない
    assert len(panel.entries) == 5
    panel.close()


def test_ghost_row_never_becomes_current(qapp, settings):
    entries = _example()
    del entries[0]                                         # CT1 は灰色の「削除済み」に
    panel, view = _panel(settings, entries)
    tree = view.tree
    panel.list.setCurrentRow(1)
    m1 = tree.item_for_row(2)
    ghost = next(m1.child(i) for i in range(m1.childCount())
                 if m1.child(i).data(0, sb.NODE_ROLE).ghost)
    QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton,
                            pos=tree.visualItemRect(ghost).center())
    assert tree.currentItem() is tree.item_for_row(1)      # 見えている選択と元コードが一致
    assert panel.list.currentRow() == 1
    panel.close()


def test_deep_merge_chain_keeps_every_row():
    entries = [SeriesEntry("CT 0", volume=_vol())]
    for i in range(1, 40):                                  # 最新の結果を Fixed にして結合を繰り返す
        ct = SeriesEntry(f"CT {i}", volume=_vol())
        m = SeriesEntry(f"結合結果 #{i}", volume=_vol(), merged=True)
        assert sb.record_sources(m, [entries[-1], ct])
        entries += [ct, m]
    roots = sb.build_tree(entries)
    rows = sorted(n.row for n in sb.iter_nodes(roots) if n.row is not None)
    assert rows == list(range(len(entries)))                # 深くても行は全部出る
    assert max(n.depth for n in sb.iter_nodes(roots)) <= sb.MAX_DEPTH + 1
    deep = sb.row_geometry(QtCore.QRect(0, 0, 280, 28), 30)
    assert deep == sb.row_geometry(QtCore.QRect(0, 0, 280, 28), sb.MAX_VISUAL_DEPTH)


class _FakeViewer:
    """元コードの Viewer3D のうち、ここで使うところだけ。空の面 (None) は置かれない。"""

    def __init__(self):
        self.visible = {}
        self.colors = {}

    def set_surface(self, role, polydata, color=None, *args, **kwargs):
        self.remove_surface(role)
        if polydata is not None:
            self.visible[role] = True
            self.colors[role] = color

    def remove_surface(self, role):
        self.visible.pop(role, None)
        self.colors.pop(role, None)

    def has(self, role):
        return role in self.visible

    def set_visible(self, role, visible):
        if role in self.visible:
            self.visible[role] = bool(visible)

    def set_color(self, role, color):
        if role in self.colors:
            self.colors[role] = tuple(color)


def _preview_window(settings, entries):
    panel, view = _panel(settings, entries)
    window = _FakeWindow(panel)
    window.viewer3d = _FakeViewer()
    assert sb.install_series_browser(window, view)
    window.preview_mode = True
    return panel, view, window


def test_preview_eye_follows_installed_surface(qapp, settings):
    a, b = (SeriesEntry(t, volume=_vol()) for t in ("a", "b"))
    panel, view, window = _preview_window(settings, [a, b])
    window._preview_entry = a
    window.viewer3d.set_surface("preview", "mesh")
    assert view.tree.eye_state(a)[0] == sb.EYE_ON
    window._preview_entry = b                              # B を作り始めて中断した (面は A のまま)
    assert view.tree.eye_state(a)[0] == sb.EYE_ON
    assert view.tree.eye_state(b)[0] == sb.EYE_NONE
    window.viewer3d.remove_surface("preview")
    assert view.tree.eye_state(a)[0] == sb.EYE_NONE

    # 空の面 (閾値で何も残らない) は置かれないので、目は開かない
    window.viewer3d.set_surface("preview", None)
    assert view.tree.eye_state(b)[0] == sb.EYE_NONE and view.tree.eye_state(b)[1] is None
    panel.close()


def test_preview_eye_hides_and_shows_the_preview_surface(qapp, settings):
    a, b = (SeriesEntry(t, volume=_vol()) for t in ("a", "b"))
    panel, view, window = _preview_window(settings, [a, b])
    tree = view.tree
    window._preview_entry = a
    window.viewer3d.set_surface("preview", "mesh")
    window.viewer3d.set_visible("preview", True)            # 元コードは作り終えたら出す
    panel.list.setCurrentRow(1)
    assert tree.eye_state(a)[0] == sb.EYE_ON and tree.eye_state(a)[1] is not None

    eye = sb.row_geometry(tree.visualItemRect(tree.item_for_row(0)), 0)["eye"].center()
    QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, pos=eye)
    assert window.viewer3d.visible["preview"] is False
    assert tree.eye_state(a)[0] == sb.EYE_OFF
    assert panel.list.currentRow() == 1                    # 目を押しても選択は変えない
    QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, pos=eye)
    assert window.viewer3d.visible["preview"] is True and tree.eye_state(a)[0] == sb.EYE_ON

    # 隠したあと別のシリーズの面ができたら、元コードがまた出すので目も開く
    tree.eye_state(a)[1]()
    window._preview_entry = b
    window.viewer3d.set_surface("preview", "mesh")
    assert window.viewer3d.visible["preview"] is True
    assert tree.eye_state(b)[0] == sb.EYE_ON
    assert tree.eye_state(a)[0] == sb.EYE_NONE
    panel.close()


def test_preview_color_follows_the_surface_actually_shown(qapp, settings):
    from app.ui.series_panel import color_for_key
    a, b = (SeriesEntry(t, volume=_vol()) for t in ("a", "b"))
    panel, view, window = _preview_window(settings, [a, b])
    viewer = window.viewer3d

    def upstream_on_color(row):                            # 元コードと同じ (_preview_entry で塗る)
        entry = panel.entry(row)
        if entry is window._preview_entry and viewer.has("preview"):
            viewer.set_color("preview", color_for_key(entry, "preview"))

    window._preview_entry = a
    viewer.set_surface("preview", "mesh", (0.5, 0.5, 0.5))
    window._preview_entry = b                              # B を作り始めて中断した (面は A のまま)
    # 元コードの処理は install より前につながっている (MainWindow.__init__)
    panel.color_changed.disconnect()
    panel.color_changed.connect(upstream_on_color)
    sb.follow_preview_color(window, panel)

    assert sb.apply_color(panel, 1, (0.0, 0.0, 1.0))       # 表示中でない B の色
    assert viewer.colors["preview"] == color_for_key(a, "preview")
    assert sb.apply_color(panel, 0, (1.0, 0.0, 0.0))       # 表示中の A の色
    assert viewer.colors["preview"] == (1.0, 0.0, 0.0)
    panel.close()


def test_color_change_keeps_scroll_position(qapp, settings):
    entries = [SeriesEntry(f"CT {i}", volume=_vol()) for i in range(30)]
    panel, view = _panel(settings, entries)
    tree = view.tree
    panel.list.setCurrentRow(0)
    bar = tree.verticalScrollBar()
    bar.setValue(bar.maximum())
    qapp.processEvents()
    assert bar.value() > 0
    before = bar.value()
    row = tree.visible_rows()[-1]
    tree._exec_menu = lambda menu, _pos: next(a for a in menu.actions() if a.text() == "赤")
    assert tree.choose_color(row, QtCore.QPoint())
    assert bar.value() == before                           # 選んでいる行まで戻らない
    assert panel.list.currentRow() == 0
    panel.close()


def test_swatch_click_changes_display_color(qapp, settings):
    from app import config
    a, b = (SeriesEntry(t, volume=_vol()) for t in ("a", "b"))
    a.role = ROLE_FIXED
    panel, view = _panel(settings, [a, b])
    tree = view.tree
    changed = []
    panel.color_changed.connect(changed.append)
    panel.list.setCurrentRow(1)

    picks = []

    def pick(label):
        def exec_menu(menu, _pos):
            acts = {act.text(): act for act in menu.actions() if not act.isSeparator()}
            picks.append(acts)
            return acts.get(label)
        return exec_menu

    swatch = sb.row_geometry(tree.visualItemRect(tree.item_for_row(0)), 0)["swatch"].center()
    assert tree.part_at(swatch)[0] == "swatch"
    assert tree.tooltip_at(swatch) == "表示色を変える"
    name, rgb = config.SERIES_COLOR_PRESETS[3]
    tree._exec_menu = pick(name)
    QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, pos=swatch)
    assert a.color == tuple(rgb) and changed == [0]
    assert panel.list.currentRow() == 1                    # 色を選んでも選択は変えない
    assert not picks[-1]["既定に戻す"].isEnabled()        # まだ既定の色だった

    # その他の色
    tree._exec_menu = pick("その他の色…")
    tree._pick_custom_color = lambda _initial: QtGui.QColor(0, 255, 0)
    swatch = sb.row_geometry(tree.visualItemRect(tree.item_for_row(0)), 0)["swatch"].center()
    QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, pos=swatch)
    assert a.color == (0.0, 1.0, 0.0) and changed == [0, 0]

    # 取り消し (メニューの外を押した、色の窓を閉じた) では何も変えない
    tree._exec_menu = lambda _menu, _pos: None
    assert not tree.choose_color(0, QtCore.QPoint())
    tree._exec_menu = pick("その他の色…")
    tree._pick_custom_color = lambda _initial: QtGui.QColor()
    assert not tree.choose_color(0, QtCore.QPoint())
    assert a.color == (0.0, 1.0, 0.0) and changed == [0, 0]

    # 既定に戻す
    tree._exec_menu = pick("既定に戻す")
    assert tree.choose_color(0, QtCore.QPoint())
    assert a.color is None and changed == [0, 0, 0]
    tree._exec_menu = pick("既定に戻す")
    tree.choose_color(0, QtCore.QPoint())
    assert not picks[-1]["既定に戻す"].isEnabled()        # 既定のままなら押せない
    panel.close()


# ---------------------------------------------------------------------------
# 矢印キー: 一覧や入力欄では元コードの微調整 (アプリ全体のショートカット) に取られない
# ---------------------------------------------------------------------------
def _nudge_shortcuts(owner, fired):
    """元コードの MainWindow._install_shortcuts と同じ形のショートカット。"""
    from PyQt5 import QtGui
    shortcuts = []
    for key in (QtCore.Qt.Key_Up, QtCore.Qt.Key_Down, QtCore.Qt.Key_Left,
                QtCore.Qt.Key_Right, QtCore.Qt.Key_PageUp, QtCore.Qt.Key_PageDown):
        for mod in (QtCore.Qt.NoModifier, QtCore.Qt.ShiftModifier):
            sc = QtWidgets.QShortcut(QtGui.QKeySequence(int(mod) | int(key)), owner)
            sc.setContext(QtCore.Qt.ApplicationShortcut)
            sc.activated.connect(lambda k=key: fired.append(k))
            shortcuts.append(sc)
    return shortcuts


def _key_event(key, mods):
    from PyQt5 import QtGui
    return QtGui.QKeyEvent(QtCore.QEvent.ShortcutOverride, key, mods)


def _focus(widget):
    widget.setFocus(QtCore.Qt.OtherFocusReason)
    QtWidgets.QApplication.processEvents()
    if QtWidgets.QApplication.focusWidget() is not widget:
        pytest.skip("ウィンドウにフォーカスを移せない環境")


def test_arrow_keys_go_to_browser_tree_not_to_nudge(qapp):
    """木で上下キーを押すと行が動き、Moving は動かない (結合後に見つかった問題)。"""
    host = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(host)
    tree = QtWidgets.QTreeWidget()
    for name in ("a", "b", "c"):
        tree.addTopLevelItem(QtWidgets.QTreeWidgetItem([name]))
    spin = QtWidgets.QDoubleSpinBox()
    button = QtWidgets.QPushButton("x")
    for w in (tree, spin, button):
        layout.addWidget(w)
    fired = []
    shortcuts = _nudge_shortcuts(host, fired)
    guard = sb.NavKeyGuard(host)
    host.show()
    host.activateWindow()
    if not QtTest.QTest.qWaitForWindowActive(host, 2000):
        host.close()
        pytest.skip("ウィンドウを前に出せない環境")

    _focus(tree)
    assert guard.watched is tree
    tree.setCurrentItem(tree.topLevelItem(2))
    QtTest.QTest.keyClick(tree, QtCore.Qt.Key_Up)
    assert tree.currentItem() is tree.topLevelItem(1)       # 行が動く
    QtTest.QTest.keyClick(tree, QtCore.Qt.Key_Down, QtCore.Qt.ShiftModifier)
    assert fired == []                                      # 微調整は起きない

    _focus(spin)                                            # 数値の欄は自分の値を増減する
    QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Up)
    assert spin.value() == pytest.approx(1.0) and fired == []

    _focus(button)                                          # ほかの所では今までどおり微調整
    assert guard.watched is None
    QtTest.QTest.keyClick(button, QtCore.Qt.Key_Up)
    QtTest.QTest.keyClick(button, QtCore.Qt.Key_PageDown, QtCore.Qt.ShiftModifier)
    assert fired == [QtCore.Qt.Key_Up, QtCore.Qt.Key_PageDown]
    # 修飾キー付き (Ctrl+Up など) は一覧でも横取りしない
    assert not sb.is_nav_key(_key_event(QtCore.Qt.Key_Up, QtCore.Qt.ControlModifier))
    assert sb.is_nav_key(_key_event(QtCore.Qt.Key_Left, QtCore.Qt.KeypadModifier))
    host.close()
    del shortcuts


def test_main_window_browser_tree_keeps_arrow_keys(qapp, monkeypatch):
    """本物のメインウィンドウ: 木にフォーカスがあると、上下キーで Moving は動かない。"""
    import mac_window
    monkeypatch.setenv("HEAD3DV1_NO_RESTORE", "1")
    window = mac_window.MacMainWindow()
    try:
        assert isinstance(window.nav_key_guard, sb.NavKeyGuard)
        tree = window.series_view.tree
        window._meshes = {ROLE_MOVING: {}}                  # 元コードが微調整を許す状態
        before = window.align_panel.transform.values()
        window.show()
        window.activateWindow()
        if not QtTest.QTest.qWaitForWindowActive(window, 3000):
            pytest.skip("ウィンドウを前に出せない環境")
        window.series_view.set_mode(series_view.MODE_LIST)
        tree.show()
        _focus(tree)
        for key in (QtCore.Qt.Key_Up, QtCore.Qt.Key_Down, QtCore.Qt.Key_PageUp):
            QtTest.QTest.keyClick(tree, key)
        assert window.align_panel.transform.values() == before
        # 3D ビューでは今までどおり矢印キーで動かせる
        _focus(window.viewer3d.interactor)
        QtTest.QTest.keyClick(window.viewer3d.interactor, QtCore.Qt.Key_Up)
        assert window.align_panel.transform.values()["ty"] == before["ty"] + 1.0
    finally:
        window._meshes = {}
        window.close()
