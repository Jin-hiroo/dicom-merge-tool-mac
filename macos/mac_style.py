"""Mac 版の見た目の仕上げ。元コードの DARK_QSS はそのまま使い、足りない所だけ補う。

元コードの DARK_QSS は背景・ボタン・入力欄の色だけを決めていて、残りは
macOS 標準のスタイルが描く。標準のスタイルは明るい外観のままなので、暗い画面に
次のような白い部品が混ざっていた。

- シリーズ一覧の 1 行おきの行 (setAlternatingRowColors の色が白)
- 2D 断面のタブの枠、スクロールバー、数値欄の上下ボタン

Qt に付属の Fusion スタイルに替え、色の組 (QPalette) を DARK_QSS に合わせると、
スタイルシートで決めていない部品も暗い色で描かれる。Fusion はどの OS でも同じに
描くので、見た目を macOS 以外でも確かめられる。メニューバーとファイル選択の
ダイアログは引き続き macOS 標準のものが使われる。

そのうえで、スタイルシートに次を足す。

- スクロールバー、タブ、ツールチップ、ポップアップメニューを暗い配色に
- チェックボックスの枠と数値欄・選択欄の矢印 (Fusion のままでは暗い背景に埋もれる)。
  印の画像は起動時に描いて ~/Library/Caches/head3Dv1/theme/ に置く。
  書けなければ印なしで続ける (チェックの有無は塗りの色で分かる)
- 入力欄にフォーカスがあるときの枠の色、ボタンを押したときの色
- 作業の区切りになるボタン (結合を実行・書き出し) を強調色に
- 取り消しにくい操作のボタン (danger プロパティ) を赤い文字に、
  切替ボタン (segment プロパティ) を 1 つながりの見た目に
- 畳んだ「書出しの詳細設定」の空の枠を消す

さらに、古い業務アプリのように見えないよう全体を今風に整える。

- 文字はひと回り大きい 13px。macOS ではシステムの字 (英数字は San Francisco、
  日本語はヒラギノ角ゴ) をそのまま使い、なめらかに描くよう指定する。
  macOS 以外 (開発中の確認) では MS UI Gothic のような粗い字を避けて、
  Segoe UI / 游ゴシック UI などを使う
- 枠 (グループボックス) は線に見出しが食い込む昔の形をやめ、見出しを上に置いた
  角丸のカードにする。カードは背景より少し明るくし、中の文字の背景は透明にする
- ボタン・入力欄は角を丸め、余白を広げる。タブは下線で選択を示す
- スライダーのつまみは白い丸
"""
from __future__ import annotations

import functools
import logging
import sys
from pathlib import Path

from PyQt5 import QtCore, QtGui, QtWidgets

log = logging.getLogger("head3Dv1")

# 色 (DARK_QSS の色を少し整えたもの)
BG = "#121418"            # ウィンドウの地
CARD = "#1a1d23"          # 枠 (カード) の中
CARD_BORDER = "#252830"
BASE = "#15181d"          # 入力欄・一覧の中 (カードより一段沈める)
ALT_BASE = "#1e222a"
BUTTON = "#272b34"
BUTTON_HOVER = "#30353f"
BORDER = "#2a2e37"
BORDER_STRONG = "#383d48"
TEXT = "#d6dbe5"
TEXT_MUTED = "#9aa3b2"
TEXT_DISABLED = "#5b6272"
SELECTION = "#2f5d8a"
ACCENT = "#3d7dbd"
ACCENT_HOVER = "#4a8bcc"
ACCENT_PRESSED = "#336ba3"

# 強調するボタン (元コードの公開属性名)
PRIMARY_BUTTONS = (
    ("merge_panel", "merge_btn"),
    ("merge_panel", "export_btn"),
    ("merge_panel", "export_dicom_btn"),
)

_MARKER = "/* head3Dv1 mac_style */"
THEME_PROPERTY = "head3Dv1Style"          # 当てたスタイルの名前を残す QApplication のプロパティ

UI_FONT_PX = 13
# macOS 以外で使う字 (上から順に、無い字は飛ばす)。日本語は 2 つめ以降で描かれる
FALLBACK_FAMILIES = ("Segoe UI", "Noto Sans JP", "Yu Gothic UI", "Meiryo UI")
# macOS: 英字はシステムの字 (SF) のまま、日本語はヒラギノ角ゴシックで描く
JAPANESE_MAC = ("Hiragino Sans", "Hiragino Kaku Gothic ProN")

BASE_QSS = f"""
QWidget {{ background:{BG}; font-size:{UI_FONT_PX}px; }}

/* 枠は見出しを上に置いた角丸のカード */
QGroupBox {{
    background:{CARD}; border:1px solid {CARD_BORDER}; border-radius:10px;
    margin-top:20px; padding:4px 6px 6px 6px; }}
QGroupBox::title {{
    subcontrol-origin:margin; subcontrol-position:top left; left:4px; top:1px;
    padding:0; color:{TEXT_MUTED}; font-weight:600; background:transparent; }}
QGroupBox QGroupBox {{ background:transparent; margin-top:20px; }}
/* カードの中の文字や部品は、地の色で四角く塗らない。
   .QWidget は (派生クラスを含まない) ただの入れ物の QWidget だけに当たる */
QGroupBox QLabel, QGroupBox QCheckBox, QGroupBox QRadioButton, QGroupBox QSlider,
QGroupBox .QWidget {{ background:transparent; }}

QPushButton {{
    background:{BUTTON}; border:1px solid {BORDER}; border-radius:6px;
    padding:3px 10px; }}
QPushButton:hover:enabled {{ background:{BUTTON_HOVER}; border-color:{BORDER_STRONG}; }}
QPushButton:disabled {{ background:transparent; border-color:{CARD_BORDER}; color:{TEXT_DISABLED}; }}

QListWidget, QComboBox, QSpinBox, QDoubleSpinBox {{
    background:{BASE}; border:1px solid {BORDER}; border-radius:6px; padding:2px 6px; }}
QListWidget {{ border-radius:8px; padding:3px; }}
QListWidget {{ alternate-background-color:{ALT_BASE}; outline:0; }}
QListWidget::item {{ padding:3px 2px; }}
QListWidget::item:hover:!selected {{ background:#242832; }}
QListWidget::item:selected {{ background:{SELECTION}; color:#ffffff; }}

QLineEdit {{ background:{BASE}; border:1px solid {BORDER}; border-radius:6px; padding:3px 6px; }}
QComboBox:hover, QAbstractSpinBox:hover, QLineEdit:hover {{ border-color:{BORDER_STRONG}; }}
QComboBox:focus, QAbstractSpinBox:focus, QLineEdit:focus {{ border-color:{ACCENT}; }}
QComboBox:disabled, QAbstractSpinBox:disabled, QLineEdit:disabled {{ color:{TEXT_DISABLED}; }}
QComboBox QAbstractItemView {{
    background:{BASE}; border:1px solid {BORDER_STRONG};
    selection-background-color:{SELECTION}; selection-color:#ffffff; outline:0; }}

/* :enabled を付けて、DARK_QSS の :hover:enabled より後で同じ強さにする */
QPushButton:pressed:enabled {{ background:#1d2028; }}
QPushButton[primary="true"]:enabled {{
    background:{ACCENT}; border-color:{ACCENT_HOVER}; color:#ffffff; }}
QPushButton[primary="true"]:hover:enabled {{ background:{ACCENT_HOVER}; }}
QPushButton[primary="true"]:pressed:enabled {{ background:{ACCENT_PRESSED}; }}

QPushButton[danger="true"] {{ color:#e88b8b; }}
QPushButton[danger="true"]:hover:enabled {{
    background:#3a2226; border-color:#6b3138; color:#ffb4b4; }}
QPushButton[danger="true"]:disabled {{ color:{TEXT_DISABLED}; }}

/* いまの役割を示すボタン (押せないが、灰色ではなく選ばれている見た目にする) */
QPushButton[current="true"]:disabled {{
    background:#203044; border-color:{ACCENT}; color:{TEXT}; }}

QToolButton[segment] {{
    background:{BASE}; border:1px solid {BORDER_STRONG}; color:{TEXT_MUTED}; padding:3px 10px; }}
QToolButton[segment="left"] {{ border-top-left-radius:6px; border-bottom-left-radius:6px; }}
QToolButton[segment="right"] {{
    border-left:none; border-top-right-radius:6px; border-bottom-right-radius:6px; }}
QToolButton[segment]:hover:!checked {{ background:#242832; color:{TEXT}; }}
QToolButton[segment]:checked {{ background:{ACCENT}; border-color:{ACCENT}; color:#ffffff; }}

/* タブは箱にせず、選んだものに下線を引く */
QTabWidget::pane {{ border:1px solid {CARD_BORDER}; border-radius:8px; top:-1px; }}
QTabBar::tab {{
    background:transparent; color:{TEXT_MUTED}; border:none;
    border-bottom:2px solid transparent; padding:6px 14px; margin-right:2px; }}
QTabBar::tab:hover:!selected {{ color:{TEXT}; border-bottom-color:{BORDER_STRONG}; }}
QTabBar::tab:selected {{ background:transparent; color:#ffffff; border-bottom-color:{ACCENT}; }}

QSlider::groove:horizontal {{ height:4px; background:{BORDER_STRONG}; border-radius:2px; }}
QSlider::sub-page:horizontal {{ background:{ACCENT}; border-radius:2px; }}
QSlider::handle:horizontal {{
    background:#e8ecf2; width:14px; height:14px; margin:-5px 0; border-radius:7px; }}
QSlider::handle:horizontal:hover {{ background:#ffffff; }}
QSlider::sub-page:horizontal:disabled {{ background:{BORDER_STRONG}; }}
QSlider::handle:horizontal:disabled {{ background:{TEXT_DISABLED}; }}

QScrollBar:vertical {{ background:transparent; width:10px; margin:0; }}
QScrollBar:horizontal {{ background:transparent; height:10px; margin:0; }}
QScrollBar::handle {{ background:{BORDER_STRONG}; border-radius:3px; margin:2px; }}
QScrollBar::handle:vertical {{ min-height:28px; }}
QScrollBar::handle:horizontal {{ min-width:28px; }}
QScrollBar::handle:hover {{ background:#4a5262; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; border:none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}

QSplitter::handle {{ background:{BG}; }}
QSplitter::handle:hover {{ background:{BORDER}; }}

QToolTip {{ background:{BUTTON}; color:{TEXT}; border:1px solid {BORDER_STRONG}; padding:5px 7px; }}
QMenu {{ background:{CARD}; border:1px solid {BORDER_STRONG}; padding:4px; }}
QMenu::item {{ padding:5px 20px 5px 12px; background:transparent; border-radius:4px; }}
QMenu::item:selected {{ background:{SELECTION}; color:#ffffff; }}
QMenu::item:disabled {{ color:{TEXT_DISABLED}; }}
QMenu::separator {{ height:1px; background:{BORDER}; margin:4px 8px; }}

QStatusBar {{ color:{TEXT_MUTED}; }}

/* 畳んだ「書出しの詳細設定」が空の枠だけにならないように */
QGroupBox[collapsed="true"] {{
    border-color:transparent; background:transparent; padding:0; margin-top:18px; }}

QCheckBox {{ spacing:6px; }}
QCheckBox::indicator, QGroupBox::indicator {{
    width:14px; height:14px; border:1px solid #4a5262; border-radius:4px; background:{BASE}; }}
QCheckBox::indicator:hover, QGroupBox::indicator:hover {{ border-color:{ACCENT}; }}
QCheckBox::indicator:checked, QGroupBox::indicator:checked {{
    background:{ACCENT}; border-color:{ACCENT}; }}
QCheckBox::indicator:disabled, QGroupBox::indicator:disabled {{
    background:{BG}; border-color:{BORDER}; }}
QCheckBox::indicator:checked:disabled, QGroupBox::indicator:checked:disabled {{
    background:{BORDER_STRONG}; border-color:{BORDER_STRONG}; }}

QSpinBox, QDoubleSpinBox {{ padding-right:18px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
    subcontrol-origin:border; width:16px; background:{BUTTON};
    border:none; border-left:1px solid {BORDER}; }}
QAbstractSpinBox::up-button {{ subcontrol-position:top right; border-top-right-radius:5px; }}
QAbstractSpinBox::down-button {{
    subcontrol-position:bottom right; border-bottom-right-radius:5px;
    border-top:1px solid {BORDER}; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background:#2e3440; }}
QAbstractSpinBox::up-button:pressed, QAbstractSpinBox::down-button:pressed {{ background:#1d2028; }}
QComboBox::drop-down {{
    subcontrol-origin:padding; subcontrol-position:center right; width:18px; border:none; }}
"""

# 画像を使う部分。{名前} を画像のパスに置き換える (QSS の波括弧があるので format は使わない)
ICON_QSS = """
QCheckBox::indicator:checked, QGroupBox::indicator:checked { image:url("{check}"); }
QCheckBox::indicator:checked:disabled, QGroupBox::indicator:checked:disabled {
    image:url("{check_dim}"); }
QAbstractSpinBox::up-arrow { image:url("{up}"); width:8px; height:8px; }
QAbstractSpinBox::down-arrow { image:url("{down}"); width:8px; height:8px; }
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off { image:url("{up_dim}"); }
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {
    image:url("{down_dim}"); }
QComboBox::down-arrow { image:url("{down}"); width:8px; height:8px; }
QComboBox::down-arrow:disabled { image:url("{down_dim}"); }
"""

# 画像の名前 -> (描くもの, 色)
ICONS = {
    "check": ("check", "#ffffff"),
    "check_dim": ("check", TEXT_DISABLED),
    "up": ("up", TEXT),
    "down": ("down", TEXT),
    "up_dim": ("up", TEXT_DISABLED),
    "down_dim": ("down", TEXT_DISABLED),
}
ICON_SIZE = {"check": 14, "up": 8, "down": 8}


def _draw_icon(shape: str, color: str, scale: int) -> QtGui.QImage:
    size = ICON_SIZE[shape]
    image = QtGui.QImage(size * scale, size * scale, QtGui.QImage.Format_ARGB32)
    image.fill(QtCore.Qt.transparent)
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.scale(scale, scale)
    if shape == "check":
        pen = QtGui.QPen(QtGui.QColor(color), 1.8)
        pen.setCapStyle(QtCore.Qt.RoundCap)
        pen.setJoinStyle(QtCore.Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline(QtGui.QPolygonF([
            QtCore.QPointF(3.0, 6.8), QtCore.QPointF(5.4, 9.2), QtCore.QPointF(10.0, 3.8)]))
    else:
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor(color))
        top, bottom = (2.0, 6.0) if shape == "up" else (6.0, 2.0)
        painter.drawPolygon(QtGui.QPolygonF([
            QtCore.QPointF(0.5, bottom), QtCore.QPointF(7.5, bottom),
            QtCore.QPointF(4.0, top)]))
    painter.end()
    return image


def write_icons(folder: Path) -> dict[str, str] | None:
    """印の画像を folder に書く (Retina 用の @2x も)。書けなければ None。"""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        paths = {}
        for name, (shape, color) in ICONS.items():
            for scale, suffix in ((1, ""), (2, "@2x")):
                path = folder / f"{name}{suffix}.png"
                if not _draw_icon(shape, color, scale).save(str(path), "PNG"):
                    raise OSError(f"{path} を書けません")
            paths[name] = (folder / f"{name}.png").as_posix()
        return paths
    except OSError as exc:
        log.warning("チェックボックスなどの印を用意できませんでした: %s", exc)
        return None


def extra_qss(icons: dict[str, str] | None) -> str:
    sheet = _MARKER + BASE_QSS
    if icons:
        icon_sheet = ICON_QSS
        for name in icons:
            icon_sheet = icon_sheet.replace("{" + name + "}", icons[name])
        sheet += icon_sheet
    return sheet


def dark_palette() -> QtGui.QPalette:
    """スタイルシートで決めていない部品が使う色。DARK_QSS に合わせる。"""
    P = QtGui.QPalette
    pal = P()
    colors = {
        P.Window: BG, P.WindowText: TEXT, P.Base: BASE, P.AlternateBase: ALT_BASE,
        P.Text: TEXT, P.Button: BUTTON, P.ButtonText: TEXT, P.BrightText: "#ffffff",
        P.ToolTipBase: BUTTON, P.ToolTipText: TEXT, P.Highlight: SELECTION,
        P.HighlightedText: "#ffffff", P.Link: "#5b9bd5", P.PlaceholderText: "#6b7383",
        P.Light: "#3a3f4b", P.Midlight: "#2e333d", P.Mid: BORDER, P.Dark: "#101216",
        P.Shadow: "#000000",
    }
    for role, color in colors.items():
        pal.setColor(role, QtGui.QColor(color))
    for role in (P.WindowText, P.Text, P.ButtonText):
        pal.setColor(P.Disabled, role, QtGui.QColor(TEXT_DISABLED))
    pal.setColor(P.Disabled, P.Highlight, QtGui.QColor(BORDER_STRONG))
    return pal


@functools.lru_cache(maxsize=1)
def _installed_families() -> frozenset:
    """入っている字の名前 (調べるのは 1 回だけ。QApplication を作った後に呼ぶ)。"""
    return frozenset(QtGui.QFontDatabase().families())


def ui_font(base: QtGui.QFont) -> QtGui.QFont:
    """画面全体の字。なめらかに描く指定にし、macOS 以外では粗い字を避ける。

    大きさはスタイルシートの font-size (UI_FONT_PX) が決める。
    """
    font = QtGui.QFont(base)
    available = _installed_families()
    if sys.platform == "darwin":
        families = [font.family()] + [f for f in JAPANESE_MAC if f in available]
        font.setFamilies(families)
    else:
        families = [f for f in FALLBACK_FAMILIES if f in available]
        if families:
            font.setFamily(families[0])
            font.setFamilies(families)
    font.setStyleStrategy(QtGui.QFont.PreferAntialias)
    font.setHintingPreference(QtGui.QFont.PreferNoHinting)
    font.setPixelSize(UI_FONT_PX)
    return font


def apply_app_theme(app: QtWidgets.QApplication, asset_dir: Path | None = None) -> bool:
    """Fusion スタイルと暗い色の組にし、スタイルシートを補う。

    ウィンドウを作る前に呼ぶ。2 回呼んでも同じ結果になる。
    Fusion が無い場合は何もしない (元の見た目のまま動く)。
    ``asset_dir`` は印の画像の置き場 (既定は ~/Library/Caches/head3Dv1/theme)。
    """
    style = QtWidgets.QStyleFactory.create("Fusion")
    if style is None:
        log.warning("Fusion スタイルが無いため、見た目の仕上げを省きます")
        return False
    app.setStyle(style)
    # スタイルシートがあると app.style() は Qt 内部の包みになり名前が読めないので、
    # 何を当てたかをここに残す (セルフテストとテスト用)
    app.setProperty(THEME_PROPERTY, style.objectName())
    app.setPalette(dark_palette())
    app.setFont(ui_font(app.font()))
    sheet = app.styleSheet()
    if _MARKER not in sheet:
        if asset_dir is None:
            from appinfo import cache_dir
            asset_dir = cache_dir() / "theme"
        app.setStyleSheet(sheet + "\n" + extra_qss(write_icons(Path(asset_dir))))
    return True


def _repolish(widget: QtWidgets.QWidget):
    """動的プロパティを変えたあと、スタイルシートを当て直す。"""
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def hide_collapsed_frame(window: QtWidgets.QWidget) -> bool:
    """「書出しの詳細設定」を畳んでいる間は枠を消す。

    Qt 5 のスタイルシートはグループボックス自身のチェック状態を枠の描画に
    反映しないので、collapsed プロパティを切り替えて当て直す。
    """
    box = getattr(getattr(window, "merge_panel", None), "opt_box", None)
    if not isinstance(box, QtWidgets.QGroupBox) or not box.isCheckable():
        log.warning("書出しの詳細設定の枠が見つかりません")
        return False

    def sync(checked: bool):
        box.setProperty("collapsed", not checked)
        _repolish(box)

    box.toggled.connect(sync)
    sync(box.isChecked())
    return True


def mark_primary_buttons(window: QtWidgets.QWidget) -> int:
    """作業の区切りになるボタンを強調色にする。見つかった数を返す。

    元コードの作りが変わっていてボタンが見つからなければ、そのボタンは飛ばす。
    """
    count = 0
    for panel_name, button_name in PRIMARY_BUTTONS:
        button = getattr(getattr(window, panel_name, None), button_name, None)
        if not isinstance(button, QtWidgets.QPushButton):
            log.warning("強調するボタン %s.%s が見つかりません", panel_name, button_name)
            continue
        button.setProperty("primary", True)
        _repolish(button)
        count += 1
    return count
