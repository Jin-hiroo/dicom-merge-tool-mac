"""テスト全体の準備と後片付け。

各テストの前に: macos/ を import できるようにし、元コードの書込先を一時フォルダへ向け
(app.core.session の import より前でないといけない)、ユーザーの設定・セッションに触れない。
"""
import gc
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
os.environ["HEAD3DV1_NO_RESTORE"] = "1"
# テストを何組かに分けて同時に動かすときは、組ごとに違う HEAD3DV1_TEST_PART を付ける
# (同じ設定を使うと、終わった組が動いている組の設定を消す)
PART = os.environ.get("HEAD3DV1_TEST_PART", "")
os.environ["HEAD3DV1_SETTINGS_SCOPE"] = SCOPE = "test-mac" + PART

import launcher  # noqa: E402

if "app.core.session" not in sys.modules:
    launcher.configure_paths(Path(tempfile.mkdtemp(prefix="head3Dv1-test-")))

# 元コードのメインウィンドウ (VTK) を使うテスト
needs_screen = pytest.mark.skipif(os.environ.get("QT_QPA_PLATFORM") == "offscreen",
                                  reason="元コードのメインウィンドウ (VTK) は実画面が必要")


@pytest.fixture(scope="session")
def qapp():
    from PyQt5 import QtCore, QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    QtCore.QSettings("head3Dv1", SCOPE).clear()


@pytest.fixture
def settings(qapp):
    from PyQt5 import QtCore
    s = QtCore.QSettings("head3Dv1", "test-mac-panel" + PART)
    s.clear()
    yield s
    s.clear()


@pytest.fixture(autouse=True)
def _delete_closed_windows():
    """閉じたメインウィンドウを Qt の手順で消す。

    ごみ集めに任せると VTK の描画先が残ったまま消されて落ちることがある。close() は
    使わない (元コードの closeEvent がもう戻ったテスト用の設定に書く)。処理中のスレッドと
    3D ビューの描画先だけを畳み、隠してから消す。親の無い部品の輪 (lambda の接続など) も
    ここで集める。Qt が全部品を回している最中 (setStyle など) に集まると消えた部品を触って落ちる。
    """
    yield
    try:
        from PyQt5 import QtCore, QtWidgets
    except ImportError:
        return
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    closed = [w for w in app.topLevelWidgets() if isinstance(w, QtWidgets.QMainWindow)]
    for window in closed:
        if window.isVisible():
            for owner, name in (("runner", "shutdown"), ("viewer3d", "close_viewer")):
                fn = getattr(getattr(window, owner, None), name, None)
                if fn is not None:
                    fn()
            window.hide()
        window.deleteLater()
    if closed:
        QtWidgets.QApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
    gc.collect()
