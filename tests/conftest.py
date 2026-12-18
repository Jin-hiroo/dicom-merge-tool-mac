"""テスト全体の後片付け。

閉じたメインウィンドウを Python のごみ集め (循環参照の回収) に任せると、
VTK の描画先がまだ残った状態で消されてプロセスごと落ちることがある
(どの時点で回収されるかは、それまでに作った物の量で変わる)。
そこで各テストの後に、一番上のウィンドウを (開いていれば描画先を畳んで隠してから) Qt の手順で消しておく。
"""
import pytest


@pytest.fixture(autouse=True)
def _delete_closed_windows():
    yield
    try:
        from PyQt5 import QtCore, QtWidgets
    except ImportError:
        return
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    # 表示したまま残ったウィンドウも片付ける (macOS では描画先の大きさを決めるために
    # テストでウィンドウを表示する。残ったままだと、後のテストで部品を消したときに落ちる)。
    # close() は使わない: 元コードの closeEvent が環境設定を書き、一時ファイルを掃除するが、
    # この時点ではテストの設定の切り替え (scope や monkeypatch) がもう戻っている。
    # 処理中のスレッドと 3D ビューの描画先だけを畳んで (closeEvent の最初の 2 つ)、隠してから消す
    closed = [w for w in app.topLevelWidgets() if isinstance(w, QtWidgets.QMainWindow)]
    for window in closed:
        if window.isVisible():
            # 処理中のスレッドを先に畳む (動いたまま部品ごと消すとプロセスが落ちる)
            shutdown = getattr(getattr(window, "runner", None), "shutdown", None)
            if shutdown is not None:
                shutdown()
            close_viewer = getattr(getattr(window, "viewer3d", None), "close_viewer", None)
            if close_viewer is not None:
                close_viewer()
            window.hide()                  # closeEvent は呼ばれない
        window.deleteLater()
    if closed:
        QtWidgets.QApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
