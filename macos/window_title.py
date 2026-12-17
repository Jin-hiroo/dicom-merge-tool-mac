"""ウィンドウの題名に作業中の文書 (セッション) の名前を出し、未保存の印を付ける。

元コードの題名はアプリ名だけで、いま何のセッションを開いているのか、保存して
いない変更があるのかが分からなかった。macOS の書類を扱うアプリと同じように、

- 題名は「セッションの名前 - head3Dv1」。保存も復元もしていなければ「名称未設定」
- 変更すると setWindowModified(True) にする。macOS では閉じるボタンに点が付く
  (macOS 以外では題名の [*] の所に * が出る)
- セッションを保存したら印を消し、保存したフォルダの名前を題名にする

元コードには手を入れず、次の所に後から繋ぐ。

- 保存・復元の完了: 元コードは ``self._on_session_saved`` などを処理の開始時に
  名前で引くので、インスタンスの属性を包めば元の処理のあとに呼ばれる
- 利用者の操作: 位置合わせの変更 (transform_changed)、役割・色・削除、
  再セグメント。セッションの復元中に元コードが値を戻すときはこれらのシグナルが
  出ない作りなので、復元しただけで「変更あり」にはならない
"""
from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger("head3Dv1")

UNTITLED = "名称未設定"

# 包む元コードのメソッド (結果を受け取る処理)。どれも「変更あり」にする
CHANGING_CALLBACKS = ("_on_scan_done", "_on_load_done", "_on_merge_done")
# 繋ぐ元コードのシグナル (パネルの属性名, シグナル名)
CHANGING_SIGNALS = (
    ("align_panel", "transform_changed"),
    ("series_panel", "roles_changed"),
    ("series_panel", "remove_requested"),
    ("series_panel", "color_changed"),
    ("segment_panel", "apply_requested"),
)


def document_title(name: str | None, app_name: str) -> str:
    """題名の文字列。[*] は Qt が未保存の印に置き換える場所。"""
    return f"{name or UNTITLED}[*] - {app_name}"


def session_name(folder, autosave_dir=None) -> str:
    """セッションのフォルダから題名に出す名前を作る。自動保存なら名称未設定。"""
    if not folder:
        return ""
    path = Path(folder)
    if autosave_dir is not None:
        try:
            if path.resolve() == Path(autosave_dir).resolve():
                return ""
        except OSError:
            pass
    return path.name


class DocumentTitle:
    def __init__(self, window, app_name: str, autosave_dir=None):
        self.window = window
        self.app_name = app_name
        self.autosave_dir = autosave_dir
        self.name = ""
        self._restoring = None
        self._wrap_session()
        for name in CHANGING_CALLBACKS:
            self._wrap(name)
        for panel_name, signal_name in CHANGING_SIGNALS:
            signal = getattr(getattr(window, panel_name, None), signal_name, None)
            if signal is not None:
                signal.connect(self.mark_modified)
        self.update()

    # ------------------------------------------------------------------
    def update(self):
        self.window.setWindowTitle(document_title(self.name, self.app_name))

    def mark_modified(self, *_):
        self.window.setWindowModified(True)

    def set_document(self, name: str, modified: bool = False):
        self.name = name or ""
        self.update()
        self.window.setWindowModified(modified)

    # ------------------------------------------------------------------
    def _wrap(self, name: str):
        original = getattr(self.window, name, None)
        if original is None:
            log.warning("%s が見つからないため、変更の印をそこでは付けません", name)
            return

        def wrapped(result, *args, **kwargs):
            value = original(result, *args, **kwargs)
            if result:                   # None や空の結果は、何も変わっていない
                self.mark_modified()
            return value

        setattr(self.window, name, wrapped)

    def _wrap_session(self):
        window = self.window
        saved = getattr(window, "_on_session_saved", None)
        loaded = getattr(window, "_on_session_loaded", None)
        start = getattr(window, "_start_restore", None)
        if saved is None or loaded is None or start is None:
            log.warning("セッションの保存・復元の処理が見つからないため、題名を更新しません")
            return

        def on_saved(info, *args, **kwargs):
            value = saved(info, *args, **kwargs)
            if info:
                self.set_document(session_name(info.get("folder"), self.autosave_dir))
            return value

        def start_restore(folder, *args, **kwargs):
            self._restoring = folder
            return start(folder, *args, **kwargs)

        def on_loaded(data, *args, **kwargs):
            value = loaded(data, *args, **kwargs)
            if data:
                self.set_document(session_name(self._restoring, self.autosave_dir))
            self._restoring = None
            return value

        window._on_session_saved = on_saved
        window._start_restore = start_restore
        window._on_session_loaded = on_loaded


def install_document_title(window) -> DocumentTitle | None:
    try:
        from app import config
        from app.core import session
    except ImportError as exc:
        log.warning("元コードの設定が読めないため、題名を変えません: %s", exc)
        return None
    return DocumentTitle(window, config.APP_NAME, getattr(session, "AUTOSAVE_DIR", None))
