"""ボタンや見出しの文言を短くし、出し方を整える (元コードの部品はそのまま使う)。

画面の文字は最小限にする。説明はツールチップに回し、画面には出さない。
押したときの処理 (シグナル) には触れない。

シリーズ一覧の下
- 「読み込む」は未読込の行を選んでいるときだけ出す
- 役割のボタンは「Fixed」「Moving」。その役割になっている行では「✓ Fixed」に
  して押せなくする。元コードの案内文 (「[Fixed に設定] を押す」) は
  mac_window.MacMainWindow._why_disabled で新しい文言に合わせる
- 色見本は付けない。シリーズに表示色を選ぶと役割の既定の色とは違う色で描かれるので、
  役割の色を出すと 3D の色と食い違う。画面に出す色は「色」ボタンと一覧の色見本
  (そのシリーズが実際に描かれる色) だけにする。「色」は役割のボタンの下に置く
- 「選択解除」は役割がある行だけに出す。「削除」は赤い文字 (元のファイルは消えない)
- 一覧が空のあいだは「＋ 追加」を強調色にする

それ以外 (trim_labels)
- タブ・見出し・ボタンの括弧書きや補足を落とす (「結合を実行」は「結合」など)
- 画面に常に出ている説明文 (ブレンドの説明、「Fixed = グレー / Moving = 赤」、
  書出しの案内) は隠す
- 選択欄の項目は変えない (元コードが項目の文字をそのまま設定値として使うため)

元コードの作りが変わって部品が見つからなければ、その部分は飛ばす。
"""
from __future__ import annotations

import logging

from PyQt5 import QtWidgets

log = logging.getLogger("head3Dv1")

# 視点のボタン: 元の文字 -> (新しい文字, ツールチップ)。押したときの処理は元の文字で
# 結び付いている (lambda に名前を閉じ込めている) ので、文字を変えても動きは同じ
VIEW_BUTTONS = {
    "前 (A)": ("前", "正面から見る (A)"),
    "後 (P)": ("後", "背中の側から見る (P)"),
    "左 (L)": ("左", "患者の左側から見る (L)"),
    "右 (R)": ("右", "患者の右側から見る (R)"),
    "上 (S)": ("上", "頭の上から見る (S)"),
    "下 (I)": ("下", "足の側から見上げる (I)"),
    "全体表示": ("全体", "全体が収まるように戻す"),
}

# (パネルの属性名, 元の文字, 新しい文字)。属性名の無い見出しは文字で探す
LABELS = (
    ("segment_panel", "HU 閾値", "閾値"),
    # 単位は右のステップ幅 (「1 mm」「1°」) に出ているので見出しには付けない
    ("align_panel", "平行移動 (mm)", "移動"),
    ("align_panel", "回転 (度) \u2014 重心まわり", "回転"),
    ("align_panel", "X 方向", "X"),
    ("align_panel", "Y 方向", "Y"),
    ("align_panel", "Z 方向", "Z"),
    ("align_panel", "Roll (X)", "Roll"),
    ("align_panel", "Pitch (Y)", "Pitch"),
    ("align_panel", "Yaw (Z)", "Yaw"),
    ("viewer2d", "Moving の濃さ", "濃さ"),
)

# (パネルの属性名, 部品の属性名, 新しい文字)
TEXTS = (
    ("segment_panel", "largest_cc", "寝台・ノイズ除去"),
    # 元コードの案内が「[再セグメント] で反映」と書くので、その名前は残す
    ("segment_panel", "apply_btn", "再セグメント"),
    ("align_panel", "dice_btn", "Dice"),
    ("merge_panel", "merge_btn", "結合"),
    ("merge_panel", "export_btn", "STL 書出し"),
    ("merge_panel", "export_dicom_btn", "DICOM 書出し"),
)

# 隠す説明文 (パネルの属性名, 部品の属性名)
HIDDEN = (
    ("merge_panel", "blend_hint"),      # ブレンドの説明
    ("merge_panel", "export_hint"),     # 書出しの案内 (同じ文はボタンのツールチップにも出る)
    ("viewer2d", "hint"),               # 「Fixed = グレー / Moving = 赤」
)

MODE_TABS = ("位置合わせ", "プレビュー")
PLANE_TABS = ("Axial", "Coronal", "Sagittal")


def _set_flag(widget: QtWidgets.QWidget, name: str, value: bool):
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def _move_below_roles(layout: QtWidgets.QBoxLayout, widget: QtWidgets.QWidget,
                      role_button: QtWidgets.QWidget) -> bool:
    """widget を、role_button が入った横並び (Fixed / Moving の行) のすぐ下へ移す。"""
    original = layout.indexOf(widget)
    if original < 0:
        return False
    layout.removeWidget(widget)
    for i in range(layout.count()):
        row = layout.itemAt(i).layout()
        if row is not None and row.indexOf(role_button) >= 0:
            layout.insertWidget(i + 1, widget)
            return True
    layout.insertWidget(original, widget)    # 行が見つからなければ元の位置へ戻す
    return False


def keep_hidden(widget: QtWidgets.QWidget):
    """隠したままにする。元コードが Python から setVisible / show / setHidden で
    出し直しても出ない (C++ 側から直接出されることは元コードに無い)。"""
    widget.hide()
    widget.setVisible = lambda _visible=True: None
    widget.show = lambda: None
    widget.setHidden = lambda _hidden=True: None


EXPORT_TARGET = "書き出し対象: "


def show_export_target_in_tooltips(panel) -> bool:
    """プレビュー中に何を書き出すかを、書出しボタンのツールチップの 1 行目に出す。

    元コードは export_hint (画面の文字) に出していたが、それは隠したので代わりに使う。
    元コードは set_export_enabled でツールチップを書き直すので、その後にも付け直す。
    """
    names = ("set_export_target_label", "set_export_enabled", "export_btn", "export_dicom_btn")
    if not all(hasattr(panel, n) for n in names):
        return False
    state = {"title": ""}
    set_target, set_enabled = panel.set_export_target_label, panel.set_export_enabled

    def apply():
        for button in (panel.export_btn, panel.export_dicom_btn):
            lines = [line for line in button.toolTip().split("\n")
                     if not line.startswith(EXPORT_TARGET)]
            if state["title"]:
                lines.insert(0, EXPORT_TARGET + state["title"])
            button.setToolTip("\n".join(lines))

    def set_export_target_label(title: str):
        set_target(title)
        state["title"] = title
        apply()

    def set_export_enabled(enabled: bool, reason: str = ""):
        set_enabled(enabled, reason)
        apply()

    panel.set_export_target_label = set_export_target_label
    panel.set_export_enabled = set_export_enabled
    return True


# ---------------------------------------------------------------------------
def clarify_series_buttons(panel) -> bool:
    names = ("add_btn", "load_btn", "color_btn", "fixed_btn", "moving_btn",
             "clear_role_btn", "remove_btn")
    if not all(hasattr(panel, n) for n in names) or not hasattr(panel, "_refresh_buttons"):
        log.warning("シリーズ一覧のボタン構成が想定と異なるため、文言を変えません")
        return False

    panel.add_btn.setText("＋ 追加")
    panel.add_btn.setToolTip("DICOM フォルダを選んで、中のシリーズを一覧に並べる")
    panel.color_btn.setText("色")
    panel.fixed_btn.setToolTip("基準にする (位置合わせでは動かさない)")
    panel.moving_btn.setToolTip("動かす側にする (右の移動・回転で Fixed に重ねる)")
    panel.clear_role_btn.setText("選択解除")
    panel.clear_role_btn.setToolTip("Fixed / Moving の割り当てをやめる")
    panel.remove_btn.setText("削除")
    panel.remove_btn.setToolTip("一覧から外す (元の DICOM ファイルは消えない)")
    _set_flag(panel.remove_btn, "danger", True)

    _move_below_roles(panel.layout(), panel.color_btn, panel.fixed_btn)

    original = panel._refresh_buttons

    def refresh_buttons():
        original()
        entry = panel.current_entry()
        loaded = bool(entry is not None and entry.loaded)
        unloaded = entry is not None and not loaded and getattr(entry, "info", None) is not None
        panel.load_btn.setText("読み込む")
        panel.load_btn.setToolTip("一覧でダブルクリックしても読み込める")
        panel.load_btn.setVisible(unloaded)
        _set_flag(panel.load_btn, "primary", unloaded)
        role = getattr(entry, "role", "") if entry is not None else ""
        # その役割になっている行では「✓」を付けて押せなくする (押しても何も起きないため)
        for button, name, label in ((panel.fixed_btn, "fixed", "Fixed"),
                                    (panel.moving_btn, "moving", "Moving")):
            current = role == name
            button.setText(f"✓ {label}" if current else label)
            button.setEnabled(loaded and not current)
            _set_flag(button, "current", current)
        # プレビューモードでは元コードが役割のボタンを隠す (set_mode)。それに従う
        role_mode = not panel.fixed_btn.isHidden()
        panel.clear_role_btn.setVisible(role_mode and bool(role))
        _set_flag(panel.add_btn, "primary", not panel.entries)

    panel._refresh_buttons = refresh_buttons
    refresh_buttons()
    return True


def clarify_view_toolbar(window, hide_views: bool = False) -> bool:
    """視点のボタンを短くする。ビューキューブがあるとき (hide_views) は隠す。"""
    clip = getattr(window, "clip_check", None)
    if not isinstance(clip, QtWidgets.QWidget):
        return False
    # make_view_toolbar_wrap の後は clip_check の 2 つ上、前は 1 つ上がツールバー
    bar = clip.parentWidget()
    while bar is not None and not any(
            isinstance(b, QtWidgets.QPushButton) and b.text() in VIEW_BUTTONS
            for b in bar.findChildren(QtWidgets.QPushButton)):
        bar = bar.parentWidget()
    if bar is None:
        return False
    for b in bar.findChildren(QtWidgets.QPushButton):
        if b.text() in VIEW_BUTTONS:
            text, tip = VIEW_BUTTONS[b.text()]
            b.setText(text)
            b.setToolTip(tip)
            if hide_views:
                keep_hidden(b)
    for name, tip in (("show_fixed", "Fixed を表示する"),
                      ("show_moving", "Moving を表示する"),
                      ("moving_opacity", "Moving の透け具合"),
                      ("clip_check", "3D を断面で切って中を見る"),
                      ("clip_axis", "切る向き"),
                      ("clip_slider", "切る位置")):
        w = getattr(window, name, None)
        if isinstance(w, QtWidgets.QWidget):
            w.setToolTip(tip)
    return True


def trim_labels(window) -> int:
    """見出し・ボタンの補足を落とし、常に出ている説明文を隠す。変えた数を返す。"""
    count = 0
    for panel_name, old, new in LABELS:
        panel = getattr(window, panel_name, None)
        if not isinstance(panel, QtWidgets.QWidget):
            continue
        for label in panel.findChildren(QtWidgets.QLabel):
            if label.text() == old:
                label.setText(new)
                count += 1
    for panel_name, name, new in TEXTS:
        widget = getattr(getattr(window, panel_name, None), name, None)
        if isinstance(widget, QtWidgets.QAbstractButton):
            widget.setText(new)
            count += 1
    for panel_name, name in HIDDEN:
        widget = getattr(getattr(window, panel_name, None), name, None)
        if isinstance(widget, QtWidgets.QWidget):
            keep_hidden(widget)
            count += 1
    merge_panel = getattr(window, "merge_panel", None)
    if merge_panel is not None and show_export_target_in_tooltips(merge_panel):
        count += 1
    opt_box = getattr(getattr(window, "merge_panel", None), "opt_box", None)
    if isinstance(opt_box, QtWidgets.QGroupBox):
        opt_box.setTitle("詳細設定")
        count += 1
    for bar, texts in ((getattr(window, "mode_tabs", None), MODE_TABS),
                       (getattr(getattr(window, "viewer2d", None), "tabs", None), PLANE_TABS)):
        if isinstance(bar, QtWidgets.QTabWidget):
            bar = bar.tabBar()
        if isinstance(bar, QtWidgets.QTabBar) and bar.count() == len(texts):
            for i, text in enumerate(texts):
                bar.setTabText(i, text)
            count += 1
    return count


def clarify_nudge_buttons(window) -> int:
    panel = getattr(window, "align_panel", None)
    rows = getattr(panel, "rows", None)
    if not isinstance(rows, dict):
        return 0
    count = 0
    for key, row in rows.items():
        names = [w.text() for w in row.findChildren(QtWidgets.QLabel)]
        name = names[0] if names else key
        unit = "移動" if key.startswith("t") else "回転"
        for b in row.findChildren(QtWidgets.QPushButton):
            sign = {"−": "−", "＋": "＋", "-": "−", "+": "＋"}.get(b.text())
            if sign is None:
                continue
            b.setToolTip(f"Moving を {name} の {sign} 向きへ 1 ステップ{unit}する。\n"
                         f"押し続けると続けて動く。")
            count += 1
    return count
