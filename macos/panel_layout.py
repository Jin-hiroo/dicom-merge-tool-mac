"""元コードの道具のパネルを組み直す (部品・シグナルは元コードのまま、並べ方だけを変える)。

- シリーズ一覧の下: 役割のボタンの下に、色・選択解除・削除を 1 行で並べる。空の一覧では隠す
- セグメント: 閾値の数値を見出しの横に出し、スライダーは幅いっぱいにする
- 位置合わせ: 1 軸を「名前 [− 値 ＋]」の 1 行にし、ステップ幅は 1 回で選べる切替にする。
  重なり誤差はフッターではなく、動かすボタンのすぐ下に出す
- 結合・書出し: 「結合」と「書出し」に分ける。強調するボタンはいつも 1 つだけ
- 断面: 濃さのスライダーをタブの行の右に置き、画像の高さを広げる
- 下の帯: 進捗は処理中だけ、ステータスバーの右に出す
- 断面の重ね合わせの色を 3D と同じ Moving の表示色にする

元コードの作りが想定と違えば、その部分だけ元の並びのまま残す。
"""
from __future__ import annotations

import logging
import re
import weakref

import numpy as np
from PyQt5 import QtCore, QtGui, QtWidgets

from mac_style import TEXT_DISABLED, TEXT_MUTED, make_icon, repolish, set_flag

log = logging.getLogger("head3Dv1")

NUDGE_H = 30
AXIS_W = 46
DISCLAIMER = "診断用ではありません"
FALLBACK_TINT = (1.0, 0.23, 0.19)      # 表示色が灰色に近いとき (CT の濃淡と見分けがつかない)
MIN_CHROMA = 0.2
# 元コードがステータスバーの文に足す長い線。文の形ごとに見分け、名前やパスの中の線は残す
_STATUS_DASH_RE = re.compile(r"^(読込完了: .*|HU 閾値 -?\d+|結合完了: .*) \u2014 "
                             r"([\d.]+ (?:B|KB|MB|GB|TB)$|\[再セグメント\] |継ぎ目 )")
_SCAN_TITLE_RE = re.compile(r"\s*\u2014\s*(\d+ スライス / \d+x\d+)$")
_OVERLAP_RE = re.compile(r"平均\s*([\d.]+)\s*mm\s*/\s*RMS\s*([\d.]+)\s*mm\s*"
                         r"(?:\(重複点\s*([\d,]+)\s*/\s*被覆\s*(\d+)%\))?\s*(.*)")


# ---------------------------------------------------------------------------
# 小さな部品
# ---------------------------------------------------------------------------
def _label(text: str, name: str, wrap=False) -> QtWidgets.QLabel:
    label = QtWidgets.QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(wrap)
    return label


def take_all(layout: QtWidgets.QLayout):
    """layout を空にする (部品は残し、入れ子のレイアウトは外して捨てる)。"""
    while layout.count():
        item = layout.takeAt(0)
        if item.layout() is not None:
            take_all(item.layout())
            item.layout().deleteLater()


def need(owner, *names):
    """これから使う属性がそろっているか、並べ替えを始める前に確かめる (無ければ AttributeError)。

    途中で失敗すると、部品を外しただけの壊れた並びが残る。
    """
    for name in names:
        getattr(owner, name)


def _row(*widgets, spacing=8, stretch=None) -> QtWidgets.QHBoxLayout:
    row = QtWidgets.QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(spacing)
    for w in widgets:
        row.addWidget(w, 1 if w is stretch else 0)
    return row


def _let_shrink(combo: QtWidgets.QComboBox) -> QtWidgets.QComboBox:
    """いちばん長い選択肢の幅を求めず、狭いパネルでは縮める (選択肢の一覧は全部の幅で開く)。"""
    combo.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(6)
    combo.view().setMinimumWidth(combo.view().sizeHintForColumn(0) + 24)
    return combo


def _trash(p: QtGui.QPainter, color):
    pen = QtGui.QPen(color, 1.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
    p.setPen(pen)
    P = QtCore.QPointF
    p.drawLine(P(3, 4.5), P(13, 4.5))
    p.drawPolyline(QtGui.QPolygonF([P(6, 4.5), P(6, 2.8), P(10, 2.8), P(10, 4.5)]))
    p.drawPolyline(QtGui.QPolygonF([P(4.2, 4.5), P(4.9, 13.2), P(11.1, 13.2), P(11.8, 4.5)]))
    for x in (6.8, 9.2):
        p.drawLine(P(x, 7), P(x, 10.8))


class StepSegments(QtWidgets.QWidget):
    """選択欄 (combo) と同じ値を持つ、1 つながりの切替。値の持ち主は combo のまま。"""

    def __init__(self, combo: QtWidgets.QComboBox, name: str, parent=None):
        super().__init__(parent)
        self.combo = combo
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.group = QtWidgets.QButtonGroup(self)
        last = combo.count() - 1
        for i in range(combo.count()):
            button = QtWidgets.QToolButton()
            button.setText(f"{combo.itemData(i):g}")
            button.setCheckable(True)
            button.setProperty("segment", "left" if i == 0 else "right" if i == last else "mid")
            button.setToolTip(f"1 回に {combo.itemText(i)} ずつ動かす")
            button.setAccessibleName(f"{name} {combo.itemText(i)}")
            button.setFixedSize(36, 24)
            button.setProperty("arrowKeys", True)   # 矢印キーは Moving を動かさず、値を選ぶ
            button.installEventFilter(self)
            self.group.addButton(button, i)
            row.addWidget(button)
        self.group.buttonToggled.connect(self.rove)
        self.group.idClicked.connect(combo.setCurrentIndex)
        combo.currentIndexChanged.connect(self._follow)
        self._follow(combo.currentIndex())

    def _follow(self, index: int):
        button = self.group.button(index)
        if button is not None:
            button.setChecked(True)

    def rove(self, *_):
        """Tab では選ばれている値に止まり、そこから矢印キーで選ぶ。

        macOS の既定の設定では、Tab は StrongFocus の部品にしか止まらない。ただしそのままでは
        クリックでもフォーカスが移り、矢印キーで Moving を動かせなくなるので、マウスが乗って
        いる間は Tab だけにする。
        """
        for button in self.group.buttons():
            button.setFocusPolicy(QtCore.Qt.NoFocus if not button.isChecked()
                                  else QtCore.Qt.TabFocus if button.underMouse()
                                  else QtCore.Qt.StrongFocus)

    def eventFilter(self, obj, event):                         # noqa: N802
        # 終了時には部品が先に消えていることがある。PyQt は例外が漏れるとプロセスを止める
        try:
            if event.type() in (QtCore.QEvent.Enter, QtCore.QEvent.Leave):
                self.rove()
        except (AttributeError, RuntimeError):
            pass
        return False


class OverlapReadout(QtWidgets.QWidget):
    """重なり誤差の平均を大きく、ほかの数値を下に小さく出す。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        self.value = _label("", "overlapValue")
        # 長い文が来ても、パネルの幅を押し広げない
        self.value.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.value.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.detail = _label("", "infoText", wrap=True)
        for w in (_label("重なり誤差 (平均)", "sectionLabel"), self.value, self.detail):
            column.addWidget(w)
        self.set_text("")

    def set_text(self, text: str):
        value, detail = overlap_lines(text)
        self.value.setText(value)
        self.detail.setText(detail)
        set_flag(self.value, "unset", not text)


def overlap_lines(text: str) -> tuple[str, str]:
    """元コードの重なり誤差の 1 行を (大きく出す値, 補足) に分ける。"""
    text = text.strip()
    if not text:
        return "未計算", "Fixed と Moving を重ねると出ます。"
    match = _OVERLAP_RE.search(text)
    if match is None:
        head, dash, rest = text.partition(" \u2014 ")
        # 面の数値が無いまま Dice だけを計算したときは、その文だけが来る
        return (head, rest) if dash else ("未計算", text)
    mean, rms, points, cover, note = match.groups()
    detail = f"RMS {rms} mm"
    if points:
        detail += f"   重複点 {points}   被覆 {cover}%"
    return f"{mean} mm", f"{detail}\n{note}" if note else detail


# ---------------------------------------------------------------------------
# パネルごとの組み直し
# ---------------------------------------------------------------------------
def arrange_series(panel) -> None:
    need(panel, "entries", "load_btn", "color_btn", "clear_role_btn", "remove_btn",
         "_refresh_buttons")
    layout = panel.layout()
    roles = next(layout.itemAt(i).layout() for i in range(layout.count())
                 if layout.itemAt(i).layout() is not None
                 and layout.itemAt(i).layout().indexOf(panel.fixed_btn) >= 0)
    layout.setContentsMargins(0, 0, 0, 0)
    for button in (panel.fixed_btn, panel.moving_btn):
        roles.removeWidget(button)
    layout.removeItem(roles)
    roles.deleteLater()
    box = QtWidgets.QWidget()
    column = QtWidgets.QVBoxLayout(box)
    column.setContentsMargins(0, 4, 0, 0)
    column.setSpacing(8)
    for button in (panel.load_btn, panel.color_btn, panel.clear_role_btn, panel.remove_btn):
        layout.removeWidget(button)
    remove = panel.remove_btn
    remove.setAccessibleName(remove.text())
    remove.setText("")
    remove.setIcon(make_icon(16, _trash, ((TEXT_MUTED, QtGui.QIcon.Normal, QtGui.QIcon.Off),
                                          (TEXT_DISABLED, QtGui.QIcon.Disabled, QtGui.QIcon.Off))))
    remove.setIconSize(QtCore.QSize(16, 16))
    remove.setFixedWidth(36)
    column.addWidget(panel.load_btn)
    pair = _row(panel.fixed_btn, panel.moving_btn)
    pair.setStretch(0, 1)
    pair.setStretch(1, 1)
    column.addLayout(pair)
    column.addLayout(_row(panel.color_btn, panel.clear_role_btn, remove, stretch=panel.color_btn))
    layout.addWidget(box)
    panel.series_actions = box

    original = panel._refresh_buttons

    def refresh_buttons():
        original()
        box.setVisible(bool(panel.entries))
    panel._refresh_buttons = refresh_buttons
    refresh_buttons()


def arrange_segment(panel) -> None:
    need(panel, "preset", "spin", "slider", "largest_cc", "island_enable", "island_size", "apply_btn")
    labels = {w.text(): w for w in panel.findChildren(QtWidgets.QLabel)}
    preset, threshold = labels["プリセット"], labels["閾値"]
    threshold.setObjectName("sectionLabel")
    layout = panel.layout()
    take_all(layout)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(10)
    layout.addLayout(_row(preset, _let_shrink(panel.preset), stretch=panel.preset))
    layout.addSpacing(6)
    head = _row(threshold, panel.spin)
    head.insertStretch(1, 1)
    layout.addLayout(head)
    panel.spin.ensurePolished()         # 元の幅では、この見た目の余白だと「HU」が欠ける
    panel.spin.setFixedWidth(max(panel.spin.minimumWidth(), panel.spin.sizeHint().width()))
    layout.addWidget(panel.slider)
    layout.addSpacing(6)
    layout.addWidget(panel.largest_cc)
    # 最大値 (100 万ボクセル) の幅は求めない。狭いパネルでは縮める
    panel.island_size.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
    layout.addLayout(_row(panel.island_enable, panel.island_size, stretch=panel.island_size))
    layout.addSpacing(6)
    panel.apply_btn.setMinimumHeight(32)
    layout.addWidget(panel.apply_btn)


def _nudge_parts(row) -> tuple:
    """1 軸の行の (名前, −, 値, ＋)。"""
    name, = row.findChildren(QtWidgets.QLabel)
    minus, plus = row.findChildren(QtWidgets.QPushButton)
    return name, minus, row.value, plus


def _arrange_nudge(row, name_w: int) -> None:
    name, minus, value, plus = _nudge_parts(row)
    line = row.layout()
    take_all(line)
    line.setSpacing(1)
    name.setMinimumWidth(name_w)
    name.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
    for button, side in ((minus, "minus"), (plus, "plus")):
        button.setStyleSheet("")
        button.setProperty("nudge", side)
        button.setFixedSize(44, NUDGE_H)
    value.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
    value.setAlignment(QtCore.Qt.AlignCenter)
    value.setProperty("nudge", "value")
    value.setMinimumWidth(64)
    value.setMaximumWidth(16777215)
    value.setFixedHeight(NUDGE_H)
    line.addWidget(name)
    line.addWidget(minus)
    line.addWidget(value, 1)
    line.addWidget(plus)
    for w in (minus, value, plus):
        repolish(w)


def arrange_align(panel, progress=None) -> OverlapReadout:
    need(panel, "init_mode", "translate_step", "rotate_step", "undo_btn", "redo_btn", "reset_btn",
         "dice_btn", "metric_label", "clear_history", "_refresh_values")
    parts = {key: _nudge_parts(panel.rows[key]) for key in ("tx", "ty", "tz", "rx", "ry", "rz")}
    if progress is not None:
        need(progress, "set_metric", "metric")
    labels = {w.text(): w for w in panel.findChildren(QtWidgets.QLabel)}
    init, move, turn = labels["初期配置"], labels["移動"], labels["回転"]
    layout = panel.layout()
    take_all(layout)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    layout.addLayout(_row(init, _let_shrink(panel.init_mode), stretch=panel.init_mode))
    panel.step_segments = []
    order = [panel.init_mode]                   # Tab で移る順 (上から下へ)
    for title, text, combo, keys in ((move, "移動 mm", panel.translate_step, ("tx", "ty", "tz")),
                                     (turn, "回転 °", panel.rotate_step, ("rx", "ry", "rz"))):
        layout.addSpacing(10)
        title.setStyleSheet("")
        title.setObjectName("sectionLabel")
        title.setText(text)
        repolish(title)
        combo.hide()
        segments = StepSegments(combo, title.text())
        panel.step_segments.append(segments)
        head = _row(title, segments)
        head.insertStretch(1, 1)
        layout.addLayout(head)
        order += segments.group.buttons()
        for key in keys:
            order += parts[key][1:]
            _arrange_nudge(panel.rows[key], AXIS_W)
            layout.addWidget(panel.rows[key])
    layout.addSpacing(2)
    for button in (panel.undo_btn, panel.redo_btn, panel.reset_btn):
        button.setProperty("quiet", True)
        repolish(button)
    actions = _row(panel.undo_btn, panel.redo_btn, spacing=0)
    actions.addStretch(1)
    actions.addWidget(panel.reset_btn)
    layout.addLayout(actions)
    layout.addSpacing(10)
    readout = OverlapReadout()
    layout.addWidget(readout)
    layout.addSpacing(2)
    panel.dice_btn.setText("Dice 係数を計算")
    panel.dice_btn.setToolTip("重なった部分がどれだけ一致しているかを 0 から 1 で出す (数秒かかる)")
    layout.addWidget(panel.dice_btn)
    panel.metric_label.hide()          # 同じ値がすぐ上の数値欄にある
    clear_history = panel.clear_history

    def clear_and_refresh():
        # 元コードは結合の後に変換だけを 0 に戻し、数値欄には前の値が残る。そのまま次の値を
        # 入れると、残っていた値まで変換に戻ってしまう
        clear_history()
        panel._refresh_values()
    panel.clear_history = clear_and_refresh
    layout.addStretch(1)
    order += [panel.undo_btn, panel.redo_btn, panel.reset_btn, panel.dice_btn]
    for segments in panel.step_segments:        # setTabOrder は NoFocus の部品を飛ばす
        for button in segments.group.buttons():
            button.setFocusPolicy(QtCore.Qt.TabFocus)
    for before, after in zip(order, order[1:]):
        QtWidgets.QWidget.setTabOrder(before, after)
    for segments in panel.step_segments:
        segments.rove()
    panel.overlap = readout
    if progress is not None:
        original = progress.set_metric

        def set_metric(text: str):
            original(text)
            readout.set_text(text)
        progress.set_metric = set_metric
        readout.set_text(progress.metric.text())
    return readout


def arrange_merge(panel) -> None:
    need(panel, "grid_label", "blend_label", "blend", "blend_hint", "merge_btn", "export_btn",
         "export_dicom_btn", "export_hint", "opt_box", "opt_body", "set_align_widgets_visible",
         "set_merge_enabled", "set_grid_text")
    lines = [w for w in panel.findChildren(QtWidgets.QFrame, options=QtCore.Qt.FindDirectChildrenOnly)
             if type(w) is QtWidgets.QFrame]
    layout = panel.layout()
    take_all(layout)
    for line in lines:
        line.hide()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    panel.grid_label.setStyleSheet("")
    panel.grid_label.setObjectName("infoText")
    repolish(panel.grid_label)
    panel.merge_heading = _label("結合", "sectionLabel")
    for button in (panel.merge_btn, panel.export_btn, panel.export_dicom_btn):
        button.setStyleSheet("")
        button.setMinimumHeight(34)
    # 隠したままにする説明文も、行き場がなくならないよう入れておく
    layout.addWidget(panel.merge_heading)
    layout.addLayout(_row(panel.blend_label, _let_shrink(panel.blend), stretch=panel.blend))
    layout.addWidget(panel.blend_hint)
    layout.addWidget(panel.grid_label)
    layout.addWidget(panel.merge_btn)
    layout.addSpacing(14)
    layout.addWidget(_label("書出し", "sectionLabel"))
    layout.addWidget(panel.export_hint)
    row = _row(panel.export_btn, panel.export_dicom_btn)
    row.setStretch(0, 1)
    row.setStretch(1, 1)
    layout.addLayout(row)
    layout.addWidget(panel.opt_box)
    layout.addStretch(1)
    # 名前の無いチェックは行の左端から置く (名前の列の幅を足すと、狭いパネルで右が切れる)
    form = panel.opt_body.layout()
    for check in panel.opt_body.findChildren(QtWidgets.QCheckBox):
        row, _role = form.getWidgetPosition(check)
        label = form.labelForField(check)
        for w in (check, label):
            if w is not None:
                form.removeWidget(w)
        if label is not None:
            label.hide()
        form.setWidget(row, QtWidgets.QFormLayout.SpanningRole, check)

    original = panel.set_align_widgets_visible

    def set_align_widgets_visible(visible: bool):
        original(visible)
        panel.merge_heading.setVisible(visible)
    panel.set_align_widgets_visible = set_align_widgets_visible

    set_grid = panel.set_grid_text

    def set_grid_text(text: str):
        set_grid(text.replace("\u2014", "未計算"))
    panel.set_grid_text = set_grid_text
    set_grid_text(panel.grid_label.text())

    # 強調するのは次に押すボタンだけ: 結合できるなら結合、できなければ書出し
    set_merge = panel.set_merge_enabled

    def set_merge_enabled(enabled: bool, reason: str = ""):
        set_merge(enabled, reason)
        set_flag(panel.export_btn, "primary", not enabled)
    panel.set_merge_enabled = set_merge_enabled
    set_flag(panel.export_btn, "primary", not panel.merge_btn.isEnabled())


MERGE_STALE = "画面に出ているシリーズが、選んだ Fixed / Moving と違います。" \
    "表示を作り直すと結合できます。"
MERGE_UNLOADED = "Fixed か Moving のシリーズがまだ読み込まれていません。"


def install_merge_guard(window) -> None:
    """画面に出ている組が、選んだ Fixed / Moving と同じになるまで結合させない。

    元コードは役割だけを見て結合する。役割を変えた後に面の作り直しを取り消すと、画面には前の
    シリーズが残ったまま、見ていないシリーズが結合されてしまう。
    """
    panel, runner = window.merge_panel, window.runner
    need(window, "_meshes", "_pair", "_after_previews", "_update_actions", "on_merge",
         "rebuild_previews", "preview_mode", "_refresh_grid_label")
    need(panel, "merge_btn", "merge_requested", "set_merge_enabled")
    need(runner, "busy", "busy_changed")
    align, slices = window.align_panel, window.viewer2d
    need(align, "set_base")
    need(slices, "set_volumes", "_canvases", "_fixed", "_moving")
    viewers = [slices, *getattr(getattr(getattr(window, "view_bar", None), "layouts", None),
                                "quad", ())]
    # 最後まで描き終えた組 (3D・断面・初期配置がそろった組)。数 GB あるので弱い参照で覚える
    nothing = (lambda: None, lambda: None)
    drawn = list(nothing)

    def sources():
        return [window._meshes.get(role, {}).get("source") for role in ("fixed", "moving")]

    def forget_unless(volumes):
        """描き終えた組と違うもので断面や初期配置が変わったら、描き直すまで結合させない。"""
        if any(ref() is not v for ref, v in zip(drawn, volumes)):
            drawn[:] = nothing

    def problem() -> str:
        pair = window._pair()
        if None in pair:
            return ""                           # 理由は元コードが出す
        if any(getattr(e, "volume", None) is None for e in pair):
            return MERGE_UNLOADED
        same = all(ref() is e.volume and source is e.volume
                   for ref, source, e in zip(drawn, sources(), pair))
        return "" if same else MERGE_STALE

    notice = QtWidgets.QWidget()
    box = QtWidgets.QVBoxLayout(notice)
    box.setContentsMargins(0, 4, 0, 4)
    box.setSpacing(8)
    text = _label(MERGE_STALE, "mergeNotice", wrap=True)
    redraw = QtWidgets.QPushButton("表示を作り直す")
    redraw.setToolTip("選んだ Fixed と Moving で 3D と断面を作り直す")
    redraw.setMinimumHeight(34)
    redraw.setProperty("primary", True)
    box.addWidget(text)
    box.addWidget(redraw)
    notice.hide()
    at = panel.layout().indexOf(panel.merge_btn)
    panel.layout().insertWidget(max(at, 0), notice)
    panel.merge_notice, panel.redraw_btn = notice, redraw

    def refresh():
        ready = not window.preview_mode and not runner.busy
        reason = problem() if ready else ""
        if reason:
            panel.set_merge_enabled(False, reason)
        elif ready:
            window._refresh_grid_label()        # 止めている間に動かすと、別の組の大きさになっている
        stale = reason == MERGE_STALE
        notice.setVisible(stale)
        if stale:                               # 次に押すのは「表示を作り直す」
            set_flag(panel.export_btn, "primary", False)

    update, after, merge = window._update_actions, window._after_previews, window.on_merge
    set_volumes, set_base = slices.set_volumes, align.set_base

    def set_volumes_and_check(fixed, moving, *args, **kwargs):
        if not window.preview_mode:             # 位置合わせに戻ると、面の元がそのまま断面に出る
            forget_unless(sources())
        # 元コードは断面の計算に失敗すると前の絵を残すので、映すものが変わるなら先に消す
        if fixed is not slices._fixed or moving is not slices._moving:
            for viewer in viewers:
                for canvas in viewer._canvases.values():
                    canvas.set_image(None)
        set_volumes(fixed, moving, *args, **kwargs)

    def set_base_and_check(*args, **kwargs):
        forget_unless([getattr(e, "volume", None) for e in window._pair()])
        set_base(*args, **kwargs)

    def update_actions():
        update()
        refresh()

    def after_previews():
        after()
        if not window.preview_mode:
            # プレビューを作っている間に位置合わせへ戻ると、役割の面を作らずにここへ来る
            chosen = [getattr(e, "volume", None) for e in window._pair()]
            drawn[:] = [weakref.ref(v) for v in chosen] if None not in chosen and all(
                v is source for v, source in zip(chosen, sources())) else nothing
            window._update_actions()

    def on_merge():
        # ボタンの状態が古くても、押した時点の画面で決める
        if window.preview_mode or problem():
            window._update_actions()
            return
        merge()

    panel.merge_requested.disconnect(merge)
    panel.merge_requested.connect(on_merge)
    redraw.clicked.connect(lambda: window.rebuild_previews())
    # 作っている間は出さない (Fixed と Moving の面の間でも一度「違う」になる)
    runner.busy_changed.connect(lambda busy: notice.hide() if busy else None)
    window._update_actions, window._after_previews = update_actions, after_previews
    window.on_merge = on_merge
    slices.set_volumes, align.set_base = set_volumes_and_check, set_base_and_check
    window._update_actions()


def arrange_slices(viewer) -> None:
    """濃さのスライダーをタブの行の右へ移し、余白をなくす。"""
    need(viewer, "alpha_label", "alpha_slider", "_canvases")
    outer = viewer.layout()
    bottom = next(outer.itemAt(i).layout() for i in range(outer.count())
                  if outer.itemAt(i).layout() is not None)
    pages = [viewer.tabs.widget(i).layout() for i in range(viewer.tabs.count())]
    sliders = [page.itemAt(page.count() - 1).widget() for page in pages]
    if not all(isinstance(slider, QtWidgets.QSlider) for slider in sliders):
        raise LookupError("断面の位置のスライダーがありません")
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    viewer.setAttribute(QtCore.Qt.WA_StyledBackground, True)
    corner = QtWidgets.QWidget()
    row = QtWidgets.QHBoxLayout(corner)
    row.setContentsMargins(0, 0, 8, 0)
    row.setSpacing(6)
    for w in (viewer.alpha_label, viewer.alpha_slider):
        bottom.removeWidget(w)
        row.addWidget(w)
    viewer.alpha_slider.setFixedWidth(84)
    old = viewer.tabs.cornerWidget(QtCore.Qt.TopRightCorner)
    if old is not None:                         # 断面のみのときのレイアウトの切替 (view_bar.py)
        hidden = old.isHidden()
        row.addWidget(old)
        old.setVisible(not hidden)
    # Qt は角の部品を推奨の高さで下に揃える。タブの行と同じ高さにして縦の中心を合わせる
    row.addStrut(viewer.tabs.tabBar().sizeHint().height() - 2)
    viewer.tabs.setCornerWidget(corner, QtCore.Qt.TopRightCorner)
    corner.show()
    for page, slider in zip(pages, sliders):
        page.setContentsMargins(0, 0, 0, 0)
        page.removeWidget(slider)
        page.addLayout(_row(slider, stretch=slider))
        page.itemAt(page.count() - 1).layout().setContentsMargins(12, 0, 12, 6)
    for canvas in viewer._canvases.values():
        canvas.setStyleSheet("background:transparent; border:none;")
        # 貼った画像の大きさが最小の大きさにならないように (なると断面が広がる一方になる)
        canvas.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)
        canvas.setMinimumHeight(120)


# ---------------------------------------------------------------------------
# 断面の重ね合わせの色
# ---------------------------------------------------------------------------
def readable_tint(color) -> tuple:
    """重ね合わせに使う色。灰色に近い色は CT の濃淡と区別できないので赤にする。"""
    rgb = tuple(min(1.0, max(0.0, float(c))) for c in color[:3])
    return rgb if max(rgb) - min(rgb) >= MIN_CHROMA else FALLBACK_TINT


def tint_overlay(viewer, color_fn) -> None:
    """元コードの「赤く重ねる」を、color_fn() の色で重ねるものに替える。"""
    level = np.arange(256, dtype=np.float32)

    def overlay(rgb, gray, vals, mask):
        hit = mask & (vals >= viewer._threshold)
        if not np.any(hit):
            return
        a = float(viewer._overlay_alpha)
        g = gray[hit]
        rgb[hit] = np.stack([np.clip(level * (1 - a) + 255.0 * a * c, 0, 255)
                             .astype(np.uint8)[g] for c in color_fn()], axis=-1)
    viewer._overlay_red = overlay


def shown_entry(window, role: str):
    """いま面が出ている、その役割のシリーズ。

    役割を変えた後に作り直しを取り消すと、画面には前のシリーズが残る。役割ではなく、
    面の元のボリュームで探す。
    """
    source = window._meshes.get(role, {}).get("source")
    return next((e for e in window.series_panel.entries
                 if source is not None and e.volume is source), None)


def install_overlay_color(window) -> None:
    from app.ui.series_panel import ROLE_FIXED, ROLE_MOVING, color_for_key
    panel, viewer3d = window.series_panel, window.viewer3d
    layouts = getattr(getattr(window, "view_bar", None), "layouts", None)
    viewers = [window.viewer2d, *getattr(layouts, "quad", ())]
    if not all(callable(getattr(v, "_overlay_red", None)) for v in viewers):
        raise AttributeError("_overlay_red")
    need(window, "_meshes")
    need(window.viewer2d, "set_volumes")
    need(viewer3d, "has", "set_color")

    # 断面に渡されている Moving と、その色。面やシリーズが先に消えても、断面には前の画像が残る
    shown = {"entry": lambda: None, "color": FALLBACK_TINT}
    set_volumes = window.viewer2d.set_volumes

    def set_volumes_and_note(fixed, moving, *args, **kwargs):
        entry = shown_entry(window, ROLE_MOVING) if moving is not None else None
        # シリーズ (数 GB のボリューム) を掴み続けないよう、弱い参照で覚える。色は断面を隠している
        # 間にシリーズが消えても使えるよう、ここで控える
        shown.update(entry=weakref.ref(entry) if entry is not None else lambda: None,
                     color=FALLBACK_TINT)
        color()
        set_volumes(fixed, moving, *args, **kwargs)
    window.viewer2d.set_volumes = set_volumes_and_note

    def color():
        entry = shown["entry"]()
        if entry is not None:
            shown["color"] = readable_tint(color_for_key(entry, ROLE_MOVING))
        return shown["color"]

    def on_color(_row):
        color()
        # 元コードは役割のシリーズの色で 3D を塗る。出ているのが別のシリーズなら、その色に直す
        for role in (ROLE_FIXED, ROLE_MOVING):
            entry = shown_entry(window, role)
            if entry is not None and entry is not panel.by_role(role) and viewer3d.has(role):
                viewer3d.set_color(role, color_for_key(entry, role))
        for viewer in viewers:
            viewer.refresh()

    for viewer in viewers:
        tint_overlay(viewer, color)
    panel.color_changed.connect(on_color)       # 元コードがつないだ後なので、その処理の後に呼ばれる


# ---------------------------------------------------------------------------
# 下の帯
# ---------------------------------------------------------------------------
def tidy_scan_title(text: str) -> str:
    """元コードが付ける「説明 (長い線) 枚数」の、足された線だけを中点にする。"""
    return _SCAN_TITLE_RE.sub(r" · \1", str(text))


def tidy_series_titles(window) -> None:
    """走査したままのシリーズの名前から、元コードが足した長い線をなくす。

    読み込んだシリーズの名前は DICOM の説明そのもので、履歴の照合にも使うので変えない。
    """
    from app.core import session
    panel = window.series_panel
    need(panel, "add_entries")
    need(session, "_read_manifest")
    add, read = panel.add_entries, session._read_manifest

    def add_entries(entries):
        entries = list(entries)
        for entry in entries:
            info = entry.info
            if entry.volume is None and info is not None and entry.title == info.label():
                entry.title = tidy_scan_title(entry.title)
        add(entries)
    panel.add_entries = add_entries

    # 前の版で保存したセッションには線が残っている。読むところで直せば、復元するか尋ねる窓・
    # 進捗・一覧のどれにも出ない
    if not getattr(read, "tidied", False):
        def read_manifest(folder):
            data = read(folder)
            records = data.get("entries") if isinstance(data, dict) else None
            for rec in records if isinstance(records, list) else ():
                # 壊れた記録には触らない (元コードが復元のときに知らせる)
                if isinstance(rec, dict) and rec.get("kind") == "dicom" \
                        and not rec.get("was_loaded") and isinstance(rec.get("title"), str):
                    rec["title"] = tidy_scan_title(rec["title"])
            return data
        read_manifest.tidied = True
        session._read_manifest = read_manifest


def arrange_status(window, metric_elsewhere=True) -> None:
    """進捗の行をステータスバーに入れ、処理中だけ出す。"""
    progress, bar = window.progress, window.statusBar()
    need(progress, "bar", "label", "metric", "set_busy")
    need(window.runner, "busy")
    root = window.centralWidget().layout()
    at = root.indexOf(progress)
    if at < 0:
        raise LookupError("進捗の行がありません")
    line = root.itemAt(at - 1).widget() if at else None
    if type(line) is QtWidgets.QFrame:
        line.hide()                             # 進捗の行の上の区切り線
    root.removeWidget(progress)
    progress.layout().setContentsMargins(0, 0, 0, 0)
    progress.layout().setSpacing(10)
    progress.bar.setFixedSize(140, 4)
    progress.label.setStyleSheet("")
    if metric_elsewhere:
        progress.metric.hide()                  # 位置合わせのパネルに出る
    bar.setSizeGripEnabled(False)
    note = _label(DISCLAIMER, "disclaimer")
    note.setToolTip("研究・造形補助のためのツールです。臨床診断には使用しないでください。")
    bar.addPermanentWidget(progress)
    bar.addPermanentWidget(note)
    set_busy = progress.set_busy

    def set_busy_and_show(busy: bool):
        set_busy(busy)
        progress.setVisible(bool(busy) or not metric_elsewhere)
    progress.set_busy = set_busy_and_show
    progress.setVisible(bool(window.runner.busy) or not metric_elsewhere)

    show = bar.showMessage

    def show_message(text: str, timeout: int = 0):
        show(_STATUS_DASH_RE.sub(r"\1  \2", text), timeout)
    bar.showMessage = show_message
    window.mac_status_bar = bar                 # 参照を持たないと、替えた showMessage が消える
    if bar.currentMessage():
        # 診断用でないことは右にいつも出ているので、起動時の案内からは省く
        bar.showMessage(re.split(r"\s*\u2014\s*", bar.currentMessage())[0])


def install_panel_layout(window) -> dict:
    """できたものだけ組み直す。部分の名前 -> できたか を返す。"""
    layouts = getattr(getattr(window, "view_bar", None), "layouts", None)
    jobs = {
        "series": lambda: arrange_series(window.series_panel),
        "segment": lambda: arrange_segment(window.segment_panel),
        "align": lambda: arrange_align(window.align_panel, window.progress),
        "merge": lambda: arrange_merge(window.merge_panel),
        "merge_guard": lambda: install_merge_guard(window),
        "slices": lambda: [arrange_slices(v) for v in
                           (window.viewer2d, *getattr(layouts, "quad", ()))],
        "overlay": lambda: install_overlay_color(window),
        "titles": lambda: tidy_series_titles(window),
        "status": lambda: arrange_status(window, metric_elsewhere=done["align"]),
    }
    done = {}
    for name, job in jobs.items():
        try:
            job()
            done[name] = True
        except (AttributeError, KeyError, LookupError, StopIteration, TypeError, ValueError) as exc:
            log.warning("%s の並べ方を変えられません: %r", name, exc)
            done[name] = False
    return done
