"""workflow_steps.py: 手順タブ・右の道具パネル・左右の畳み込み。"""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "macos"))

if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") \
        and not os.environ.get("QT_QPA_PLATFORM"):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

import launcher  # noqa: E402

if "app.core.session" not in sys.modules:
    launcher.configure_paths(Path(tempfile.mkdtemp(prefix="head3Dv1-test-")))
os.environ["HEAD3DV1_NO_RESTORE"] = "1"

from PyQt5 import QtCore, QtWidgets  # noqa: E402

import workflow_steps as ws  # noqa: E402

SCOPE = "test-workflow-steps"


def entry(title="A", loaded=True, role=""):
    return SimpleNamespace(title=title, loaded=loaded, role=role,
                           detail=lambda: f"{title} の詳細")


def why(fixed, moving, busy, need_moving):
    """MainWindow._why_disabled と同じ形の、テスト用の理由。"""
    if busy:
        return "busy"
    if fixed is None:
        return "no fixed"
    if need_moving and moving is None:
        return "no moving"
    return ""


# -- 純粋な判定 ---------------------------------------------------------------
def test_step_reasons_before_anything_is_loaded():
    r = ws.step_reasons(False, None, None, False, why)
    assert r["load"] == ""
    assert r["segment"] == ws.NEED_LOADED
    assert r["align"] == "no fixed"
    assert r["merge"] == "no fixed"


def test_step_reasons_with_fixed_only_allows_export_but_not_align():
    fixed = entry("F", role="fixed")
    r = ws.step_reasons(True, fixed, None, False, why)
    assert r["segment"] == ""
    assert r["align"] == "no moving"
    assert r["merge"] == ""          # Fixed だけでも書き出せる


def test_step_reasons_with_both_roles():
    r = ws.step_reasons(True, entry("F"), entry("M"), False, why)
    assert all(reason == "" for reason in r.values())


def test_step_reasons_ignore_busy():
    calls = []

    def spy(fixed, moving, busy, need_moving):
        calls.append(busy)
        return ""

    ws.step_reasons(True, entry(), entry(), False, spy)
    assert calls and not any(calls)


def test_step_reasons_in_preview_mode_merge_follows_loaded_series():
    assert ws.step_reasons(True, None, None, True, why, entry())["merge"] == ""
    # 表示しているシリーズがなければ、書き出すものがない
    assert ws.step_reasons(True, None, None, True, why)["merge"] == ws.NEED_PREVIEW
    assert ws.step_reasons(False, None, None, True, why)["merge"] == ws.NEED_LOADED


def test_load_hint_walks_through_the_setup():
    assert "追加" in ws.load_hint(0, 0, None, None)
    assert "読み込" in ws.load_hint(2, 0, None, None)
    assert "Fixed" in ws.load_hint(2, 1, None, None)
    assert "Moving" in ws.load_hint(2, 2, entry(), None)
    assert "セグメント" in ws.load_hint(2, 2, entry(), entry())


def test_next_step_and_names():
    assert ws.STEP_KEYS == ("load", "segment", "align", "merge")
    assert [ws.next_step(k) for k in ws.STEP_KEYS] == ["segment", "align", "merge", None]
    assert ws.STEP_NAMES["merge"] == "結合・書出し"


@pytest.mark.parametrize("value, expected", [
    (True, True), (False, False), ("true", True), ("false", False), ("1", True),
    ("0", False), (None, False), (1, True)])
def test_settings_bool(value, expected):
    assert ws.settings_bool(value) is expected


def test_no_em_dash_in_ui_strings():
    text = (ROOT / "macos" / "workflow_steps.py").read_text(encoding="utf-8")
    assert "\u2014" not in text and "\u2015" not in text


# -- 画面 ---------------------------------------------------------------------
@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    QtCore.QSettings("head3Dv1", SCOPE).clear()


@pytest.fixture
def window(qapp, monkeypatch):
    monkeypatch.setenv("HEAD3DV1_SETTINGS_SCOPE", SCOPE)
    QtCore.QSettings("head3Dv1", SCOPE).clear()
    from mac_window import MacMainWindow
    from app.ui.main_window import MainWindow

    w = MainWindow()
    # 押せない理由は MacMainWindow と同じものを使う
    w._why_disabled = MacMainWindow._why_disabled
    yield w
    w.close()


needs_screen = pytest.mark.skipif(os.environ.get("QT_QPA_PLATFORM") == "offscreen",
                                  reason="元コードのメインウィンドウ (VTK) は実画面が必要")


@needs_screen
def test_install_rebuilds_the_right_side(window):
    steps = ws.install_workflow_steps(window)
    assert steps is not None
    # 手順タブは最上段
    assert window.centralWidget().layout().itemAt(0).widget() is steps.bar
    # 元コードのパネルは 1 つずつ手順のページに入っている
    for key, name in ws.STEP_PANELS.items():
        assert steps.pages[key].isAncestorOf(getattr(window, name))
    assert steps.pages["load"].isAncestorOf(steps.load_panel)
    assert window.mode_tabs.isHidden()
    # 最初は読込。使えない手順は薄い
    assert steps.current == "load"
    assert steps.stack.currentWidget() is steps.pages["load"]
    assert steps.buttons["align"].property("dimmed") is True
    assert "Fixed" in steps.buttons["align"].toolTip()


@needs_screen
def test_dimmed_step_is_not_selected_and_explains(window):
    steps = ws.install_workflow_steps(window)
    steps.buttons["align"].click()
    assert steps.current == "load"
    assert steps.buttons["load"].isChecked()
    assert "位置合わせ" in window.statusBar().currentMessage()
    # 読込にはいつでも戻れる
    steps.buttons["load"].click()
    assert steps.current == "load"


@needs_screen
def test_steps_follow_roles_and_drive_the_mode(window):
    from app.ui.series_panel import SeriesEntry

    steps = ws.install_workflow_steps(window)
    vol = SimpleNamespace(name="v")         # loaded 判定には volume があればよい
    fixed = SeriesEntry(title="F", volume=vol, role="fixed")
    moving = SeriesEntry(title="M", volume=vol, role="moving")
    window.series_panel.entries.extend([fixed, moving])
    steps.refresh()
    assert not any(b.property("dimmed") for b in steps.buttons.values())
    assert steps.load_panel.fixed_label.text() == "F"

    # プレビューを入れると元コードのモードが変わる (元コードの on_mode_changed 経由)
    window.series_panel.entries.clear()     # メッシュ作りを走らせない
    steps.preview_btn.click()
    assert window.preview_mode
    window.series_panel.entries.extend([fixed, moving])
    steps.refresh()
    # 位置合わせを選ぶとプレビューは切れる
    steps.buttons["align"].click()
    assert steps.current == "align" and not window.preview_mode
    assert not steps.preview_btn.isChecked()
    assert steps.stack.currentWidget() is steps.pages["align"]
    # 位置合わせ中にプレビューを入れると読込に移る
    window.series_panel.entries.clear()
    steps.preview_btn.click()
    assert window.preview_mode and steps.current == "load"


@needs_screen
def test_collapse_is_remembered(window, qapp):
    steps = ws.install_workflow_steps(window)
    window.show()
    qapp.processEvents()
    steps.set_left_collapsed(True)
    steps.set_right_collapsed(True)
    assert steps.left.isHidden() and steps.right.isHidden()
    assert not steps.open_left_btn.isHidden() and not steps.open_right_btn.isHidden()
    st = QtCore.QSettings("head3Dv1", SCOPE)
    assert ws.settings_bool(st.value(ws.SETTINGS_LEFT))
    # 手順を選ぶと右は開く
    steps.select("segment")
    assert not steps.right.isHidden() and steps.open_right_btn.isHidden()

    # 次に開いたときも左は畳んだまま
    from app.ui.main_window import MainWindow
    again = MainWindow()
    steps2 = ws.install_workflow_steps(again)
    assert steps2.left.isHidden() and not steps2.right.isHidden()
    again.close()


def test_install_refuses_unexpected_window(qapp):
    assert ws.install_workflow_steps(SimpleNamespace()) is None


@needs_screen
def test_undo_shortcut_works_while_align_is_hidden(window, qapp):
    """位置合わせの手順を出していない間は、窓のショートカットが元に戻すを受け持つ。"""
    steps = ws.install_workflow_steps(window)
    assert steps._undo_shortcuts
    assert all(sc.isEnabled() for sc in steps._undo_shortcuts)
    steps.current = "align"
    steps._show_step("align")
    # ボタンが見えている間はボタンのショートカットだけ (両方あると Qt はどちらも動かさない)
    assert not any(sc.isEnabled() for sc in steps._undo_shortcuts)
    steps.set_right_collapsed(True, save=False)
    assert all(sc.isEnabled() for sc in steps._undo_shortcuts)


@needs_screen
def test_preview_toggle_is_locked_while_busy(window):
    steps = ws.install_workflow_steps(window)
    steps._on_busy_changed(True)
    assert not steps.preview_btn.isEnabled()
    steps._on_busy_changed(False)
    assert steps.preview_btn.isEnabled()
