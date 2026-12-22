"""series_view.py / mac_controls.py: シリーズ一覧の表示切替・サムネイル・ボタンの出し方。"""
import threading

import numpy as np
from PyQt5 import QtCore, QtGui, QtWidgets, sip

from app.core.volume import Volume
from app.ui.series_panel import ROLE_FIXED, ROLE_MOVING, SeriesEntry, SeriesPanel
import mac_controls
import series_view


def _volume(blocks, shape=(40, 40, 40), direction=None):
    """blocks: [(z0, z1, y0, y1, x0, x1), …] を骨 (1000 HU) にしたボリューム。"""
    arr = np.full(shape, -1000, np.int16)
    for z0, z1, y0, y1, x0, x1 in blocks:
        arr[z0:z1, y0:y1, x0:x1] = 1000
    return Volume(array=arr, spacing=(1.0, 1.0, 1.0), origin=(0, 0, 0),
                  direction=np.eye(3) if direction is None else np.asarray(direction, float))


class _Info:
    cols, rows, n_slices = 64, 64, 30
    pixel_spacing = (0.5, 0.5)
    slice_spacing = 1.0
    nbytes = 64 * 64 * 30 * 2


# ---------------------------------------------------------------------------
# サムネイルの描画
# ---------------------------------------------------------------------------
def test_render_shade_orientation_matches_front_view():
    # 頭側 (+z) の左寄り (+x、患者の左 = 正面から見て右) に大きな塊、足側の右寄りに小さな塊
    vol = _volume([(30, 40, 10, 30, 25, 40), (0, 6, 10, 30, 0, 8)])
    shade, mask = series_view.render_shade(vol.array, vol.spacing, vol.direction, 300,
                                           yaw=0, pitch=0)
    rows, cols = np.nonzero(mask)
    big = mask[: mask.shape[0] // 3]                 # 画像の上の方
    assert big[:, mask.shape[1] // 2:].sum() > big[:, : mask.shape[1] // 2].sum()
    assert rows.min() == 0 and cols.max() == mask.shape[1] - 1
    assert 0.0 <= shade.min() and shade.max() <= 1.0
    assert shade[mask].max() > 0.5                   # 正面を向いた面は明るい


def test_render_shade_follows_direction_matrix():
    # スライスの並びが逆 (k が足側へ進む) でも、頭側は画像の上に出る
    flipped = np.diag([1.0, 1.0, -1.0])
    vol = _volume([(0, 6, 10, 30, 10, 30)], direction=flipped)   # k=0 側 = 頭側
    _, mask = series_view.render_shade(vol.array, vol.spacing, vol.direction, 300,
                                       yaw=0, pitch=0)
    assert mask.shape[0] < 20                        # 塊の高さぶんだけ


def test_render_shade_empty_and_tint(qapp):
    empty = _volume([])
    assert series_view.render_shade(empty.array, empty.spacing, empty.direction, 300) is None
    vol = _volume([(5, 35, 5, 35, 5, 35)])
    result = series_view.render_shade(vol.array, vol.spacing, vol.direction, 300)
    image = series_view.tint(result, (0.3, 0.78, 0.9))
    assert (image.width(), image.height()) == result[0].shape[::-1]
    h, w = result[1].shape
    assert image.pixelColor(w // 2, h // 2).alpha() == 255      # 中は不透明
    assert image.pixelColor(0, 0).alpha() < 255                 # 角は透明か縁の半透明
    # 斜めの輪郭は半透明の画素でなめらかにする (0 か 255 だけに戻るとギザギザになる)
    alphas = {image.pixelColor(x, y).alpha() for x in range(w) for y in range(h)}
    assert any(0 < a < 255 for a in alphas)
    assert max(image.width(), image.height()) <= series_view.THUMB_PX


def test_render_shade_flat_face_has_no_black_specks():
    # 正面から見た箱は奥行きが一定 (near == far)。奥行きの値が大きいと float32 の
    # 丸めの誤差が目立つので、手前の面を奥 (500 mm) に置き、穴を開けて縁を作る
    # (ならすときに写っていない所と混ざる)。黒い点が出ないこと
    arr = np.full((40, 40, 40), -1000, np.int16)
    arr[5:35, 25:35, 5:35] = 1000
    arr[14:26, :, 14:26] = -1000
    shade, mask = series_view.render_shade(arr, (1.0, 20.0, 1.0), np.eye(3), 300,
                                           yaw=0, pitch=0)
    assert shade[mask].min() > 0.2


def test_thumbnail_cache_renders_in_background(qapp):
    cache = series_view.ThumbnailCache()
    vol = _volume([(5, 35, 5, 35, 5, 35)])
    assert cache.image(vol, 300, (1, 0, 0)) is None          # 作り始める
    assert cache.image(vol, 300, (1, 0, 0)) is None          # 二重には作らない
    assert len(cache._pending) == 1
    assert cache.wait()
    qapp.processEvents()
    image = cache.image(vol, 300, (1, 0, 0))
    assert image is not None and not image.isNull()
    assert cache.image(vol, 300, (0, 1, 0)) is not None      # 色だけ違えばすぐ出る
    empty = _volume([])
    cache.image(empty, 300, (1, 0, 0))
    cache.wait()
    qapp.processEvents()
    assert cache.image(empty, 300, (1, 0, 0)).isNull()       # 写るものが無い
    cache.forget_except([vol])
    assert all(v is vol for v, _ in cache._shades.values())


# ---------------------------------------------------------------------------
# 一覧
# ---------------------------------------------------------------------------
def _panel(settings, entries=()):
    panel = SeriesPanel()
    view = series_view.SeriesView(panel, settings=settings)
    if entries:
        panel.add_entries(list(entries))
    panel.resize(300, 600)
    panel.show()
    QtWidgets.QApplication.processEvents()
    return panel, view


def test_view_mode_toggle_and_persistence(qapp, settings):
    entries = [SeriesEntry(f"s{i}", volume=_volume([(5, 35, 5, 35, 5, 35)]))
               for i in range(4)]
    panel, view = _panel(settings, entries)
    assert view.mode == series_view.MODE_LIST
    assert panel.list.viewMode() == QtWidgets.QListView.ListMode

    view.mode_buttons[series_view.MODE_THUMBS].click()
    qapp.processEvents()
    assert view.mode == series_view.MODE_THUMBS
    assert panel.list.viewMode() == QtWidgets.QListView.IconMode
    assert panel.list.movement() == QtWidgets.QListView.Static     # 並べ替えさせない
    xs = {panel.list.visualItemRect(panel.list.item(i)).x() for i in range(4)}
    assert len(xs) >= 2                                            # 2 列以上に並ぶ
    assert settings.value(series_view.SETTINGS_KEY) == series_view.MODE_THUMBS

    # 次に開いたときは前回の表示で始まる
    panel2, view2 = _panel(settings, entries)
    assert view2.mode == series_view.MODE_THUMBS
    view2.set_mode(series_view.MODE_LIST)
    assert panel2.list.gridSize() == QtCore.QSize() or not panel2.list.gridSize().isValid()
    for p in (panel, panel2):
        p.close()


def test_selection_and_roles_still_work(qapp, settings):
    entries = [SeriesEntry("a", volume=_volume([(5, 35, 5, 35, 5, 35)])),
               SeriesEntry("b", volume=_volume([(5, 35, 5, 35, 5, 35)]))]
    panel, view = _panel(settings, entries)
    view.set_mode(series_view.MODE_THUMBS)
    seen = []
    panel.selection_changed.connect(seen.append)
    panel.list.setCurrentRow(0)
    panel.fixed_btn.click()
    assert entries[0].role == ROLE_FIXED and seen[-1] == 0
    assert panel.list.count() == 2                                 # refresh を包んでも行は同じ
    panel.close()


def test_double_click_loads_unloaded_series(qapp, settings):
    entries = [SeriesEntry("loaded", volume=_volume([(5, 35, 5, 35, 5, 35)])),
               SeriesEntry("not yet", info=_Info())]
    panel, view = _panel(settings, entries)
    requested = []
    panel.load_requested.connect(requested.append)
    panel.list.itemDoubleClicked.emit(panel.list.item(0))
    panel.list.itemDoubleClicked.emit(panel.list.item(1))
    assert requested == [1]
    panel.close()


def test_empty_hint(qapp, settings):
    panel, view = _panel(settings)
    assert view.empty_hint.isVisible()
    panel.add_entries([SeriesEntry("a", info=_Info())])
    assert not view.empty_hint.isVisible()
    panel.remove_entry(0)
    assert view.empty_hint.isVisible()
    panel.close()


def test_entry_status_text():
    vol = _volume([(5, 35, 5, 35, 5, 35)])
    # 2 行目はボクセルの大きさとメモリ (一覧の下の情報欄の代わり)
    assert series_view.entry_status(SeriesEntry("a", volume=vol)) == "1 mm · 125 KB"
    vol.spacing = (0.5, 0.5, 1.25)
    assert series_view.entry_status(SeriesEntry("a", volume=vol)).startswith("0.5×0.5×1.25 mm · ")
    assert series_view.entry_status(SeriesEntry("u", info=_Info())).startswith("未読込 · 約 ")
    assert series_view.entry_status(SeriesEntry("x")) == "未読込"


# ---------------------------------------------------------------------------
# ボタン
# ---------------------------------------------------------------------------
def test_series_buttons_follow_selection(qapp, settings):
    panel, _ = _panel(settings)
    assert mac_controls.clarify_series_buttons(panel)
    assert panel.add_btn.property("primary") is True                # 空なら最初の一歩を強調
    assert panel.remove_btn.property("danger") is True
    assert panel.clear_role_btn.text() == "選択解除"
    # 役割のボタンに色は付けない (シリーズの表示色と食い違って紛らわしいため)
    assert panel.fixed_btn.icon().isNull() and panel.moving_btn.icon().isNull()
    # 札 (Fixed / Moving / 結合 / 表示中) はどれも同じ灰色
    assert set(series_view.BADGES) == {"fixed", "moving", "merged", "preview"}
    assert series_view.BADGE_BG.name() == "#3d4350"
    for text in series_view.BADGES.values():
        image = QtGui.QImage(120, 40, QtGui.QImage.Format_ARGB32)
        image.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(image)
        rect = series_view._badge(painter, text, 0, 0, QtWidgets.QApplication.font())
        painter.end()
        # 文字の左の余白 (文字は左端から 5px 目から) は札の地の色
        assert image.pixelColor(rect.left() + 3, rect.center().y()) == series_view.BADGE_BG

    # 並び: Fixed / Moving の行のすぐ下に「色」、その下に「選択解除」
    layout = panel.layout()
    role_row = next(i for i in range(layout.count())
                    if layout.itemAt(i).layout() is not None
                    and layout.itemAt(i).layout().indexOf(panel.fixed_btn) >= 0)
    assert layout.indexOf(panel.color_btn) == role_row + 1
    assert layout.indexOf(panel.clear_role_btn) == role_row + 2

    loaded = SeriesEntry("loaded", volume=_volume([(5, 35, 5, 35, 5, 35)]))
    unloaded = SeriesEntry("not yet", info=_Info())
    panel.add_entries([loaded, unloaded])
    assert panel.add_btn.property("primary") is False

    panel.list.setCurrentRow(1)                                     # 未読込
    assert not panel.load_btn.isHidden()
    assert panel.load_btn.property("primary") is True
    assert not panel.fixed_btn.isEnabled()

    panel.list.setCurrentRow(0)                                     # 読込済み・役割なし
    assert panel.load_btn.isHidden()
    assert panel.clear_role_btn.isHidden()
    assert panel.fixed_btn.text() == "Fixed"
    panel.fixed_btn.click()
    assert loaded.role == ROLE_FIXED
    assert panel.fixed_btn.text().startswith("✓")
    assert not panel.fixed_btn.isEnabled() and panel.moving_btn.isEnabled()
    assert not panel.clear_role_btn.isHidden()

    panel.set_mode(True)                                            # プレビューでは役割を隠す
    assert panel.clear_role_btn.isHidden() and panel.fixed_btn.isHidden()
    panel.set_mode(False)
    panel.moving_btn.click()
    assert loaded.role == ROLE_MOVING
    assert panel.moving_btn.text() == "✓ Moving"
    assert panel.fixed_btn.text() == "Fixed"
    panel.close()


def test_render_shade_edge_cases():
    # 丸め誤差で範囲外の添字になりやすい形 (Codex のレビューで見つかったもの)
    arr = np.full((100, 20, 20), 1000, np.int16)
    result = series_view.render_shade(arr, (0.5, 0.5, 3.26), np.eye(3), 300)
    assert result is not None and result[1].any()
    # 1 本の線だけ (投影が 1 ピクセル幅になる) でも落ちない
    line = np.full((30, 30, 30), -1000, np.int16)
    line[:, 15, 15] = 1000
    shade, mask = series_view.render_shade(line, (1, 1, 1), np.eye(3), 300, yaw=0, pitch=0)
    assert mask.any() and min(mask.shape) >= 3


def test_thumbnail_cache_drops_removed_while_rendering(qapp):
    cache = series_view.ThumbnailCache()
    vol = _volume([(5, 35, 5, 35, 5, 35)])
    assert cache.image(vol, 300, (1, 0, 0)) is None
    cache.forget_except([])                         # 計算中に一覧から消えた
    cache.wait()
    qapp.processEvents()
    assert not cache._shades and not cache._pending


# ---------------------------------------------------------------------------
# 長い名前は省略せずに折り返す
# ---------------------------------------------------------------------------
def test_wrap_text_keeps_every_character(qapp):
    font = QtWidgets.QApplication.font()
    text = "結合結果 #12 (5 シリーズ) 頭部から頸部までの長い名前"
    lines = series_view.wrap_text(text, font, 60, max_lines=100)
    assert len(lines) > 1
    assert "".join(lines).replace(" ", "") == text.replace(" ", "")
    assert series_view.wrap_text("短い", font, 500) == ["短い"]
    # 上限の行数を超えるときだけ最後の行を省略する
    clipped = series_view.wrap_text(text * 4, font, 60, max_lines=2)
    assert len(clipped) == 2 and clipped[-1].endswith("…")


def test_long_names_make_rows_and_cards_taller(qapp, settings):
    short = SeriesEntry("短い", volume=_volume([(5, 35, 5, 35, 5, 35)]))
    panel, view = _panel(settings, [short])
    tree = view.tree
    row_h = tree.visualItemRect(tree.item_for_row(0)).height()
    card_h = view.card_size().height()

    long_entry = SeriesEntry("結合結果 #12 (5 シリーズ) 頭部から頸部までの長い名前",
                             volume=_volume([(5, 35, 5, 35, 5, 35)]))
    long_entry.role = ROLE_FIXED
    panel.add_entries([long_entry])
    qapp.processEvents()
    assert tree.visualItemRect(tree.item_for_row(1)).height() > row_h
    assert tree.visualItemRect(tree.item_for_row(0)).height() == row_h

    view.set_mode(series_view.MODE_THUMBS)
    qapp.processEvents()
    assert view.card_size().height() > card_h
    assert panel.list.gridSize() == view.card_size()
    panel.close()


def test_queued_thumbnails_are_dropped_with_their_cache_and_on_quit(qapp):
    started, gate = threading.Event(), threading.Event()
    blocker = series_view._executor().submit(lambda: started.set() or gate.wait(10))
    assert started.wait(30)                                     # 先の仕事で詰まらせる
    try:
        vol = _volume([(5, 35, 5, 35, 5, 35)])
        owner = QtCore.QObject()
        cache = series_view.ThumbnailCache(owner)
        for threshold in (300, 301, 302):
            cache.image(vol, threshold, (1, 0, 0))
        jobs = list(cache._jobs)
        del cache
        sip.delete(owner)                                       # 一覧が消えた
        assert len(jobs) == 3 and all(job.cancelled() for job in jobs)
        cache = series_view.ThumbnailCache()
        cache.image(vol, 300, (1, 0, 0))
        jobs = list(cache._jobs)
        QtCore.QTimer.singleShot(0, qapp.quit)
        qapp.exec_()                                            # aboutToQuit
        assert jobs[0].cancelled()
    finally:
        gate.set()
    assert blocker.result() is True
    assert not cache._pending                                   # 同じ一覧でまた作れる
    assert cache.image(vol, 300, (1, 0, 0)) is None and cache.wait()
    qapp.processEvents()
    assert not cache.image(vol, 300, (1, 0, 0)).isNull()


def test_late_thumbnail_goes_only_to_the_request_that_made_it(qapp):
    # 計算中に一覧から消えたボリュームの結果は、同じ key で頼み直した分に入れない
    # (消えたボリュームの id を新しいボリュームが使い回すと key が同じになる)
    started, gate = threading.Event(), threading.Event()
    blocker = series_view._executor().submit(lambda: started.set() or gate.wait(10))
    assert started.wait(30)
    try:
        vol = _volume([(5, 35, 5, 35, 5, 35)])
        cache = series_view.ThumbnailCache()
        cache.image(vol, 300, (1, 0, 0))
        key, (_, _, first) = next(iter(cache._pending.items()))
        cache.forget_except([])                                 # 一覧から消えた
        cache.image(vol, 300, (1, 0, 0))                        # 同じ key で頼み直す
        second = cache._pending[key][2]
        assert second != first
        cache._on_relay(first, key, None)                       # 前の分が遅れて届く
        assert cache._pending[key][2] == second and key not in cache._shades
    finally:
        gate.set()
    assert blocker.result() is True
    assert cache.wait()
    qapp.processEvents()
    assert not cache._pending
    assert not cache.image(vol, 300, (1, 0, 0)).isNull()


def test_wrap_cache_tells_letter_spacing_apart(qapp):
    font = QtGui.QFont(qapp.font())
    text = "CT シリーズ 頭部から頸部まで 造影あり 2 回目"
    width = QtGui.QFontMetrics(font).horizontalAdvance(text) // 2 + 8
    plain = series_view.wrap_text(text, font, width)
    wide = QtGui.QFont(font)
    wide.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 5)
    spaced = series_view.wrap_text(text, wide, width)
    series_view._WRAPPED.clear()
    assert spaced == series_view.wrap_text(text, wide, width) and len(spaced) > len(plain)


def test_wrap_cache_tells_font_families_apart(qapp):
    arial, courier = QtGui.QFont(), QtGui.QFont()
    for font, family in ((arial, "Arial"), (courier, "Courier New")):
        font.setFamilies([family])
        font.setPixelSize(16)
    text = "i" * 30
    series_view.wrap_text(text, arial, 125)
    cached = series_view.wrap_text(text, courier, 125)
    assert cached == list(series_view._wrap(text, courier, 125, series_view.MAX_LINES))
    assert series_view.font_key(arial) != series_view.font_key(courier)
