"""mac_window.py: ツールバーの折り返しと、ウィンドウを画面に収める処理。"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "macos"))

# 画面の無い Linux では offscreen で動かす (macOS ではそのまま)
if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") \
        and not os.environ.get("QT_QPA_PLATFORM"):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

import launcher  # noqa: E402

# 他のテストが先に済ませていれば (同じプロセスで 1 回しかできない) そのまま使う
if "app.core.session" not in sys.modules:
    launcher.configure_paths(Path(tempfile.mkdtemp(prefix="head3Dv1-test-")))
os.environ["HEAD3DV1_NO_RESTORE"] = "1"
os.environ["HEAD3DV1_SETTINGS_SCOPE"] = "test-mac-window"

from PyQt5 import QtCore, QtWidgets  # noqa: E402

import mac_window  # noqa: E402
from mac_window import FlowLayout, fit_to_screen  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    QtCore.QSettings("head3Dv1", "test-mac-window").clear()


def _buttons(n, width=100):
    host = QtWidgets.QWidget()
    flow = FlowLayout(host)
    flow.setContentsMargins(0, 0, 0, 0)
    for i in range(n):
        b = QtWidgets.QPushButton(f"b{i}")
        b.setFixedWidth(width)
        flow.add_widget(b, gap=10)
    return host, flow


def test_flow_layout_sizes(qapp):
    host, flow = _buttons(5)
    # レイアウト上の項目幅はスタイル次第 (macOS ではボタンの枠の外側の余白を除いた
    # 88px になる) なので、固定値ではなく項目の値から期待値を出す
    item_w = flow.itemAt(0).sizeHint().width()
    assert 0 < item_w <= 100
    assert flow.sizeHint().width() == 5 * item_w + 4 * 10                # 1 行に並べた幅
    assert flow.minimumSize().width() == flow.itemAt(0).minimumSize().width()  # 1 項目分
    one_row = flow.heightForWidth(5 * item_w + 4 * 10)
    two_rows = flow.heightForWidth(3 * item_w + 2 * 10 + 5)              # 3 個 + 2 個
    five_rows = flow.heightForWidth(item_w)
    assert one_row < two_rows < five_rows


def test_flow_layout_places_items_in_rows(qapp):
    host, flow = _buttons(5)
    flow.setGeometry(QtCore.QRect(0, 0, 320, flow.heightForWidth(320)))
    rows = sorted({flow.itemAt(i).geometry().y() for i in range(flow.count())})
    assert len(rows) == 2
    for i in range(flow.count()):
        assert flow.itemAt(i).geometry().right() < 320          # はみ出さない


def test_fit_to_screen_clamps_oversized_window(qapp):
    window = QtWidgets.QMainWindow()
    window.resize(9000, 9000)
    window.move(-500, -500)
    fit_to_screen(window)
    avail = qapp.primaryScreen().availableGeometry()
    assert window.width() <= avail.width()
    assert window.height() <= avail.height()
    assert window.x() >= avail.left() and window.y() >= avail.top()


@pytest.mark.skipif(os.environ.get("QT_QPA_PLATFORM") == "offscreen",
                    reason="元コードのメインウィンドウ (VTK) は実画面が必要")
def test_main_window_toolbar_wraps_and_still_works(qapp):
    from app.ui.main_window import MainWindow

    window = MainWindow()
    before = window.minimumSizeHint().width()
    controls = [window.show_fixed, window.show_moving, window.moving_opacity,
                window.clip_check, window.clip_axis, window.clip_slider]

    assert mac_window.make_view_toolbar_wrap(window)
    bar = window.clip_check.parentWidget().parentWidget()
    assert isinstance(bar.layout(), FlowLayout)
    assert all(bar.isAncestorOf(c) for c in controls)        # 部品は 1 つも失われない
    assert window.minimumSizeHint().width() < min(before, 1200)

    # 元コードのシグナル接続が生きている (断面チェックでスライダーが有効になる)
    assert not window.clip_slider.isEnabled()
    window.clip_check.setChecked(True)
    assert window.clip_slider.isEnabled()
    window.close()


def test_trim_labels_shortens_text_and_keeps_behaviour(qapp):
    from app.ui.main_window import MainWindow
    import mac_controls

    window = MainWindow()
    assert mac_controls.clarify_view_toolbar(window)
    assert mac_controls.trim_labels(window) > 10
    assert window.merge_panel.merge_btn.text() == "結合"
    assert window.mode_tabs.tabText(0) == "位置合わせ"
    assert window.viewer2d.tabs.tabText(0) == "Axial"
    labels = {w.text() for w in window.align_panel.findChildren(QtWidgets.QLabel)}
    assert {"移動", "回転", "X", "Roll"} <= labels

    # 説明文は、元コードが出し直そうとしても隠れたまま
    window.merge_panel.set_align_widgets_visible(False)
    window.merge_panel.set_align_widgets_visible(True)
    assert window.merge_panel.blend_hint.isHidden()
    assert not window.merge_panel.merge_btn.isHidden()
    assert window.viewer2d.hint.isHidden()

    # 視点のボタンは文字を変えても元の向きで動く
    front = next(b for b in window.findChildren(QtWidgets.QPushButton) if b.text() == "前")
    calls = []
    window.viewer3d.set_view = lambda name: calls.append(name)
    front.click()
    assert calls == ["前 (A)"]
    window.close()


def test_disabled_reason_uses_short_button_names():
    reason = mac_window.MacMainWindow._why_disabled(None, None, False, need_moving=False)
    assert "[Fixed]" in reason and "に設定]" not in reason


def test_export_target_moves_to_tooltips(qapp):
    from app.ui.main_window import MainWindow
    import mac_controls

    window = MainWindow()
    mac_controls.trim_labels(window)
    panel = window.merge_panel
    hint = panel.export_hint
    hint.setHidden(False)
    assert hint.isHidden()                     # どの出し方でも隠れたまま

    panel.set_export_enabled(True, "")
    panel.set_export_target_label("CT A")
    assert panel.export_btn.toolTip().startswith("書き出し対象: CT A\n")
    panel.set_export_target_label("CT B")      # 付け直しても 1 行だけ
    tip = panel.export_dicom_btn.toolTip()
    assert tip.startswith("書き出し対象: CT B\n") and "CT A" not in tip
    panel.set_export_enabled(True, "")         # 元コードがツールチップを書き直しても残る
    assert panel.export_btn.toolTip().startswith("書き出し対象: CT B")
    panel.set_export_target_label("")
    assert "書き出し対象" not in panel.export_btn.toolTip()
    window.close()
