"""window_title.py: 題名のセッション名と、未保存の印。"""
import os
import sys
import tempfile
from pathlib import Path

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
os.environ["HEAD3DV1_SETTINGS_SCOPE"] = "test-window-title"   # 本物の設定に書かない

from PyQt5 import QtCore, QtWidgets  # noqa: E402

import window_title as wt  # noqa: E402


def test_document_title():
    assert wt.document_title("", "head3Dv1") == "名称未設定[*] - head3Dv1"
    assert wt.document_title("case01", "head3Dv1") == "case01[*] - head3Dv1"


def test_session_name(tmp_path):
    auto = tmp_path / "autosave"
    auto.mkdir()
    assert wt.session_name(tmp_path / "session_20261218_1030", auto) == "session_20261218_1030"
    assert wt.session_name(auto, auto) == ""          # 自動保存は名前にしない
    assert wt.session_name("", auto) == ""
    assert wt.session_name(None) == ""


class FakeWindow(QtWidgets.QWidget):
    """セッションまわりの元コードの形だけを持つ窓。"""

    def __init__(self):
        super().__init__()
        self.calls = []

    def _on_session_saved(self, info):
        self.calls.append(("saved", info))

    def _on_session_loaded(self, data):
        self.calls.append(("loaded", data))

    def _start_restore(self, folder):
        self.calls.append(("start", folder))
        self._on_session_loaded({"entries": [], "folder": folder})   # 元コードは処理の完了で呼ぶ

    def _on_scan_done(self, result):
        self.calls.append(("scan", result))

    def _on_load_done(self, volume):
        self.calls.append(("load", volume))

    def _on_merge_done(self, result):
        self.calls.append(("merge", result))


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_title_tracks_changes_and_saves(qapp, tmp_path):
    w = FakeWindow()
    title = wt.DocumentTitle(w, "head3Dv1", tmp_path / "autosave")
    assert w.windowTitle() == "名称未設定[*] - head3Dv1"
    assert not w.isWindowModified()

    w._on_scan_done([])                    # 何も見つからなかった: 変更なし
    assert not w.isWindowModified()
    w._on_scan_done(["series"])
    assert w.isWindowModified()
    assert ("scan", ["series"]) in w.calls  # 元の処理も呼ばれる

    w._on_session_saved({"folder": str(tmp_path / "case01")})
    assert not w.isWindowModified()
    assert w.windowTitle() == "case01[*] - head3Dv1"

    w._on_merge_done(None)                 # 中断: 変更なし
    assert not w.isWindowModified()
    title.mark_modified()
    assert w.isWindowModified()

    w._on_session_saved(None)              # 保存に失敗: 印は残る
    assert w.isWindowModified()


def test_restore_uses_folder_name_and_autosave_is_untitled(qapp, tmp_path):
    auto = tmp_path / "autosave"
    w = FakeWindow()
    wt.DocumentTitle(w, "head3Dv1", auto)
    w.setWindowModified(True)
    w._start_restore(str(tmp_path / "case02"))
    assert w.windowTitle() == "case02[*] - head3Dv1"
    assert not w.isWindowModified()
    w._start_restore(str(auto))
    assert w.windowTitle() == "名称未設定[*] - head3Dv1"


@pytest.mark.skipif(os.environ.get("QT_QPA_PLATFORM") == "offscreen",
                    reason="元コードのメインウィンドウ (VTK) は実画面が必要")
def test_user_actions_on_real_window_mark_modified(qapp):
    from app.ui.main_window import MainWindow

    window = MainWindow()
    title = wt.install_document_title(window)
    assert title is not None
    assert window.windowTitle().startswith("名称未設定")
    assert not window.isWindowModified()
    window.align_panel.reset()             # 利用者の操作 (transform_changed が出る)
    assert window.isWindowModified()

    window.setWindowModified(False)
    window._apply_settings(window._collect_settings() | {
        "merge": {**window._collect_settings()["merge"],
                  "smooth": int(window.merge_panel.smooth.value()) + 1}})
    assert not window.isWindowModified()   # 元コードが値を戻しただけ
    window.merge_panel.smooth.setValue(window.merge_panel.smooth.value() + 1)
    assert window.isWindowModified()       # 保存される設定を変えた
    window.close()


def test_restore_name_comes_from_the_finished_restore(qapp, tmp_path):
    """処理中に別のセッションを開こうとして断られても、名前は復元したものになる。"""
    w = FakeWindow()
    wt.DocumentTitle(w, "head3Dv1", tmp_path / "autosave")
    w._on_session_loaded({"entries": [], "folder": str(tmp_path / "caseA")})
    assert w.windowTitle() == "caseA[*] - head3Dv1"
