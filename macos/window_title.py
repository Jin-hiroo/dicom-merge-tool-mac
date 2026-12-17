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
- セッションに保存される設定 (元コードの _collect_settings が集めるもの) の
  入力欄の変更。元コードが _apply_settings で値を戻している間は印を付けない
- Mac 側で _collect_settings に足したもの (操作の履歴、名前付きビュー) の変更。
  それぞれが出す session_changed シグナルを watch() で繋ぐ。入力欄と同じく、
  セッションの復元中と保存の処理中は印を付けない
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
# session_changed シグナルを持つ Mac 側の機能 (ウィンドウの属性名)。題名より先に付くもの
SESSION_SOURCES = ("measure",)
# セッションに保存される設定の入力欄 (パネルの属性名, 入力欄の属性名)。
# 元コードの _collect_settings と同じものを並べる
SETTINGS_WIDGETS = (
    ("segment_panel", "preset"), ("segment_panel", "spin"),
    ("segment_panel", "largest_cc"), ("segment_panel", "island_enable"),
    ("segment_panel", "island_size"),
    ("align_panel", "init_mode"), ("align_panel", "translate_step"),
    ("align_panel", "rotate_step"),
    ("merge_panel", "blend"), ("merge_panel", "target_tris"),
    ("merge_panel", "smooth"), ("merge_panel", "fill_holes"),
    ("merge_panel", "high_quality"), ("merge_panel", "series_description"),
    ("merge_panel", "dicom_threshold"),
)


def _change_signal(widget):
    """入力欄の「値が変わった」シグナル。知らない種類なら None。"""
    from PyQt5 import QtWidgets
    if isinstance(widget, QtWidgets.QComboBox):
        return widget.currentIndexChanged
    if isinstance(widget, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox, QtWidgets.QSlider)):
        return widget.valueChanged
    if isinstance(widget, QtWidgets.QAbstractButton):
        return widget.toggled
    if isinstance(widget, QtWidgets.QLineEdit):
        return widget.textEdited
    return None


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
        # 元コードが設定を戻している間 (復元) と、セッションを保存している間は 1 以上
        self._applying = 0
        self.revision = 0                # 変更の印を付けるたびに増える
        self._save_revision = None       # 保存を始めた (中身を集めた) ときの revision
        self._wrap_session()
        self._wrap_start()
        self._wrap_apply_settings()
        for name in CHANGING_CALLBACKS:
            self._wrap(name)
        for panel_name, signal_name in CHANGING_SIGNALS:
            signal = getattr(getattr(window, panel_name, None), signal_name, None)
            if signal is not None:
                signal.connect(self._on_changing_signal)
        # 移動ハンドルのドラッグは、途中ではなく離して値が決まったときに 1 回だけ印を付ける
        # (取り消したドラッグで印が付かないように)
        gizmo = getattr(window, "move_gizmo", None)
        if gizmo is not None and hasattr(gizmo, "commit_listeners"):
            gizmo.commit_listeners.append(self.mark_modified)
        for panel_name, widget_name in SETTINGS_WIDGETS:
            widget = getattr(getattr(window, panel_name, None), widget_name, None)
            signal = _change_signal(widget) if widget is not None else None
            if signal is not None:
                signal.connect(self._on_setting_changed)
        # 先に付いた Mac 側の機能 (名前付きビュー)。後から付くもの (履歴) は自分で watch する
        for attr in SESSION_SOURCES:
            self.watch(getattr(getattr(window, attr, None), "session_changed", None))
        self.update()

    def watch(self, signal):
        """セッションに保存される Mac 側の値が変わったら出るシグナルを繋ぐ。

        入力欄の変更と同じ扱い (復元中と保存中は印を付けない)。
        """
        if signal is not None:
            signal.connect(self._on_setting_changed)

    # ------------------------------------------------------------------
    def update(self):
        self.window.setWindowTitle(document_title(self.name, self.app_name))

    def mark_modified(self, *_):
        self.revision += 1
        self.window.setWindowModified(True)

    def _on_changing_signal(self, *_):
        gizmo = getattr(self.window, "move_gizmo", None)
        if getattr(gizmo, "live_update", False):
            return                       # ドラッグ途中の値 (離したときに印を付ける)
        self.mark_modified()

    def _on_setting_changed(self, *_):
        if not self._applying:
            self.mark_modified()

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

    def _wrap_apply_settings(self):
        """設定を戻す処理 (復元) と集める処理 (保存) の間は、値が変わっても印にしない。"""
        for name in ("_apply_settings", "_collect_settings"):
            original = getattr(self.window, name, None)
            if original is None:
                continue
            setattr(self.window, name, self._quiet(original))

    def _quiet(self, original):
        def quiet(*args, **kwargs):
            self._applying += 1
            try:
                return original(*args, **kwargs)
            finally:
                self._applying -= 1
        return quiet

    def _wrap_start(self):
        """セッションの保存を始めたときの revision を覚える。

        元コードは保存の中身 (一覧と _collect_settings) を _start を呼ぶ前に集めるので、
        _start の時点の revision が保存される中身に当たる。保存の処理中に変えたものは
        保存されないので、完了したときに未保存の印を消さない。
        """
        original = getattr(self.window, "_start", None)
        if original is None:
            return

        def start(worker, *args, **kwargs):
            runner = getattr(self.window, "runner", None)
            # 処理中で断られる保存は、動いている保存の revision を上書きしない
            if type(worker).__name__ == "SaveSessionWorker" \
                    and not getattr(runner, "busy", False):
                self._save_revision = self.revision
            return original(worker, *args, **kwargs)

        self.window._start = start

    def _wrap_session(self):
        window = self.window
        saved = getattr(window, "_on_session_saved", None)
        loaded = getattr(window, "_on_session_loaded", None)
        if saved is None or loaded is None:
            log.warning("セッションの保存・復元の処理が見つからないため、題名を更新しません")
            return

        def on_saved(info, *args, **kwargs):
            # 元コードは保存の結果を知らせる窓を開く (その間に動くものは保存の一部)
            self._applying += 1
            try:
                value = saved(info, *args, **kwargs)
            finally:
                self._applying -= 1
            if info:
                # 保存の中身を集めた後に変えたものがあれば、未保存の印を残す
                started = self._save_revision
                changed_since = started is not None and self.revision != started
                self.set_document(session_name(info.get("folder"), self.autosave_dir),
                                  modified=changed_since)
            self._save_revision = None
            return value

        def on_loaded(data, *args, **kwargs):
            # 元コードは _apply_settings を呼んでから一覧を作り直す。その間の変更は印にしない
            self._applying += 1
            try:
                value = loaded(data, *args, **kwargs)
            finally:
                self._applying -= 1
            if data:
                # 名前は復元した処理の結果から取る (開始時に覚えると、処理中に別の
                # セッションを開こうとして断られたときに名前がずれる)
                self.set_document(session_name(data.get("folder"), self.autosave_dir))
            return value

        window._on_session_saved = on_saved
        window._on_session_loaded = on_loaded


def install_document_title(window) -> DocumentTitle | None:
    try:
        from app import config
        from app.core import session
    except ImportError as exc:
        log.warning("元コードの設定が読めないため、題名を変えません: %s", exc)
        return None
    return DocumentTitle(window, config.APP_NAME, getattr(session, "AUTOSAVE_DIR", None))
