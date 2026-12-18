"""テスト全体の後片付け。

閉じたメインウィンドウを Python のごみ集め (循環参照の回収) に任せると、
VTK の描画先がまだ残った状態で消されてプロセスごと落ちることがある
(どの時点で回収されるかは、それまでに作った物の量で変わる)。
そこで各テストの後に、閉じた (見えていない) 一番上のウィンドウを Qt の手順で消しておく。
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
    closed = [w for w in app.topLevelWidgets()
              if isinstance(w, QtWidgets.QMainWindow) and not w.isVisible()]
    for window in closed:
        window.deleteLater()
    if closed:
        QtWidgets.QApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
