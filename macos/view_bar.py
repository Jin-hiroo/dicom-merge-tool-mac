"""3D ビューの下の真ん中に浮かべる表示バーと、画面レイアウト (3D のみ / 3D + 断面 / 断面のみ / 4 分割)。

Fusion 360 の下のナビゲーションバーにならい、元コードの 3D ビューの上のツールバーを小さな
バーのアイコンにまとめて元の行は隠す: 全体表示、Fixed / Moving の目 (描かれている色)、Moving の
透過と断面 (元コードの部品を小窓へ付け替えるだけ)、表示スタイル、画面レイアウト。

バーは VTK のレイヤー 3 の小さなレンダラーに、QPainter で描いた絵を貼って描く。macOS では VTK の
ビューが独自の NSView なので、Qt の部品を重ねると透けないか隠れる (view_cube.py と同じ理由)。
小窓は Qt の Popup (独立したウィンドウ) なので普通に重なる。マウスは Qt のイベントフィルタで受け、
バーの上で押したときだけ受け取る (ほかは VTK にそのまま渡す)。

レイアウトは元コードの中央の縦の QSplitter (上: 3D、下: 2D) の出し方を変えて作る。3D の VTK
ビューは別の親へ移さない (macOS では描画先を作り直すことになり、描けなくなるおそれがある)。
4 分割の断面は Viewer2D をもう 3 つ作って並べ、元の viewer2d への呼び出しを同じように渡し、
4 分割の間だけ描く。選んだレイアウトは QSettings に残し、「表示」と Alt+1..4 でも切り替えられる。
"""
from __future__ import annotations

import logging
import math
import weakref

import numpy as np
import vtk
from PyQt5 import QtCore, QtGui, QtWidgets
from vtkmodules.util import numpy_support

from mac_style import ACCENT, BORDER_STRONG, CARD, TEXT, TEXT_DISABLED, TEXT_MUTED
from view_cube import MARGIN as CUBE_MARGIN, SIZE as CUBE_SIZE

log = logging.getLogger("head3Dv1")

# -- レイアウト -------------------------------------------------------------
LAYOUT_3D, LAYOUT_SPLIT, LAYOUT_SLICES, LAYOUT_QUAD = "3d", "split", "slices", "quad"
LAYOUTS = (                # (名前, メニューの文字, ショートカット)
    (LAYOUT_3D, "3D のみ", "Alt+1"),
    (LAYOUT_SPLIT, "3D + 断面", "Alt+2"),
    (LAYOUT_SLICES, "断面のみ", "Alt+3"),
    (LAYOUT_QUAD, "4 分割", "Alt+4"),
)
DEFAULT_LAYOUT = LAYOUT_SPLIT
SETTINGS_KEY = "view/layout"
QWIDGETSIZE_MAX = (1 << 24) - 1
SIDE_BY_SIDE = 700         # 中央の幅がこれ以上なら「3D + 断面」を左右に並べる (画像が大きく見える)
SIDE_BY_SIDE_RATIO = 0.5
SPLIT_RATIO = 0.6          # 3D + 断面のときの上 (3D) の割合 (元コードの 3:2)


def normalize_layout(value) -> str:
    """設定に残っていた値を、知っているレイアウトの名前にする。"""
    return value if value in [name for name, _, _ in LAYOUTS] else DEFAULT_LAYOUT


def layout_parts(layout: str) -> dict[str, bool]:
    """そのレイアウトで見せる部分。"""
    layout = normalize_layout(layout)
    return {"viewer3d": layout != LAYOUT_SLICES,
            "viewer2d": layout in (LAYOUT_SPLIT, LAYOUT_SLICES),
            "quad": layout == LAYOUT_QUAD}


# -- 表示スタイル -----------------------------------------------------------
STYLE_SURFACE, STYLE_WIREFRAME, STYLE_POINTS = "surface", "wireframe", "points"
STYLES = ((STYLE_SURFACE, "サーフェス"), (STYLE_WIREFRAME, "ワイヤーフレーム"), (STYLE_POINTS, "点"))
POINT_SIZE = 2.0

# -- バーの形 (論理ピクセル) -------------------------------------------------
ITEM = 28                  # アイコン 1 つの四角
PAD = 4                    # バーの内側の余白
SEP = 9                    # 区切りの幅
BAR_H = ITEM + 2 * PAD
RADIUS = 9
SHADOW = 6                 # 影の分だけ絵を大きくする
BOTTOM = 12                # 3D ビューの下からの距離
GAP = 8                    # ビューキューブとのすき間
SEPARATOR = "|"
ITEMS = ("fit", SEPARATOR, "fixed", "moving", "opacity", SEPARATOR,
         "section", "style", SEPARATOR, "layout")
POPUP_ITEMS = ("opacity", "section", "style", "layout")   # 押すと小窓やメニューが出る
TOOLTIPS = {
    "fit": "全体表示: 全体が収まるように合わせる",
    "fixed": "Fixed の表示 / 非表示",
    "moving": "Moving の表示 / 非表示",
    "opacity": "Moving の透過",
    "section": "断面: 3D を断面で切って中を見る",
    "style": "表示スタイル (サーフェス / ワイヤーフレーム / 点)",
    "layout": "画面レイアウト (3D のみ / 3D + 断面 / 断面のみ / 4 分割)",
}
BAR_BG = QtGui.QColor(38, 38, 40, 242)
BAR_BORDER = QtGui.QColor(62, 62, 66)
HOVER_BG = QtGui.QColor(255, 255, 255, 30)
PRESSED_BG = QtGui.QColor(0, 0, 0, 70)
ICON = "#d2d2d6"
SEPARATOR_COLOR = QtGui.QColor(255, 255, 255, 34)


def item_slots(items=ITEMS) -> list[tuple[str, int, int]]:
    """各項目の (名前, 左端, 幅)。バーの左端から測る。区切りは名前 SEPARATOR。"""
    slots, x = [], PAD
    for name in items:
        width = SEP if name == SEPARATOR else ITEM
        slots.append((name, x, width))
        x += width
    return slots


def bar_width(items=ITEMS) -> int:
    _name, x, width = item_slots(items)[-1]
    return x + width + PAD


def item_at(x: float, y: float, slots) -> str | None:
    """バーの中の座標 (左上が 0) にあるアイコンの名前。区切りや余白なら None。"""
    if not PAD <= y < PAD + ITEM:
        return None
    return next((name for name, left, width in slots
                 if name != SEPARATOR and left <= x < left + width), None)


def place_bar(view_w: int, view_h: int, bar_w: int, bar_h: int,
              avoid=None) -> tuple[int, int, int, int] | None:
    """3D ビュー (論理ピクセル、左上が 0) の中のバーの (x, y, 幅, 高さ)。

    下の真ん中に置き、avoid (ビューキューブやその下のボタンの四角。1 つか、その並び) に
    重なるなら左へずらす。それでも収まらない (とても狭い・低い) ときは None。
    """
    if bar_w + 2 * GAP > view_w or bar_h + BOTTOM + GAP > view_h:
        return None
    if avoid is None:
        rects = []
    elif len(avoid) == 4 and not isinstance(avoid[0], (tuple, list)):
        rects = [tuple(avoid)]
    else:
        rects = [tuple(r) for r in avoid if r is not None]
    x, y = (view_w - bar_w) // 2, view_h - BOTTOM - bar_h
    for _ in range(len(rects) + 1):     # 左へずらすだけなので、四角の数だけ回れば決まる
        hits = [r for r in rects
                if x < r[0] + r[2] and r[0] < x + bar_w and y < r[1] + r[3] and r[1] < y + bar_h]
        if not hits:
            return x, y, bar_w, bar_h
        x = int(math.floor(min(r[0] for r in hits))) - GAP - bar_w
        if x < GAP:
            return None
    return None


# -- VTK と Qt の共通の部品 (計測・移動ハンドルも使う) ---------------------------
def image_to_vtk(image: QtGui.QImage) -> vtk.vtkImageData:
    image = image.convertToFormat(QtGui.QImage.Format_RGBA8888)
    w, h = image.width(), image.height()
    ptr = image.constBits()
    ptr.setsize(image.bytesPerLine() * h)
    rows = np.frombuffer(ptr, np.uint8).reshape(h, image.bytesPerLine())
    rgba = rows[:, :w * 4].reshape(h, w, 4)[::-1].copy()     # VTK は下の行から
    data = vtk.vtkImageData()
    data.SetDimensions(w, h, 1)
    data.GetPointData().SetScalars(numpy_support.numpy_to_vtk(
        rgba.reshape(-1, 4), deep=True, array_type=vtk.VTK_UNSIGNED_CHAR))
    return data


def quad_polydata(x0=0.0, y0=0.0, x1=1.0, y1=1.0) -> vtk.vtkPolyData:
    """テクスチャを貼る四角 (テクスチャ座標は 0..1)。"""
    points = vtk.vtkPoints()
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        points.InsertNextPoint(x, y, 0)
    cells = vtk.vtkCellArray()
    cells.InsertNextCell(4, [0, 1, 2, 3])
    tcoords = vtk.vtkFloatArray()
    tcoords.SetNumberOfComponents(2)
    for t in ((0, 0), (1, 0), (1, 1), (0, 1)):
        tcoords.InsertNextTuple(t)
    poly = vtk.vtkPolyData()
    poly.SetPoints(points)
    poly.SetPolys(cells)
    poly.GetPointData().SetTCoords(tcoords)
    return poly


def textured_quad(texture=None, rect=(0.0, 0.0, 1.0, 1.0), normalized=False):
    """テクスチャを貼った 2D の四角 (アクタ, 形)。normalized ならビューポートの割合で置く。
    初めは隠しておく。"""
    poly = quad_polydata(*rect)
    mapper = vtk.vtkPolyDataMapper2D()
    mapper.SetInputData(poly)
    if normalized:
        coord = vtk.vtkCoordinate()
        coord.SetCoordinateSystemToNormalizedViewport()
        mapper.SetTransformCoordinate(coord)
    actor = vtk.vtkTexturedActor2D()
    actor.SetMapper(mapper)
    if texture is not None:
        actor.SetTexture(texture)
    actor.VisibilityOff()
    return actor, poly


def view_menu(window) -> QtWidgets.QMenu:
    """メニューバーの直下の「表示」(無ければ作る)。入れ子のメニューまで findChildren で
    探すと、作り直して消えたメニューの古い包みを拾い、macOS で落ちることがある。"""
    bar = window.menuBar()
    menu = next((a.menu() for a in bar.actions()
                 if a.menu() is not None and a.text().replace("&", "") == "表示"), None)
    return menu if menu is not None else bar.addMenu("表示")


def pixel_ratio(widget) -> float:
    """VTK の座標は実ピクセル (Retina では論理ピクセルの 2 倍)。"""
    try:
        return float(widget.devicePixelRatioF())
    except Exception:                                  # noqa: BLE001
        return 1.0


def vtk_matrix(m: vtk.vtkMatrix4x4) -> np.ndarray:
    return np.array(m.GetData(), float).reshape(4, 4)


def project_points(mat, size, viewport, points) -> np.ndarray:
    """3D の点 (N x 3) を、合成した投影行列 mat で表示座標 (N x 2、下が 0) に写す
    (vtkRenderer.WorldToDisplay と同じ式)。"""
    w, h = size
    vx0, vy0, vx1, vy1 = viewport
    pts = np.atleast_2d(np.asarray(points, float))
    hom = np.hstack([pts, np.ones((len(pts), 1))]) @ mat.T
    wcol = np.where(np.abs(hom[:, 3:4]) < 1e-12, 1e-12, hom[:, 3:4])
    ndc = hom[:, :2] / wcol
    return np.column_stack([(ndc[:, 0] + 1) / 2 * (vx1 - vx0) * w + vx0 * w,
                            (ndc[:, 1] + 1) / 2 * (vy1 - vy0) * h + vy0 * h])


# -- 絵 ---------------------------------------------------------------------
def _color(value) -> QtGui.QColor:
    if isinstance(value, (QtGui.QColor, str)):
        return QtGui.QColor(value)
    r, g, b = (max(0.0, min(1.0, float(c))) for c in value[:3])
    return QtGui.QColor.fromRgbF(r, g, b)


def _pen(color, width: float = 1.6) -> QtGui.QPen:
    return QtGui.QPen(_color(color), width, QtCore.Qt.SolidLine,
                      QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)


def _pt(x, y) -> QtCore.QPointF:
    return QtCore.QPointF(x, y)


def _cube_points(c: QtCore.QPointF, r: float):
    """斜め上から見た立方体の頂点 (上の面の 4 点、下の 3 点)。"""
    dx, dy = r * 0.87, r * 0.5
    top = [_pt(c.x(), c.y() - r), _pt(c.x() + dx, c.y() - dy), _pt(c.x(), c.y()),
           _pt(c.x() - dx, c.y() - dy)]
    bottom = [_pt(c.x() + dx, c.y() + dy), _pt(c.x(), c.y() + r), _pt(c.x() - dx, c.y() + dy)]
    return top, bottom


def draw_icon(p: QtGui.QPainter, name: str, box: QtCore.QRectF, color, state: dict):
    """box (正方形) の中にアイコンを描く。24 の格子で考えて box に合わせる。"""
    s = box.width() / 24.0
    p.save()
    p.translate(box.topLeft())
    p.scale(s, s)
    p.setPen(_pen(color, 1.7))
    p.setBrush(QtCore.Qt.NoBrush)
    if name == "fit":
        for sx, sy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
            cx, cy = 12 - sx * 8, 12 - sy * 8
            p.drawPolyline(QtGui.QPolygonF([_pt(cx, cy + sy * 5), _pt(cx, cy),
                                            _pt(cx + sx * 5, cy)]))
        p.drawRect(QtCore.QRectF(9, 9, 6, 6))
    elif name in ("fixed", "moving"):
        eye = QtGui.QPainterPath()
        eye.moveTo(2.5, 12)
        eye.quadTo(12, 2.5, 21.5, 12)
        eye.quadTo(12, 21.5, 2.5, 12)
        p.drawPath(eye)
        if state.get("checked", True):
            p.setBrush(_color(color))
            p.setPen(QtCore.Qt.NoPen)
            p.drawEllipse(_pt(12, 12), 3.3, 3.3)
        else:
            p.drawEllipse(_pt(12, 12), 3.0, 3.0)
            p.setPen(_pen(state.get("slash", color), 1.9))
            p.drawLine(_pt(4, 20), _pt(20, 4))
    elif name == "opacity":
        p.drawEllipse(_pt(12, 12), 8, 8)
        half = QtGui.QPainterPath()
        half.moveTo(12, 4)
        half.arcTo(QtCore.QRectF(4, 4, 16, 16), 90, 180)
        half.closeSubpath()
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_color(color))
        p.drawPath(half)
        p.setPen(_pen(color, 1.1))
        for y in (8.0, 12.0, 16.0):                 # 右半分は細い線で透けた感じに
            p.drawLine(_pt(13.5, y), _pt(12 + (64 - (y - 12) ** 2) ** 0.5 - 1.2, y))
    elif name == "section":
        top, bottom = _cube_points(_pt(12, 12.5), 8.5)
        p.setPen(_pen(color, 1.4))
        p.drawPolygon(QtGui.QPolygonF([top[0], top[1], bottom[0], bottom[1], bottom[2], top[3]]))
        fill = _color(color)
        fill.setAlpha(110)
        p.setBrush(fill)
        p.drawPolygon(QtGui.QPolygonF([_pt(3.0, 14.0), _pt(12.0, 9.0), _pt(21.0, 14.0),
                                       _pt(12.0, 19.0)]))
    elif name == "style":
        style = state.get("style", STYLE_SURFACE)
        top, bottom = _cube_points(_pt(12, 12.5), 8.5)
        if style == STYLE_POINTS:
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_color(color))
            for pt in top + bottom:
                p.drawEllipse(pt, 1.7, 1.7)
        else:
            faces = ([top[0], top[1], top[2], top[3]], [top[3], top[2], bottom[1], bottom[2]],
                     [top[2], top[1], bottom[0], bottom[1]])
            shades = (150, 90, 50) if style == STYLE_SURFACE else (0, 0, 0)
            for face, alpha in zip(faces, shades):
                fill = _color(color)
                fill.setAlpha(alpha)
                p.setBrush(fill if alpha else QtCore.Qt.NoBrush)
                p.setPen(_pen(color, 1.3 if style == STYLE_SURFACE else 1.1))
                p.drawPolygon(QtGui.QPolygonF(face))
    elif name == "layout":
        layout = state.get("layout", DEFAULT_LAYOUT)
        p.drawRoundedRect(QtCore.QRectF(3, 5, 18, 14), 2, 2)
        p.setPen(_pen(color, 1.3))
        lines = {LAYOUT_SPLIT: [(12, 5, 12, 19)],
                 LAYOUT_SLICES: [(9, 5, 9, 19), (15, 5, 15, 19)],
                 LAYOUT_QUAD: [(12, 5, 12, 19), (3, 12, 21, 12)]}.get(layout, [])
        for x0, y0, x1, y1 in lines:
            p.drawLine(_pt(x0, y0), _pt(x1, y1))
    p.restore()


_BACKGROUNDS: dict = {}            # (絵の大きさ, 項目) -> 影と地と区切りだけを描いた絵


def _background(w: float, h: float, ratio: float, items) -> QtGui.QImage:
    """影・地・区切り (状態で変わらない部分)。大きさごとに 1 回だけ描き、複製して使う。"""
    size = (max(1, round(w * ratio)), max(1, round(h * ratio)))
    image = _BACKGROUNDS.get((size, items))
    if image is None:
        image = QtGui.QImage(size[0], size[1], QtGui.QImage.Format_RGBA8888)
        image.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(image)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.scale(image.width() / w, image.height() / h)
        bar = QtCore.QRectF(SHADOW, SHADOW, w - 2 * SHADOW, h - 2 * SHADOW)
        p.setPen(QtCore.Qt.NoPen)
        for i in range(SHADOW, 0, -1):                 # ぼかした影 (少し下にずらす)
            p.setBrush(QtGui.QColor(0, 0, 0, int(36 / (i + 1))))
            p.drawRoundedRect(bar.adjusted(-i, -i + 2, i, i + 2), RADIUS + i, RADIUS + i)
        p.setBrush(BAR_BG)
        p.setPen(QtGui.QPen(BAR_BORDER, 1.0))
        p.drawRoundedRect(bar.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)
        p.setPen(QtGui.QPen(SEPARATOR_COLOR, 1.0))
        for name, left, width in item_slots(items):
            if name == SEPARATOR:
                mid = SHADOW + left + width / 2.0
                p.drawLine(_pt(mid, SHADOW + PAD + 5), _pt(mid, SHADOW + PAD + ITEM - 5))
        p.end()
        _BACKGROUNDS[(size, items)] = image
    return image.copy()


def paint_bar(states: dict, ratio: float = 1.0, hover: str | None = None,
              pressed: str | None = None, items=ITEMS) -> QtGui.QImage:
    """バーの絵 (影の分の余白 SHADOW を含む)。ratio は Retina の倍率。

    states: 項目名 -> {"enabled", "checked", "active", "color", ...}
    """
    w, h = bar_width(items) + 2 * SHADOW, BAR_H + 2 * SHADOW
    image = _background(w, h, ratio, tuple(items))
    p = QtGui.QPainter(image)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.scale(image.width() / w, image.height() / h)
    for name, left, width in item_slots(items):
        if name == SEPARATOR:
            continue
        state = states.get(name, {})
        enabled = state.get("enabled", True)
        rect = QtCore.QRectF(SHADOW + left, SHADOW + PAD, width, ITEM)
        back = None
        if state.get("active") and enabled:
            back = QtGui.QColor(ACCENT)
            back.setAlpha(60 if name != pressed else 90)
        elif enabled and name in (pressed, hover):
            back = PRESSED_BG if name == pressed else HOVER_BG
        if back is not None:
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(back)
            p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 6, 6)
        if not enabled:
            color = TEXT_DISABLED
        elif state.get("active"):
            color = "#ffffff"
        elif not state.get("checked", True):
            color = TEXT_MUTED                     # 隠しているシリーズの目は色を落とす
        else:
            color = state.get("color", ICON)
        draw_icon(p, name, rect.adjusted(4, 4, -4, -4), color, {"slash": color, **state})
        if name in POPUP_ITEMS:                    # 小窓が出る項目の右下の小さな三角
            x, y = rect.right() - 4.0, rect.bottom() - 4.0
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_color(TEXT_MUTED if enabled else TEXT_DISABLED))
            p.drawPolygon(QtGui.QPolygonF([_pt(x - 3.0, y), _pt(x, y), _pt(x, y - 3.0)]))
    p.end()
    return image


def icon_pixmap(name: str, state: dict, size: int = 18, color: str = ICON) -> QtGui.QPixmap:
    """Qt のボタンに付けるアイコン (断面のみのときに 2D の上に出す切替ボタン用)。"""
    ratio = 2.0
    pix = QtGui.QPixmap(round(size * ratio), round(size * ratio))
    pix.setDevicePixelRatio(ratio)
    pix.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pix)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    draw_icon(p, name, QtCore.QRectF(0, 0, size, size), color, state)
    p.end()
    return pix


# -- 小窓 -------------------------------------------------------------------
class Popover(QtWidgets.QFrame):
    """バーの上に出す小さな窓。外を押すと閉じる (Qt の Popup)。"""

    def __init__(self, parent: QtWidgets.QWidget, widgets=()):
        super().__init__(parent, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setObjectName("viewBarPopover")
        self.setStyleSheet(
            "#viewBarPopover > QWidget, #viewBarPopover QLabel, #viewBarPopover QCheckBox,"
            " #viewBarPopover QSlider { background:transparent; }")
        self.body = QtWidgets.QHBoxLayout(self)
        self.body.setContentsMargins(12, 9, 12, 9)
        self.body.setSpacing(8)
        for widget in widgets:
            self.body.addWidget(widget)

    def paintEvent(self, event):                        # noqa: N802
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(QtGui.QPen(QtGui.QColor(BORDER_STRONG), 1.0))
        p.setBrush(QtGui.QColor(CARD))
        p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        p.end()

    def show_above(self, anchor: QtCore.QPoint):
        """anchor (画面の座標、バーの項目の上端の真ん中) の上に出す。"""
        self.adjustSize()
        size = self.sizeHint()
        pos = QtCore.QPoint(anchor.x() - size.width() // 2, anchor.y() - size.height() - 8)
        screen = QtWidgets.QApplication.screenAt(anchor)
        if screen is not None:
            area = screen.availableGeometry()
            pos.setX(max(area.left(), min(pos.x(), area.right() - size.width())))
            pos.setY(max(area.top(), pos.y()))
        self.move(pos)
        self.show()


class _WindowRef:
    """メインウィンドウへの弱い参照 (属性として読むと本体を返す)。

    ウィンドウ -> バー -> ウィンドウ と強く参照し合うと、ウィンドウはガベージコレクションが
    属性を消した後で Qt の後片付けが走って落ちる。
    """

    def __set_name__(self, owner, name):
        self.key = "_" + name + "_ref"

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        ref = obj.__dict__.get(self.key)
        return ref() if ref is not None else None

    def __set__(self, obj, value):
        obj.__dict__[self.key] = weakref.ref(value)


# -- 4 分割の断面 ------------------------------------------------------------
def _quad_viewer_class():
    from app.ui.viewer2d import Viewer2D

    class QuadSlice(Viewer2D):
        """4 分割の 1 枚の断面。決まった 1 面だけを、4 分割を出している間だけ描く。"""

        def __init__(self, plane: int, title: str):
            self.active = False
            super().__init__()
            self.plane = plane
            self.tabs.setCurrentIndex(plane)
            for i in range(self.tabs.count()):
                self.tabs.setTabVisible(i, i == plane)
            self.tabs.setTabText(plane, title)
            for canvas in self._canvases.values():
                canvas.setMinimumHeight(110)

        def refresh(self):
            if self.active:
                super().refresh()

    return QuadSlice


def _link(a, b):
    """2 つのスライダーの値をそろえる (a に合わせてから、どちらを動かしても同じにする)。"""
    b.setValue(a.value())
    a.valueChanged.connect(b.setValue)
    b.valueChanged.connect(a.setValue)


class ViewLayouts(QtCore.QObject):
    """中央の 3D と 2D の出し方 (レイアウト) を切り替える。"""

    window = _WindowRef()
    changed = QtCore.pyqtSignal(str)

    def __init__(self, window, settings=None):
        super().__init__(window)
        self.window = window
        self.viewer3d = window.viewer3d
        self.viewer2d = window.viewer2d
        self.top = self.viewer3d.parentWidget()
        self.splitter = self.viewer2d.parentWidget()
        if not isinstance(self.splitter, QtWidgets.QSplitter) \
                or self.splitter.indexOf(self.top) < 0:
            raise RuntimeError("中央の 3D / 2D の並びが想定と異なります")
        top_layout = self.top.layout()
        if not isinstance(top_layout, QtWidgets.QBoxLayout) or top_layout.indexOf(self.viewer3d) < 0:
            raise RuntimeError("3D ビューの入れ物が想定と異なります")
        self.settings = settings
        self.layout = DEFAULT_LAYOUT
        self._initialized = False
        self._pending: str | None = None
        # 並べる向き -> 3D の割合
        self._split_ratios = {QtCore.Qt.Vertical: SPLIT_RATIO,
                              QtCore.Qt.Horizontal: SIDE_BY_SIDE_RATIO}
        self._hide_2d = False
        self._build_quad(top_layout)
        self._attach_measure()
        self._wrap_viewers()
        self._build_actions()
        self.splitter.installEventFilter(self)
        # 割合は、ユーザーが境目を動かしたときだけ覚える (窓の大きさや最小の幅で変わった分は覚えない)
        self.splitter.splitterMoved.connect(self._remember_split)

    # -- 左右に並べるか、上下に積むか ------------------------------------------
    def _orientation(self) -> QtCore.Qt.Orientation:
        """「3D + 断面」は幅があれば左右に並べる。境目で行ったり来たりしないよう少し幅を持たせる。"""
        if self.layout != LAYOUT_SPLIT:
            return QtCore.Qt.Vertical
        now = self.splitter.orientation()
        limit = SIDE_BY_SIDE - (40 if now == QtCore.Qt.Horizontal else 0)
        return QtCore.Qt.Horizontal if self.splitter.width() >= limit else QtCore.Qt.Vertical

    def eventFilter(self, obj, event):                         # noqa: N802
        # 終了時には部品が先に消えていることがある。PyQt は例外が漏れるとプロセスを止める
        try:
            if obj is self.splitter and event.type() == QtCore.QEvent.Resize \
                    and self._orientation() != self.splitter.orientation():
                self.splitter.setOrientation(self._orientation())
                self.splitter.setSizes(self._sizes(layout_parts(self.layout)))
        except (AttributeError, RuntimeError):
            pass
        return False

    def _build_quad(self, top_layout: QtWidgets.QBoxLayout):
        from mac_controls import PLANE_TABS, keep_hidden
        QuadSlice = _quad_viewer_class()
        self.quad = [QuadSlice(i, PLANE_TABS[i]) for i in range(3)]   # Axial, Coronal, Sagittal
        for i, view in enumerate(self.quad):
            keep_hidden(view.hint)
            view.alpha_label.setText("濃さ")        # mac_controls.trim_labels と同じ短い名前
            view.alpha_label.setToolTip("Moving の濃さ")
            if i != 2:                             # 濃さのスライダーは右下の 1 つだけ
                keep_hidden(view.alpha_label)
                keep_hidden(view.alpha_slider)
            _link(self.viewer2d.alpha_slider, view.alpha_slider)
            # 断面の位置も元の viewer2d と同じにする (切り替えても同じ断面が出る)
            for axis, mine in view._sliders.items():
                if self.viewer2d._sliders.get(axis) is not None:
                    _link(self.viewer2d._sliders[axis], mine)

        # 3D の横に Axial を置く。3D のビューは親を変えずに、同じ入れ物の中で横並びの
        # レイアウトへ移す (VTK の描画先を作り直さないため)
        index = top_layout.indexOf(self.viewer3d)
        stretch = top_layout.stretch(index)
        top_layout.removeWidget(self.viewer3d)
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        top_layout.insertLayout(index, row, stretch)
        row.addWidget(self.viewer3d, 1)
        row.addWidget(self.quad[0], 1)
        self.quad[0].hide()

        self.quad_bottom = QtWidgets.QWidget()
        bottom = QtWidgets.QHBoxLayout(self.quad_bottom)
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(4)
        bottom.addWidget(self.quad[1], 1)
        bottom.addWidget(self.quad[2], 1)
        self.splitter.addWidget(self.quad_bottom)
        self.splitter.setCollapsible(self.splitter.indexOf(self.quad_bottom), False)
        self.quad_bottom.hide()

    def _attach_measure(self):
        """距離の計測 (measure.py、表示バーより先に付く) を 4 分割の断面でも使えるようにする。
        各断面は自分の面だけを描くので、そのキャンバスだけを渡す。"""
        tool = getattr(getattr(self.window, "measure", None), "tool2d", None)
        if tool is None or not hasattr(tool, "add_viewer"):
            return
        from app.ui.viewer2d import PLANES
        for view in self.quad:
            try:
                tool.add_viewer(view, name="quad", axes=(PLANES[view.plane][1],))
            except Exception:                          # noqa: BLE001
                log.exception("4 分割の断面に計測を付けられませんでした")

    def _wrap_viewers(self):
        """元の viewer2d への呼び出しを 4 分割の断面にも渡す。隠している 2D・3D は描かない
        (出し直すときに描く)。"""
        viewer = self.viewer2d
        for name in ("set_volumes", "set_transform", "set_threshold", "clear"):
            original = getattr(viewer, name, None)
            if original is None:
                continue

            def forward(*args, _name=name, _original=original, **kwargs):
                result = _original(*args, **kwargs)
                for view in self.quad:
                    getattr(view, _name)(*args, **kwargs)
                return result
            setattr(viewer, name, forward)

        self._refresh_2d = refresh = viewer.refresh
        viewer.refresh = lambda *args: None if self._hide_2d else refresh(*args)

        initialize = self.viewer3d.initialize

        def initialize_then_apply(*args, **kwargs):
            result = initialize(*args, **kwargs)
            self._initialized = True
            if self._pending is not None:
                pending, self._pending = self._pending, None
                QtCore.QTimer.singleShot(0, lambda: self.set_layout(pending, save=False))
            return result
        self.viewer3d.initialize = initialize_then_apply

        self._render_3d = render = self.viewer3d.render
        # 断面のみのときは 3D を隠しているので描かない
        self.viewer3d.render = lambda *a, **k: None if self.layout == LAYOUT_SLICES \
            else render(*a, **k)

    def _build_actions(self):
        self.group = QtWidgets.QActionGroup(self)
        self.group.setExclusive(True)
        self.actions: dict[str, QtWidgets.QAction] = {}
        self.menu = QtWidgets.QMenu("レイアウト", self.window)
        for name, text, keys in LAYOUTS:
            action = QtWidgets.QAction(text, self.window)
            action.setCheckable(True)
            action.setShortcut(QtGui.QKeySequence(keys))
            action.setShortcutContext(QtCore.Qt.WindowShortcut)
            action.setIcon(QtGui.QIcon(icon_pixmap("layout", {"layout": name})))
            action.triggered.connect(lambda _=False, n=name: self.set_layout(n))
            self.group.addAction(action)
            self.window.addAction(action)       # メニューを開いていなくてもショートカットが効く
            self.menu.addAction(action)
            self.actions[name] = action
        self.actions[self.layout].setChecked(True)

        # 断面のみのときは 3D の下のバーが見えないので、2D のタブの右上に切替を出す
        tabs = getattr(self.viewer2d, "tabs", None)
        self.corner = None
        if isinstance(tabs, QtWidgets.QTabWidget):
            button = QtWidgets.QToolButton()
            button.setAutoRaise(True)
            button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
            button.setMenu(self.menu)
            button.setToolTip(TOOLTIPS["layout"])
            button.setIcon(QtGui.QIcon(icon_pixmap("layout", {"layout": LAYOUT_SLICES})))
            button.setStyleSheet("QToolButton { border:none; padding:2px 4px; }"
                                 " QToolButton::menu-indicator { image:none; width:0; }")
            tabs.setCornerWidget(button, QtCore.Qt.TopRightCorner)
            button.hide()
            self.corner = button

    def add_to_menu_bar(self):
        view_menu(self.window).addMenu(self.menu)

    def _store(self, name: str, save: bool):
        self.actions[name].setChecked(True)
        if save and self.settings is not None:
            self.settings.setValue(SETTINGS_KEY, name)

    def restore(self):
        """前回のレイアウトに戻す。"""
        saved = normalize_layout(self.settings.value(SETTINGS_KEY)
                                 if self.settings is not None else None)
        if saved == LAYOUT_SLICES and not self._initialized:
            self._pending = saved           # macOS では隠したまま VTK を初期化できない
            self.actions[saved].setChecked(True)
        else:
            self.set_layout(saved, save=False)

    def _sizes(self, parts: dict) -> list[int]:
        side = self.splitter.orientation() == QtCore.Qt.Horizontal
        total = max(1, self.splitter.width() if side else self.splitter.height())
        sizes = [0] * self.splitter.count()
        i_top = self.splitter.indexOf(self.top)
        i_2d = self.splitter.indexOf(self.viewer2d)
        if parts["quad"]:
            sizes[i_top] = sizes[self.splitter.indexOf(self.quad_bottom)] = total // 2
        elif parts["viewer2d"]:
            sizes[i_top] = int(total * self._split_ratios[self.splitter.orientation()]) \
                if parts["viewer3d"] else self.top.minimumSizeHint().height()
            sizes[i_2d] = total - sizes[i_top]
        else:
            sizes[i_top] = total
        return sizes

    def _remember_split(self, *_):
        if self.layout != LAYOUT_SPLIT:
            return
        sizes = self.splitter.sizes()
        top, low = sizes[self.splitter.indexOf(self.top)], sizes[self.splitter.indexOf(self.viewer2d)]
        if top + low > 0 and low > 0:
            self._split_ratios[self.splitter.orientation()] = min(0.9, max(0.1, top / (top + low)))

    def set_layout(self, name: str, save: bool = True):
        name = normalize_layout(name)
        if name == LAYOUT_SLICES and not self._initialized:
            self._pending = name                  # 3D の初期化の後に隠す
            self._store(name, save)
            self.changed.emit(name)
            return
        self._pending = None
        was, self.layout = self.layout, name
        parts = layout_parts(name)
        self._hide_2d = not parts["viewer2d"]
        for view in self.quad:
            view.active = parts["quad"]
        self.viewer3d.setVisible(parts["viewer3d"])
        self.viewer2d.setVisible(parts["viewer2d"])
        self.quad[0].setVisible(parts["quad"])
        self.quad_bottom.setVisible(parts["quad"])
        # 断面のみのとき、上 (モードのタブ) は伸ばさない
        self.top.setMaximumHeight(QWIDGETSIZE_MAX if parts["viewer3d"]
                                  else self.top.minimumSizeHint().height())
        self.splitter.setOrientation(self._orientation())
        self.splitter.setSizes(self._sizes(parts))
        if self.corner is not None:
            self.corner.setVisible(name == LAYOUT_SLICES)
        if parts["viewer2d"] and was != name:
            self._refresh_2d()
        if parts["quad"]:
            for view in self.quad:
                view.refresh()
        if parts["viewer3d"] and was == LAYOUT_SLICES and self._initialized:
            self._render_3d()
        self._store(name, save)
        self.changed.emit(name)
        # 3D の初期化 (元コードが show() の後に呼ぶ) より前には描かない (macOS で順番が崩れる)
        if parts["viewer3d"] and self._initialized:
            self.viewer3d.render()


# -- 表示バー ---------------------------------------------------------------
def _vtk_ready(viewer) -> bool:
    """元コードが 3D を初期化した後か (それより前に描くと macOS で失敗しうる)。"""
    try:
        return bool(viewer.interactor.GetInitialized())
    except Exception:                                  # noqa: BLE001
        return False


def _toolbar_row(window) -> QtWidgets.QWidget | None:
    """元コードの 3D ビューの上のツールバー (clip_check を含む、3D と同じ入れ物の子)。"""
    top = window.viewer3d.parentWidget()
    widget = window.clip_check
    while widget is not None and widget.parentWidget() is not top:
        widget = widget.parentWidget()
    return widget


class ViewBar(QtCore.QObject):
    window = _WindowRef()
    CONTROLS = ("show_fixed", "show_moving", "moving_opacity",
                "clip_check", "clip_axis", "clip_slider")

    def __init__(self, window, layouts: ViewLayouts | None = None, cube=None):
        super().__init__(window)
        self.window = window
        self.viewer = window.viewer3d
        self.layouts = layouts
        self.cube = cube
        self.items = ITEMS if layouts is not None else ITEMS[:-2]
        self.slots = item_slots(self.items)
        self.interactor = self.viewer.interactor
        self.render_window = self.interactor.GetRenderWindow()
        self.fit_button = next((b for b in window.findChildren(QtWidgets.QPushButton)
                                if b.text() in ("全体", "全体表示")), None)
        self.style = STYLE_SURFACE
        self.hover: str | None = None
        self.pressed: str | None = None
        self._swallowed = 0                   # バーで受け取った押下のボタン (ビット)
        self.rect: tuple[int, int, int, int] | None = None    # 論理ピクセル、左上が 0
        self._signature = None
        self._placement = None                # (置き場所を決めた入力, 置き場所)
        self._observers: list[tuple[object, int]] = []
        self._filtered: list[QtWidgets.QWidget] = []
        self._detached = False

        self.renderer = vtk.vtkRenderer()
        self.renderer.InteractiveOff()
        self.renderer.SetLayer(3)             # ビューキューブ (レイヤー 2) よりさらに手前
        self.renderer.SetDraw(0)              # 置き場所が決まるまでは描かない (_sync)
        self.texture = vtk.vtkTexture()
        self.texture.InterpolateOn()
        self.actor = self._make_actor()
        self.renderer.AddViewProp(self.actor)

        self._layers = self.render_window.GetNumberOfLayers()
        try:
            if self._layers < 4:
                self.render_window.SetNumberOfLayers(4)
            self.render_window.AddRenderer(self.renderer)
            self._observers.append((self.viewer.renderer, self.viewer.renderer.AddObserver(
                "StartEvent", self._sync)))
            self.interactor.installEventFilter(self)
            for name in ("show_fixed", "show_moving", "clip_check", "moving_opacity"):
                getattr(window, name).installEventFilter(self)
                self._filtered.append(getattr(window, name))
            # 元コードの部品を小窓へ移すのは最後 (ここより前で失敗しても元の行に残る)
            self._build_popovers()
        except Exception:
            self.detach()
            raise
        self._wrap_set_surface()
        # 3D に何も無いと元コードは描き直さないので、切り替えたらバーだけでも描き直す
        for name in ("show_fixed", "show_moving", "clip_check"):
            getattr(window, name).toggled.connect(lambda _=False: self.redraw())

    def _make_actor(self) -> vtk.vtkTexturedActor2D:
        return textured_quad(self.texture, normalized=True)[0]

    def _build_popovers(self):
        w = self.window
        label = QtWidgets.QLabel("透過")
        label.setStyleSheet(f"color:{TEXT_MUTED};")
        self.opacity_value = QtWidgets.QLabel()
        self.opacity_value.setMinimumWidth(34)
        self.opacity_value.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        w.moving_opacity.setFixedWidth(150)
        self.opacity_popover = Popover(w, (label, w.moving_opacity, self.opacity_value))
        w.moving_opacity.valueChanged.connect(self._show_opacity)
        self._show_opacity(w.moving_opacity.value())
        w.clip_slider.setFixedWidth(150)
        self.clip_popover = Popover(w, (w.clip_check, w.clip_axis, w.clip_slider))

        self.style_menu = QtWidgets.QMenu(w)
        group = QtWidgets.QActionGroup(self.style_menu)
        self.style_actions = {}
        for name, text in STYLES:
            action = self.style_menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(name == STYLE_SURFACE)
            action.triggered.connect(lambda _=False, n=name: self.set_style(n))
            group.addAction(action)
            self.style_actions[name] = action

    def _show_opacity(self, value: int):
        self.opacity_value.setText(f"{int(value)}%")

    def detach(self):
        self._detached = True
        for widget in self._filtered:
            try:
                widget.removeEventFilter(self)
            except Exception:                          # noqa: BLE001
                pass
        self._filtered = []
        for obj, tag in self._observers:
            try:
                obj.RemoveObserver(tag)
            except Exception:                          # noqa: BLE001
                pass
        self._observers = []
        try:
            self.interactor.removeEventFilter(self)
        except Exception:                              # noqa: BLE001
            pass
        try:
            if self.render_window.HasRenderer(self.renderer):
                # 描画先がまだあるうちにテクスチャを返す (後でガベージコレクションが別の
                # ウィンドウの描画中にこれを消すと、古い描画先に触れて落ちる)
                self.actor.ReleaseGraphicsResources(self.render_window)
                self.texture.ReleaseGraphicsResources(self.render_window)
                self.render_window.RemoveRenderer(self.renderer)
        except Exception:                              # noqa: BLE001
            pass

    # -- 表示スタイル -------------------------------------------------------
    def _actors(self) -> dict:
        actors = getattr(self.viewer, "_actors", None)
        return actors if isinstance(actors, dict) else {}

    def _apply_style(self, actor):
        prop = actor.GetProperty()
        if self.style == STYLE_WIREFRAME:
            prop.SetRepresentationToWireframe()
        elif self.style == STYLE_POINTS:
            prop.SetRepresentationToPoints()
            prop.SetPointSize(POINT_SIZE)
        else:
            prop.SetRepresentationToSurface()

    def set_style(self, name: str):
        if name not in dict(STYLES):
            return
        self.style = name
        self.style_actions[name].setChecked(True)
        for actor in self._actors().values():
            self._apply_style(actor)
        self.redraw()

    def _sync_style_from_actors(self):
        if self.__dict__.get("_detached", True):
            return
        reps = {actor.GetProperty().GetRepresentation() for actor in self._actors().values()}
        style = {0: STYLE_POINTS, 1: STYLE_WIREFRAME, 2: STYLE_SURFACE}.get(reps.pop()) \
            if len(reps) == 1 else None
        if style is not None and style != self.style:
            self.style = style
            self.style_actions[style].setChecked(True)

    def _wrap_set_surface(self):
        """元コードがサーフェスを作り直したときも、選んだ表示スタイルで描く。"""
        original = self.viewer.set_surface

        def set_surface(role, *args, **kwargs):
            result = original(role, *args, **kwargs)
            actor = self._actors().get(role)
            if actor is not None and self.style != STYLE_SURFACE:
                self._apply_style(actor)
                self.redraw()
            return result
        self.viewer.set_surface = set_surface

    # -- 状態 -------------------------------------------------------------
    def _role_color(self, role: str, fallback) -> tuple:
        actor = self._actors().get(role)
        if actor is not None:
            return tuple(round(c, 3) for c in actor.GetProperty().GetColor())
        return tuple(fallback)

    def states(self) -> dict:
        from app import config
        w = self.window
        return {
            "fit": {"enabled": True},
            "fixed": {"enabled": w.show_fixed.isEnabled(), "checked": w.show_fixed.isChecked(),
                      "color": self._role_color("fixed", config.COLOR_FIXED)},
            "moving": {"enabled": w.show_moving.isEnabled(),
                       "checked": w.show_moving.isChecked(),
                       "color": self._role_color("moving", config.COLOR_MOVING)},
            "opacity": {"enabled": w.moving_opacity.isEnabled()},
            "section": {"enabled": w.clip_check.isEnabled(), "active": w.clip_check.isChecked()},
            "style": {"enabled": True, "style": self.style},
            "layout": {"enabled": True,
                       "layout": self.layouts.layout if self.layouts else DEFAULT_LAYOUT},
        }

    def _avoid(self, view_w: int, view_h: int) -> list:
        """バーを重ねてはいけない四角: ビューキューブと、その下の計測・名前付きビューの
        ボタン (measure.py が置き場所を出す)。"""
        rects = [] if self.cube is None else \
            [(view_w - CUBE_MARGIN - CUBE_SIZE, CUBE_MARGIN, CUBE_SIZE, CUBE_SIZE)]
        tool = getattr(getattr(self.window, "measure", None), "tool3d", None)
        if hasattr(tool, "button_rect"):
            try:
                rects.append(tuple(tool.button_rect(view_w, view_h)))
            except Exception:                          # noqa: BLE001
                log.debug("計測のボタンの位置を読めませんでした", exc_info=True)
        return rects

    def layout_bar(self):
        """3D ビューの大きさからバーの位置を決める (論理ピクセル)。"""
        view_w, view_h = self.interactor.width(), self.interactor.height()
        given = (view_w, view_h, tuple(self._avoid(view_w, view_h)))
        if self._placement is None or self._placement[0] != given:
            self._placement = (given, place_bar(view_w, view_h, bar_width(self.items), BAR_H,
                                                list(given[2])))
        self.rect = self._placement[1]
        return view_w, view_h

    def _sync(self, *_):
        """描くたびに: バーを置き直し、状態が変わっていれば絵を描き直す。"""
        size = self.render_window.GetSize()
        if size[0] <= 0 or size[1] <= 0:
            return
        view_w, view_h = self.layout_bar()
        if self.rect is None or view_w <= 0 or view_h <= 0:
            # 置けない: レンダラーも描かない。前の置き場所のまま描くものとして残ると、
            # 移動ハンドル (move_gizmo.py) がそこを手前の部品とみなし、つかめなくなる
            self.rect = None
            self.actor.VisibilityOff()
            self.renderer.SetDraw(0)
            self._set_hover(None, render=False)
            return
        self.renderer.SetDraw(1)
        ratio = pixel_ratio(self.interactor)
        x, y, w, h = self.rect
        fx, fy = size[0] / view_w, size[1] / view_h       # 論理 -> 実ピクセル
        left, top = (x - SHADOW) * fx, (y - SHADOW) * fy
        right, bottom = (x + w + SHADOW) * fx, (y + h + SHADOW) * fy
        self.renderer.SetViewport(max(0.0, left / size[0]), max(0.0, 1 - bottom / size[1]),
                                  min(1.0, right / size[0]), min(1.0, 1 - top / size[1]))
        # states() を作るより安い元の値で、絵が変わったかを見る
        w, actors = self.window, self._actors()
        signature = (w.show_fixed.isEnabled(), w.show_fixed.isChecked(),
                     w.show_moving.isEnabled(), w.show_moving.isChecked(),
                     w.moving_opacity.isEnabled(), w.clip_check.isEnabled(),
                     w.clip_check.isChecked(), self.style, getattr(self.layouts, "layout", None),
                     *(a.GetProperty().GetColor() if a is not None else None
                       for a in (actors.get("fixed"), actors.get("moving"))),
                     self.hover, self.pressed, ratio, self.items)
        if signature != self._signature:
            self._signature = signature
            self.texture.SetInputData(image_to_vtk(
                paint_bar(self.states(), ratio, self.hover, self.pressed, self.items)))
            self.texture.Modified()
        self.actor.VisibilityOn()

    def redraw(self):
        if not self.__dict__.get("_detached", True) and _vtk_ready(self.viewer):
            self.viewer.render()           # 片付けの後と、3D の初期化の前は描かない

    # -- マウス -------------------------------------------------------------
    def hit(self, pos: QtCore.QPoint):
        """(バーの上か, アイコンの名前) を返す。pos は 3D ビューの論理座標。"""
        if self.rect is None:
            return False, None
        x, y, w, h = self.rect
        lx, ly = pos.x() - x, pos.y() - y
        if not (0 <= lx < w and 0 <= ly < h):
            return False, None
        name = item_at(lx, ly, self.slots)
        if name is not None and not self.states()[name].get("enabled", True):
            name = None
        return True, name

    def item_rect(self, name: str) -> QtCore.QRect:
        x, y, _w, _h = self.rect
        return next((QtCore.QRect(x + left, y + PAD, width, ITEM)
                     for slot, left, width in self.slots if slot == name), QtCore.QRect())

    def _set_hover(self, name, render: bool = True):
        if name == self.hover:
            return
        self.hover = name
        self.interactor.setCursor(QtGui.QCursor(
            QtCore.Qt.PointingHandCursor if name else QtCore.Qt.ArrowCursor))
        if render:
            self.redraw()

    def eventFilter(self, obj, event):                 # noqa: N802
        if "interactor" not in self.__dict__ or self._detached:
            # 片付けの後 (ガベージコレクションで属性が消えた後も含む) は何もしない。
            # ここで例外を出すと PyQt はアプリごと終わらせる
            return False
        t = event.type()
        if obj is not self.interactor:
            if t == QtCore.QEvent.EnabledChange and self.viewer.isVisible():
                self.redraw()
            return False
        if t == QtCore.QEvent.MouseMove:
            on_bar, name = self.hit(event.pos())
            if self.pressed is None and self._swallowed:
                return True
            if on_bar or self.hover is not None:
                self._set_hover(name if self.pressed in (None, name) else None)
            return self.pressed is not None
        if t in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick):
            on_bar, name = self.hit(event.pos())
            button = int(event.button())
            if not on_bar or (int(event.buttons()) & ~button and not self._swallowed):
                return False                      # 外で始めた回転などの途中: VTK に任せる
            self._swallowed |= button
            if event.button() == QtCore.Qt.LeftButton and name is not None:
                self.pressed = name
                self.redraw()
            return True
        if t == QtCore.QEvent.MouseButtonRelease:
            button = int(event.button())
            if not self._swallowed & button:
                return False                      # 押したのはバーの外: VTK に渡す
            self._swallowed &= ~button
            pressed, self.pressed = self.pressed, None
            if pressed is not None and event.button() == QtCore.Qt.LeftButton:
                _on_bar, name = self.hit(event.pos())
                self.redraw()
                if name == pressed:
                    self.activate(name)
            return True
        if t == QtCore.QEvent.KeyPress:
            # VTK の操作スタイルは W / S キーでも描き方を変えるので、後で読み直す
            QtCore.QTimer.singleShot(0, self._sync_style_from_actors)
        elif t == QtCore.QEvent.Leave:
            if self.pressed is None:
                self._set_hover(None)
        elif t == QtCore.QEvent.ToolTip:
            on_bar, name = self.hit(event.pos())
            if name is not None:
                QtWidgets.QToolTip.showText(event.globalPos(), self.tooltip(name),
                                            self.interactor, self.item_rect(name))
                return True
            if on_bar:
                QtWidgets.QToolTip.hideText()
                return True
        return False

    def tooltip(self, name: str) -> str:
        text = TOOLTIPS.get(name, "")
        if name == "opacity":
            text += f" ({self.window.moving_opacity.value()}%)"
        elif name == "layout" and self.layouts is not None:
            text += f"\nいま: {dict((n, t) for n, t, _ in LAYOUTS)[self.layouts.layout]}"
        elif name == "style":
            text += f"\nいま: {dict(STYLES)[self.style]}"
        return text

    # -- 押したとき ---------------------------------------------------------
    def _anchor(self, name: str) -> QtCore.QPoint:
        if self.rect is None:
            # バーを出せない (3D ビューが小さい): 3D ビューの下の真ん中から出す
            return self.interactor.mapToGlobal(
                QtCore.QPoint(self.interactor.width() // 2, self.interactor.height()))
        rect = self.item_rect(name)
        return self.interactor.mapToGlobal(QtCore.QPoint(rect.center().x(), rect.top()))

    def add_to_menu_bar(self):
        """「表示」メニューからも全体表示・透過・断面・表示スタイルを使えるようにする
        (バーを出せないほど 3D ビューが小さいときも、入れた断面を切れるように)。"""
        menu = view_menu(self.window)
        if menu.actions():
            menu.addSeparator()
        self.menu_actions = {}
        for name, text in (("fit", "全体表示"), ("opacity", "Moving の透過…"), ("section", "断面…")):
            action = menu.addAction(text)
            action.triggered.connect(lambda _=False, n=name: self.activate(n))
            self.menu_actions[name] = action
        self.style_menu.setTitle("表示スタイル")
        menu.addMenu(self.style_menu)

    def activate(self, name: str):
        """項目を押したときの動き。バーの絵は変わらないので描き直さない (表示の切り替えは
        toggled で、全体表示は元コードが描き直す。押した印は離したときに消してある)。"""
        w = self.window
        if name == "fit":
            if self.fit_button is not None:
                self.fit_button.click()
            else:
                self.viewer.reset_camera()
        elif name in ("fixed", "moving"):
            getattr(w, "show_" + name).toggle()
        elif name in ("opacity", "section"):
            popover = self.opacity_popover if name == "opacity" else self.clip_popover
            popover.show_above(self._anchor(name))
        elif name == "style" or (name == "layout" and self.layouts is not None):
            menu = self.style_menu if name == "style" else self.layouts.menu
            anchor, size = self._anchor(name), menu.sizeHint()
            menu.popup(QtCore.QPoint(anchor.x() - size.width() // 2,
                                     anchor.y() - size.height() - 8))


def _forget_parent_close(interactor):
    """VTK の Qt 部品が「親が消えたら close()」とつないだものを外す。

    close_viewer で描画先は片付けてある。ウィンドウがガベージコレクションでまとめて消え、
    属性を消された後の部品で closeEvent が走ると、VTK 側で無限再帰になって落ちる。
    """
    try:
        parent = interactor.parent()
        if parent is not None:
            parent.destroyed.disconnect(interactor.close)
    except (TypeError, RuntimeError):                  # つないでいない版の VTK
        pass


def install_view_bar(window) -> ViewBar | None:
    """3D ビューの下の真ん中に表示バーを置き、画面レイアウトを切り替えられるようにする。
    元コードの 3D ビューの上のツールバーは隠す。作れなければ元のツールバーのまま。"""
    controls = [getattr(window, name, None) for name in ViewBar.CONTROLS]
    if not all(isinstance(c, QtWidgets.QWidget) for c in controls) \
            or not hasattr(getattr(window, "viewer3d", None), "interactor"):
        log.warning("3D ビューのツールバーが想定と異なるため、表示バーを付けません")
        return None
    if getattr(window, "view_cube", None) is None:
        # ビューキューブが無いと視点のボタンは元のツールバーにしか無いので、その行を残す
        log.warning("ビューキューブが無いため、表示バーを付けません")
        return None
    row = _toolbar_row(window)
    if row is None:
        log.warning("3D ビューのツールバーが見つからないため、表示バーを付けません")
        return None

    settings = window._qsettings() if hasattr(window, "_qsettings") else None
    layouts = None
    try:
        layouts = ViewLayouts(window, settings)
    except Exception:                                  # noqa: BLE001
        log.exception("画面レイアウトの切替を付けられませんでした")
    try:
        bar = ViewBar(window, layouts, cube=window.view_cube)
    except Exception:                                  # noqa: BLE001
        log.exception("表示バーを作れませんでした")
        return None

    from mac_controls import keep_hidden
    keep_hidden(row)
    bar.toolbar_row = row
    try:
        bar.add_to_menu_bar()
    except Exception:                                  # noqa: BLE001
        log.exception("表示メニューに透過・断面を足せませんでした")
    if layouts is not None:
        layouts.add_to_menu_bar()
        layouts.changed.connect(lambda _name: bar.redraw())
        layouts.restore()

    close_viewer = window.viewer3d.close_viewer

    def close():
        bar.detach()
        close_viewer()
        _forget_parent_close(window.viewer3d.interactor)

    window.viewer3d.close_viewer = close
    return bar
