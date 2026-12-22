"""Mac 版の見た目の仕上げ。元コードの DARK_QSS はそのまま使い、足りない所だけ補う。

Fusion スタイルにし、色の組を DARK_QSS に合わせ、スタイルシートを足す。チェックボックスなどの
印の画像は ~/Library/Caches/head3Dv1/theme/ に描く (書けなければ印なし)。
"""
from __future__ import annotations

import functools
import hashlib
import logging
import os
import re
import sys
import tempfile
import time
import types
from contextlib import suppress
from pathlib import Path

from PyQt5 import QtCore, QtGui, QtWidgets

log = logging.getLogger("head3Dv1")

# 色 (Fusion 360 の暗い外観に近い、青みの灰色 1 系統)
BG = "#2b3039"            # ウィンドウとパネルの地
HEADER = "#353b46"        # 見出しの帯
BAR = "#23272f"           # 手順タブの列
CARD = "#30353f"          # ポップアップメニュー
CARD_BORDER = "#393f4a"
BASE = "#22262d"          # 入力欄・一覧の中
ALT_BASE = "#272b33"
HOVER = "#343a45"
BUTTON = "#3a404b"
BUTTON_HOVER = "#454c58"
BUTTON_PRESSED = "#30353f"
BORDER = "#3f4551"
BORDER_STRONG = "#4f5765"
TEXT = "#dde2ea"
TEXT_MUTED = "#a0a8b6"
TEXT_DISABLED = "#687080"
SELECTION = "#2f5d8a"
ACCENT = "#3d7dbd"
ACCENT_HOVER = "#4a8bcc"
ACCENT_PRESSED = "#336ba3"

# 強調するボタン (元コードの公開属性名)
PRIMARY_BUTTONS = (("merge_panel", "merge_btn"), ("merge_panel", "export_btn"),
                   ("merge_panel", "export_dicom_btn"))

_MARKER = "/* head3Dv1 mac_style */"
THEME_PROPERTY = "head3Dv1Style"          # 当てたスタイルの名前を残す QApplication のプロパティ

UI_FONT_PX = 13
HEADER_PX = 28            # 見出しの帯の高さ
VIEW_BACKGROUND = ("#262a32", "#3b414c")   # 3D ビューの背景 (下, 上)
# macOS 以外で使う字 (無い字は飛ばす)。macOS は英字を SF、日本語をヒラギノで描く
FALLBACK_FAMILIES = ("Segoe UI", "Noto Sans JP", "Yu Gothic UI", "Meiryo UI")
JAPANESE_MAC = ("Hiragino Sans", "Hiragino Kaku Gothic ProN")

BASE_QSS = f"""
QWidget {{ background:{BG}; font-size:{UI_FONT_PX}px; }}

/* 枠は線で囲まず、上の太い枠線で描いた見出しの帯で区切る */
QGroupBox {{
    background:transparent; border:none; border-top:{HEADER_PX}px solid {HEADER};
    border-radius:0; margin-top:0; padding:8px 10px 10px 10px; font-weight:600; }}
QGroupBox::title {{
    subcontrol-origin:border; subcontrol-position:top left; left:10px; top:6px;
    padding:0; color:{TEXT_MUTED}; background:transparent; }}
QGroupBox QGroupBox {{
    border-top:1px solid {BORDER}; margin-top:22px; padding:6px 0 0 0; }}
QGroupBox QGroupBox::title {{ subcontrol-origin:margin; left:0; top:2px; }}
/* 手順タブの右のパネルに入れた枠。見出しはパネルの上の帯が出す */
QGroupBox[pane="true"] {{ border-top:none; padding:10px; }}
/* .QWidget は派生クラスを含まない、ただの入れ物の QWidget */
QGroupBox QLabel, QGroupBox QCheckBox, QGroupBox QRadioButton, QGroupBox QSlider,
QGroupBox .QWidget {{ background:transparent; }}

QPushButton {{
    background:{BUTTON}; border:1px solid {BORDER}; border-radius:6px;
    padding:3px 10px; }}
QPushButton:hover:enabled {{ background:{BUTTON_HOVER}; border-color:{BORDER_STRONG}; }}
QPushButton:disabled {{ background:transparent; border-color:{CARD_BORDER}; color:{TEXT_DISABLED}; }}

QComboBox, QSpinBox, QDoubleSpinBox {{
    background:{BASE}; border:1px solid {BORDER}; border-radius:6px; padding:2px 6px; }}
QListWidget {{
    background:{BASE}; border:1px solid {BORDER}; border-radius:8px; padding:3px;
    alternate-background-color:{ALT_BASE}; outline:0; }}
QListWidget::item {{ padding:3px 2px; }}
QListWidget::item:hover:!selected {{ background:{HOVER}; }}
QListWidget::item:selected {{ background:{SELECTION}; color:#ffffff; }}

QLineEdit {{ background:{BASE}; border:1px solid {BORDER}; border-radius:6px; padding:3px 6px; }}
QComboBox:hover, QAbstractSpinBox:hover, QLineEdit:hover {{ border-color:{BORDER_STRONG}; }}
QComboBox:focus, QAbstractSpinBox:focus, QLineEdit:focus {{ border-color:{ACCENT}; }}
QComboBox:disabled, QAbstractSpinBox:disabled, QLineEdit:disabled {{ color:{TEXT_DISABLED}; }}
QComboBox QAbstractItemView {{
    background:{BASE}; border:1px solid {BORDER_STRONG};
    selection-background-color:{SELECTION}; selection-color:#ffffff; outline:0; }}

/* :enabled を付けて、DARK_QSS の :hover:enabled より後で同じ強さにする */
QPushButton:pressed:enabled {{ background:{BUTTON_PRESSED}; }}
QPushButton[primary="true"]:enabled {{
    background:{ACCENT}; border-color:{ACCENT_HOVER}; color:#ffffff; }}
QPushButton[primary="true"]:hover:enabled {{ background:{ACCENT_HOVER}; }}
QPushButton[primary="true"]:pressed:enabled {{ background:{ACCENT_PRESSED}; }}

QPushButton[danger="true"] {{ color:#e88b8b; }}
QPushButton[danger="true"]:hover:enabled {{
    background:#3a2226; border-color:#6b3138; color:#ffb4b4; }}
QPushButton[danger="true"]:disabled {{ color:{TEXT_DISABLED}; }}

/* いまの役割を示すボタン (押せないが、選ばれている見た目にする) */
QPushButton[current="true"]:disabled {{
    background:#203044; border-color:{ACCENT}; color:{TEXT}; }}

QToolButton[segment] {{
    background:{BASE}; border:1px solid {BORDER_STRONG}; color:{TEXT_MUTED}; padding:3px 10px; }}
QToolButton[segment="left"] {{ border-top-left-radius:6px; border-bottom-left-radius:6px; }}
QToolButton[segment="right"] {{
    border-left:none; border-top-right-radius:6px; border-bottom-right-radius:6px; }}
QToolButton[segment]:hover:!checked {{ background:{HOVER}; color:{TEXT}; }}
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
QScrollBar::handle:hover {{ background:#5d6676; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; border:none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}

QSplitter::handle {{ background:{BAR}; }}
QSplitter::handle:hover {{ background:{BORDER_STRONG}; }}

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
    width:14px; height:14px; border:1px solid #5d6676; border-radius:4px; background:{BASE}; }}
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
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background:{BUTTON_HOVER}; }}
QAbstractSpinBox::up-button:pressed, QAbstractSpinBox::down-button:pressed {{ background:{BUTTON_PRESSED}; }}
QComboBox::drop-down {{
    subcontrol-origin:padding; subcontrol-position:center right; width:18px; border:none; }}

/* 手順タブの列と、パネルの見出しの帯 (workflow_steps.py) */
#stepBar {{ background:{BAR}; border-bottom:1px solid #1c2026; }}
#stepBar QLabel#stepArrow {{ background:transparent; color:{TEXT_DISABLED}; padding:0 2px; }}
#stepBar QToolButton {{
    background:transparent; color:{TEXT_MUTED}; border:none;
    border-bottom:2px solid transparent; border-radius:0; padding:8px 12px 7px 10px;
    font-weight:600; }}
#stepBar QToolButton:hover {{ color:{TEXT}; background:{HOVER}; }}
#stepBar QToolButton:checked {{ color:#ffffff; background:{BG}; border-bottom-color:{ACCENT}; }}
#stepBar QToolButton[dimmed="true"] {{ color:#5c6371; }}
#stepBar QToolButton[dimmed="true"]:hover {{ background:transparent; }}
#stepBar QToolButton#previewToggle {{ font-weight:normal; }}
#stepBar QToolButton#previewToggle:checked {{ background:#203044; border-bottom-color:{ACCENT}; }}
#stepBar QToolButton#paneOpen {{ padding:8px 8px 7px 8px; font-size:15px; }}
#paneHeader {{ background:{HEADER}; }}
#paneHeader QLabel#paneTitle {{ background:transparent; color:{TEXT_MUTED}; font-weight:600; }}
#paneHeader QToolButton {{
    background:transparent; color:{TEXT_MUTED}; border:none; border-radius:4px;
    padding:0 6px 2px 6px; font-size:15px; }}
#paneHeader QToolButton:hover {{ background:{BUTTON_HOVER}; color:#ffffff; }}
QLabel#sectionLabel {{
    color:{TEXT_MUTED}; font-weight:600; padding-bottom:2px; border-bottom:1px solid {BORDER}; }}
QLabel#stepHint, QLabel#loadDetail, QLabel#roleName {{ color:{TEXT_MUTED}; }}
QLabel#loadTitle {{ font-weight:600; }}
QLabel[unset="true"] {{ color:{TEXT_DISABLED}; }}
QPushButton#nextStep {{ padding:4px 14px; }}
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
ICONS = {"check": ("check", "#ffffff"), "check_dim": ("check", TEXT_DISABLED),
         "up": ("up", TEXT), "down": ("down", TEXT),
         "up_dim": ("up", TEXT_DISABLED), "down_dim": ("down", TEXT_DISABLED)}
ICON_SIZE = {"check": 14, "up": 8, "down": 8}


# ---------------------------------------------------------------------------
# 小さな絵 (ほかのモジュールでも使う)
# ---------------------------------------------------------------------------
def paint_on(device, scale: float, paint):
    """device (QImage / QPixmap) を透明にして、scale 倍の座標で paint(painter) で描く。"""
    device.fill(QtCore.Qt.transparent)
    painter = QtGui.QPainter(device)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.scale(scale, scale)
    paint(painter)
    painter.end()
    return device


def make_icon(size: int, paint, states) -> QtGui.QIcon:
    """paint(painter, QColor) で描いた size の絵の QIcon (Retina 用の 2 倍も)。

    states: [(色, QIcon.Mode, QIcon.State)]
    """
    icon = QtGui.QIcon()
    for color, mode, state in states:
        qcolor = QtGui.QColor(color)
        for scale in (1, 2):
            pixmap = paint_on(QtGui.QPixmap(size * scale, size * scale), scale,
                              lambda p, c=qcolor: paint(p, c))
            pixmap.setDevicePixelRatio(scale)
            icon.addPixmap(pixmap, mode, state)
    return icon


def _draw_icon(shape: str, color: str, scale: int) -> QtGui.QImage:
    def paint(painter):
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
    size = ICON_SIZE[shape] * scale
    return paint_on(QtGui.QImage(size, size, QtGui.QImage.Format_ARGB32), scale, paint)


def _stable(obj):
    """code の定数を、どの起動でも同じ形にする (入れ子の関数の repr の番地や、集合の順番を除く)。"""
    if isinstance(obj, types.CodeType):
        return obj.co_code, obj.co_names, _stable(obj.co_consts)
    if isinstance(obj, (tuple, frozenset)):
        items = tuple(_stable(c) for c in obj)
        return tuple(sorted(items, key=repr)) if isinstance(obj, frozenset) else items
    return obj


@functools.lru_cache(maxsize=1)
def icon_key() -> str:
    """印の絵が変わったときだけ変わる鍵。"""
    return hashlib.sha1(repr((ICONS, ICON_SIZE, _stable(_draw_icon.__code__)))
                        .encode()).hexdigest()[:12]


def _clean_icons(folder, stamp, pngs):
    """古い印と、前の版が鍵ごとに作った絵だけを消す。"""
    for old in folder.iterdir():
        with suppress(FileNotFoundError, PermissionError):  # 別の起動が削除中でも進める
            if old.name != stamp and re.fullmatch(r"\.icons-[0-9a-f]{12}", old.name):
                if old.is_file():
                    old.unlink()
            elif (re.fullmatch(r"[0-9a-f]{12}", old.name)
                  and not old.is_symlink() and not old.is_junction()
                  and (old / ".done").is_file()):
                for path in old.iterdir():
                    if (path.name in pngs or path.name == ".done") and path.is_file():
                        path.unlink(missing_ok=True)
                with suppress(OSError):             # ほかの物が残っていればそのまま
                    old.rmdir()


def _publish_icon(path, image=None):
    """同時に起動しても書きかけを見せない。印は空のファイル。"""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        if image is not None and not image.save(str(temp), "PNG"):
            raise OSError(f"{path} を書けません")
        for attempt in range(3):
            try:
                os.replace(temp, path)
                break
            except PermissionError:                 # Windows は同時に置き換えると一時的に拒む
                if attempt == 2:
                    raise
                time.sleep(0.01)
    finally:
        temp.unlink(missing_ok=True)


def write_icons(folder: Path) -> dict[str, str] | None:
    """印の画像 (Retina 用の @2x も) を folder に書き、名前 -> パスを返す。書けなければ None。

    前の起動と同じ絵が揃っていれば書かない (起動のたびに書くと遅い)。
    """
    folder, stamp = Path(folder), f".icons-{icon_key()}"
    pngs = {f"{name}{suffix}.png" for name in ICONS for suffix in ("", "@2x")}

    def ready():
        try:
            have = {e.name for e in os.scandir(folder) if e.is_file(follow_symlinks=False)}
        except FileNotFoundError:
            return False
        # 別の絵の版と同時に描くと印が 2 つ残り、絵が混ざっていることがある。そのときは描き直す
        stamps = {name for name in have if re.fullmatch(r"\.icons-[0-9a-f]{12}", name)}
        return stamps == {stamp} and have >= pngs

    try:
        if not ready():
            folder.mkdir(parents=True, exist_ok=True)
            # 揃っていない (混ざっている) 絵に印を残すと、古い印を消した後に揃って見える
            (folder / stamp).unlink(missing_ok=True)
            _clean_icons(folder, stamp, pngs)
            # 掃除の間に揃って見えても描き直す。別の版の印を消した後は、その版の絵が
            # 混ざっていても印だけでは分からない (描くのは小さな絵 12 枚で一瞬)
            for name, (shape, color) in ICONS.items():
                for scale, suffix in ((1, ""), (2, "@2x")):
                    path = folder / f"{name}{suffix}.png"
                    _publish_icon(path, _draw_icon(shape, color, scale))
            _publish_icon(folder / stamp)
    except OSError as exc:
        log.warning("チェックボックスなどの印を用意できませんでした: %s", exc)
        return None
    return {name: (folder / f"{name}.png").as_posix() for name in ICONS}


def extra_qss(icons: dict[str, str] | None) -> str:
    sheet = _MARKER + BASE_QSS
    if icons:
        icon_sheet = ICON_QSS
        for name, path in icons.items():
            icon_sheet = icon_sheet.replace("{" + name + "}", path)
        sheet += icon_sheet
    return sheet


def dark_palette() -> QtGui.QPalette:
    """スタイルシートで決めていない部品が使う色。DARK_QSS に合わせる。"""
    P = QtGui.QPalette
    pal = P()
    for role, color in {
            P.Window: BG, P.WindowText: TEXT, P.Base: BASE, P.AlternateBase: ALT_BASE,
            P.Text: TEXT, P.Button: BUTTON, P.ButtonText: TEXT, P.BrightText: "#ffffff",
            P.ToolTipBase: BUTTON, P.ToolTipText: TEXT, P.Highlight: SELECTION,
            P.HighlightedText: "#ffffff", P.Link: "#5b9bd5", P.PlaceholderText: "#6b7383",
            P.Light: "#3a3f4b", P.Midlight: "#2e333d", P.Mid: BORDER, P.Dark: "#101216",
            P.Shadow: "#000000"}.items():
        pal.setColor(role, QtGui.QColor(color))
    for role in (P.WindowText, P.Text, P.ButtonText):
        pal.setColor(P.Disabled, role, QtGui.QColor(TEXT_DISABLED))
    pal.setColor(P.Disabled, P.Highlight, QtGui.QColor(BORDER_STRONG))
    return pal


@functools.lru_cache(maxsize=1)
def _installed_families() -> frozenset:
    """入っている字の名前 (QApplication を作った後に呼ぶ)。"""
    return frozenset(QtGui.QFontDatabase().families())


def ui_font(base: QtGui.QFont) -> QtGui.QFont:
    """画面全体の字。なめらかに描く指定にし、macOS 以外では粗い字を避ける。"""
    font = QtGui.QFont(base)
    available = _installed_families()
    if sys.platform == "darwin":
        font.setFamilies([font.family()] + [f for f in JAPANESE_MAC if f in available])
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
    """Fusion スタイルと暗い色の組にし、スタイルシートを補う (ウィンドウを作る前に呼ぶ)。

    2 回呼んでも同じ結果になる。Fusion が無ければ何もしない。
    ``asset_dir`` は印の画像の置き場 (既定は ~/Library/Caches/head3Dv1/theme)。
    """
    style = QtWidgets.QStyleFactory.create("Fusion")
    if style is None:
        log.warning("Fusion スタイルが無いため、見た目の仕上げを省きます")
        return False
    app.setStyle(style)
    # シートがあると app.style() は包みになり名前が読めないので、ここに残す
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


def set_flag(widget: QtWidgets.QWidget, name: str, value) -> None:
    """動的プロパティを変え、変わったときだけスタイルシートを当て直す。"""
    if widget.property(name) != value:
        widget.setProperty(name, value)
        repolish(widget)


def repolish(widget: QtWidgets.QWidget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def rgb(color: str) -> tuple[float, float, float]:
    c = QtGui.QColor(color)
    return c.redF(), c.greenF(), c.blueF()


def hide_collapsed_frame(window: QtWidgets.QWidget) -> bool:
    """「書出しの詳細設定」を畳んでいる間は枠を消す (Qt 5 の QSS はチェック状態を見ない)。"""
    box = getattr(getattr(window, "merge_panel", None), "opt_box", None)
    if not isinstance(box, QtWidgets.QGroupBox) or not box.isCheckable():
        log.warning("書出しの詳細設定の枠が見つかりません")
        return False

    def sync(checked: bool):
        box.setProperty("collapsed", not checked)
        repolish(box)

    box.toggled.connect(sync)
    sync(box.isChecked())
    return True


def match_view_background(viewer3d) -> bool:
    """3D ビューの背景をパネルと同じ青みの灰色にする (ここでは描かない)。"""
    renderer = getattr(viewer3d, "renderer", None)
    if renderer is None or not hasattr(renderer, "SetBackground2"):
        log.warning("3D ビューの背景を変えられません")
        return False
    bottom, top = VIEW_BACKGROUND
    renderer.SetBackground(*rgb(bottom))
    renderer.SetBackground2(*rgb(top))
    renderer.GradientBackgroundOn()
    return True


def mark_primary_buttons(window: QtWidgets.QWidget) -> int:
    """作業の区切りになるボタンを強調色にする。見つかった数を返す。"""
    count = 0
    for panel_name, button_name in PRIMARY_BUTTONS:
        button = getattr(getattr(window, panel_name, None), button_name, None)
        if not isinstance(button, QtWidgets.QPushButton):
            log.warning("強調するボタン %s.%s が見つかりません", panel_name, button_name)
            continue
        button.setProperty("primary", True)
        repolish(button)
        count += 1
    return count
