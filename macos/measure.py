"""距離の計測と名前付きビュー (Fusion の「検査 > 計測」と「名前付きビュー」にならう)。

計測
- ビューキューブの下の定規のボタン (または M キー、表示メニュー) で計測を始める
- 3D ビューでは、見えている面を 2 回クリックすると、2 点を結ぶ線と距離 (mm) が出る。
  続けてクリックすれば計測をいくつでも残せる。Esc か、もう一度ボタンを押すと終わり、
  計測はすべて消える
- 計測中も、ドラッグすれば元どおり回転できる (クリックとドラッグを動いた距離で見分ける)
- 点は、クリックしたサーフェスに付いて動く。位置合わせで Moving を動かすと、
  Moving に置いた点も一緒に動き、距離が変わる (目印どうしのずれを数字で追える)
- サーフェスが作り直されると (別のシリーズに替えた、再セグメントした)、その上の計測は
  消える。点は古いメッシュの上にあり、新しいメッシュの同じ所を指す保証がないため。
  プレビューなどでサーフェスが隠れている間は、計測を残したまま描かない
- 2D の計測も、断面に出すボリュームが替わると消える
- 下の 2D 断面でも同じように 2 点をクリックすると、その断面上の距離を出す。
  断面の画像の各画素が何 mm かは、元コードが断面を切り出す範囲と画像の大きさから求める。
  計測はそれを測った断面 (向きと位置) を表示しているときだけ出す
- 4 分割 (view_bar.py) の 3 つの断面でも同じように測れる。計測は断面の上の mm の
  座標で持つので、レイアウトを替えても消えず、同じ断面を出しているキャンバスに出る
  (4 分割の Axial で測ったものは、3D + 断面の Axial のタブで同じ位置を出せば見える)。
  Esc と「計測を消す」は、どのキャンバスの計測も消す

名前付きビュー
- ビューキューブの下のカメラのボタン (または表示メニュー) から、いまの 3D の視点に
  名前を付けて保存し、一覧から選ぶとその視点へ滑らかに移る (ビューキューブと同じ速さと
  ゆるみ)。保存した視点は QSettings に残し、セッションの保存・復元にも含める

描き方: 線・点・距離の札は、3D ビューの上に重ねた専用のレンダラー (レイヤー 2) に
2D の部品として描く (モデルに隠れず、真ん中の XYZ 軸より手前、ビューキューブより奥)。
クリックはビューキューブと同じく元の操作スタイルのイベントに割り込んで受け、
自分のもの (ボタン、計測中のクリック) でなければそのまま後ろに渡す。
"""
from __future__ import annotations

import json
import logging
import math
import weakref

import numpy as np
import vtk
from PyQt5 import QtCore, QtGui, QtWidgets
from scipy.spatial.transform import Rotation, Slerp

from mac_style import ACCENT, ui_font
from view_cube import DURATION_MS, MARGIN as CUBE_MARGIN, SIZE as CUBE_SIZE, _frame, _texture

log = logging.getLogger("head3Dv1")

MEASURE_COLOR = "#ffb340"      # 線と点の色 (Fixed のアイボリー、Moving のシアン、紫と見分ける)
OUTLINE_COLOR = "#0b0d10"      # 明るいモデルの上でも見えるよう、線と点の下に敷く暗い縁
LABEL_FILL = QtGui.QColor(26, 29, 35, 235)
LABEL_TEXT = "#ffffff"
LABEL_PX = 12                  # 距離の札の字の大きさ (論理ピクセル)
LINE_WIDTH = 2.0               # 線の太さ (論理ピクセル)
DOT_RADIUS = 3.5               # 端の点の半径 (論理ピクセル)
DRAG_PX = 4                    # これより動いたらクリックではなくドラッグ (回転) とみなす
BUTTON = 26                    # キューブの下のボタンの大きさ (論理ピクセル)
BUTTON_GAP = 8
MEASURE, VIEWS = "measure", "views"
BUTTON_TIPS = {MEASURE: "距離を測る (M)\n2 点をクリックすると距離を表示します。Esc で終了",
               VIEWS: "名前付きビュー\nいまの視点を保存したり、保存した視点に移ったりします"}
SETTINGS_KEY = "view/named_views"
SESSION_KEY = "named_views"
VIEW_MENU_TITLE = "表示"
POSITION_TOL = 1e-3            # 2D: 同じ断面とみなす位置の差 (mm)


# ============================================================================
# 計算 (Qt や VTK の部品を使わないもの)
# ============================================================================
def format_mm(distance: float) -> str:
    return f"{distance:.1f} mm"


def ease(t: float) -> float:
    """ビューキューブと同じゆるみ (最後にゆっくり止まる)。"""
    t = min(1.0, max(0.0, float(t)))
    return 1 - (1 - t) ** 3


def label_offset(p0, p1, size, pad: float = 6.0) -> np.ndarray:
    """画面上の線 p0-p1 の真ん中から、札の中心までのずれ (y は上が正)。

    線に垂直で上向き (縦の線なら右向き) にずらし、大きさ size = (幅, 高さ) の札が
    線に重ならず、pad だけすき間があく距離にする。
    """
    d = np.asarray(p1, float)[:2] - np.asarray(p0, float)[:2]
    n = np.linalg.norm(d)
    normal = np.array([0.0, 1.0]) if n < 1e-9 else np.array([-d[1], d[0]]) / n
    if normal[1] < -1e-9 or (abs(normal[1]) <= 1e-9 and normal[0] < 0):
        normal = -normal
    w, h = size
    return normal * (abs(normal[0]) * w / 2 + abs(normal[1]) * h / 2 + pad)


def button_rect(view_w: float, view_h: float, cube: bool = True) -> tuple:
    """キューブの下の 2 つのボタン (すき間を含む) の四角 (x, y, 幅, 高さ)。

    3D ビューの論理ピクセル、左上が 0。ビューキューブが無ければ右上の角に置く。
    表示バー (view_bar.py) もこれを読んで、ボタンを避けて置く。
    """
    bw, bh = 2 * BUTTON + BUTTON_GAP, BUTTON
    if cube:
        x = view_w - CUBE_MARGIN - CUBE_SIZE / 2 - bw / 2
        y = CUBE_MARGIN + CUBE_SIZE + 2
    else:
        x = view_w - CUBE_MARGIN - bw
        y = CUBE_MARGIN
    return x, y, bw, bh


def interpolate_camera(start: dict, end: dict, t: float) -> dict:
    """2 つのカメラの間 (t = 0..1)。向きは球面補間、距離は比で、焦点は直線で動かす。

    カメラの状態は元コードの Viewer3D.save_camera() と同じ形の dict。
    """
    if t >= 1.0:
        return dict(end)
    f0, f1 = (np.asarray(s["focal_point"], float) for s in (start, end))
    b0 = np.asarray(start["position"], float) - f0
    b1 = np.asarray(end["position"], float) - f1
    d0, d1 = np.linalg.norm(b0), np.linalg.norm(b1)
    if d0 < 1e-9 or d1 < 1e-9:
        return dict(end)
    rots = Rotation.from_matrix([_frame(b0, start["view_up"]), _frame(b1, end["view_up"])])
    m = Slerp([0.0, 1.0], rots)([t]).as_matrix()[0]
    focal = f0 + (f1 - f0) * t
    dist = d0 * (d1 / d0) ** t
    lerp = (lambda key, default: start.get(key, default)
            + (end.get(key, default) - start.get(key, default)) * t)
    return {
        "position": tuple(focal + m[:, 2] * dist),
        "focal_point": tuple(focal),
        "view_up": tuple(m[:, 1]),
        "parallel_scale": float(lerp("parallel_scale", 1.0)),
        "view_angle": float(lerp("view_angle", 30.0)),
    }


def clean_camera(state) -> dict | None:
    """保存されていたカメラを確かめて、JSON に書ける形 (list と float) にする。"""
    try:
        out = {key: [float(v) for v in state[key]]
               for key in ("position", "focal_point", "view_up")}
        if any(len(v) != 3 or not all(math.isfinite(x) for x in v) for v in out.values()):
            return None
        scale = float(state.get("parallel_scale", 1.0))
        angle = float(state.get("view_angle", 30.0))
        if not (math.isfinite(scale) and scale > 0 and math.isfinite(angle) and 0 < angle < 180):
            return None
        out["parallel_scale"] = scale
        out["view_angle"] = angle
        return out
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None


def clean_views(raw) -> list[dict]:
    """名前付きビューの一覧を確かめる (壊れた項目と、同じ名前の 2 つ目以降は捨てる)。"""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (json.JSONDecodeError, TypeError, ValueError):
            return []
    out: list[dict] = []
    seen = set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        camera = clean_camera(item.get("camera"))
        if name and camera is not None and name not in seen:
            seen.add(name)
            out.append({"name": name, "camera": camera})
    return out


def merge_views(current: list[dict], incoming: list[dict]) -> list[dict]:
    """incoming を足す。同じ名前は incoming の視点で置き換える (順番はそのまま)。"""
    out = [dict(v) for v in current]
    index = {v["name"]: i for i, v in enumerate(out)}
    for view in incoming:
        if view["name"] in index:
            out[index[view["name"]]] = dict(view)
        else:
            index[view["name"]] = len(out)
            out.append(dict(view))
    return out


def next_view_name(views: list[dict]) -> str:
    names = {v["name"] for v in views}
    n = 1
    while f"視点 {n}" in names:
        n += 1
    return f"視点 {n}"


def canvas_to_plane(fx: float, fy: float, width: int, height: int, extent) -> tuple[float, float]:
    """2D 断面の画像上の位置 (左上 0、右下 1 の割合) を、断面上の座標 (mm) にする。

    元コード (viewer2d.py / resample.sample_plane) は、断面の範囲 extent =
    (min_u, max_u, min_v, max_v) を width x height 画素で切り出し、端の画素の中心が
    範囲の端に来るように並べ、上下を反転して表示する。
    """
    min_u, max_u, min_v, max_v = extent
    su = (max_u - min_u) / max(width - 1, 1) or 1.0
    sv = (max_v - min_v) / max(height - 1, 1) or 1.0
    u = min_u + (fx * width - 0.5) * su
    v = min_v + (height - 0.5 - fy * height) * sv
    return u, v


def plane_to_canvas(u: float, v: float, width: int, height: int, extent) -> tuple[float, float]:
    """canvas_to_plane の逆。"""
    min_u, max_u, min_v, max_v = extent
    su = (max_u - min_u) / max(width - 1, 1) or 1.0
    sv = (max_v - min_v) / max(height - 1, 1) or 1.0
    fx = ((u - min_u) / su + 0.5) / width
    fy = (height - 0.5 - (v - min_v) / sv) / height
    return fx, fy


# ============================================================================
# 絵 (QPainter で描いて、3D では VTK のテクスチャにする)
# ============================================================================
def label_font(ratio: float = 1.0) -> QtGui.QFont:
    font = ui_font(QtGui.QFont())
    font.setWeight(QtGui.QFont.DemiBold)
    font.setPixelSize(max(6, int(round(LABEL_PX * ratio))))
    return font


def label_rect(text: str, center: QtCore.QPointF, ratio: float = 1.0) -> QtCore.QRectF:
    fm = QtGui.QFontMetricsF(label_font(ratio))
    w = fm.horizontalAdvance(text) + 14 * ratio
    h = fm.height() + 5 * ratio
    return QtCore.QRectF(center.x() - w / 2, center.y() - h / 2, w, h)


def paint_label(p: QtGui.QPainter, rect: QtCore.QRectF, text: str, ratio: float = 1.0):
    """距離の札: 暗い角丸の地に、計測の色の細い縁と白い字 (3D と 2D で同じ見た目)。"""
    p.save()
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setRenderHint(QtGui.QPainter.TextAntialiasing)
    pen = QtGui.QPen(QtGui.QColor(MEASURE_COLOR))
    pen.setWidthF(1.0 * ratio)
    p.setPen(pen)
    p.setBrush(LABEL_FILL)
    inset = 0.5 * ratio
    r = rect.adjusted(inset, inset, -inset, -inset)
    p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
    p.setFont(label_font(ratio))
    p.setPen(QtGui.QColor(LABEL_TEXT))
    p.drawText(rect, QtCore.Qt.AlignCenter, text)
    p.restore()


def label_image(text: str, ratio: float = 1.0) -> QtGui.QImage:
    rect = label_rect(text, QtCore.QPointF(0, 0), ratio)
    w, h = int(math.ceil(rect.width())) + 2, int(math.ceil(rect.height())) + 2
    img = QtGui.QImage(w, h, QtGui.QImage.Format_RGBA8888)
    img.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(img)
    paint_label(p, QtCore.QRectF(1, 1, rect.width(), rect.height()), text, ratio)
    p.end()
    return img


def _icon_path(kind: str, s: float) -> QtGui.QPainterPath:
    """24 の格子で描くアイコン (s = 1 格子の大きさ)。"""
    path = QtGui.QPainterPath()
    if kind == MEASURE:
        # 斜めに置いた定規と目盛り
        t = QtGui.QTransform()
        t.translate(12 * s, 12 * s)
        t.rotate(-45)
        body = QtGui.QPainterPath()
        body.addRoundedRect(QtCore.QRectF(-10 * s, -3.6 * s, 20 * s, 7.2 * s), 1.2 * s, 1.2 * s)
        for i, x in enumerate(np.linspace(-6.5, 6.5, 6)):
            length = 3.0 if i % 2 == 0 else 1.8
            body.moveTo(x * s, -3.6 * s)
            body.lineTo(x * s, (-3.6 + length) * s)
        path.addPath(t.map(body))
    else:
        # カメラ (保存した視点)
        path.addRoundedRect(QtCore.QRectF(3 * s, 7.5 * s, 18 * s, 12 * s), 2 * s, 2 * s)
        path.moveTo(8.5 * s, 7.5 * s)
        path.lineTo(10 * s, 5 * s)
        path.lineTo(14 * s, 5 * s)
        path.lineTo(15.5 * s, 7.5 * s)
        path.addEllipse(QtCore.QPointF(12 * s, 13.5 * s), 3.4 * s, 3.4 * s)
    return path


def button_image(kind: str, active: bool, hover: bool, px: int = 96) -> QtGui.QImage:
    """キューブの下のボタン。押している (計測中) ときは強調色で塗る。"""
    img = QtGui.QImage(px, px, QtGui.QImage.Format_RGBA8888)
    img.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    s = px / 24.0
    if active:
        fill, border, icon = QtGui.QColor(ACCENT), QtGui.QColor(ACCENT), "#ffffff"
        if hover:
            fill = fill.lighter(115)
    else:
        fill = QtGui.QColor(48, 53, 63, 235) if hover else QtGui.QColor(26, 29, 35, 215)
        border = QtGui.QColor("#4a505c" if hover else "#383d48")
        icon = "#ffffff" if hover else "#c3c9d3"
    pen = QtGui.QPen(border)
    pen.setWidthF(1.2 * s)
    p.setPen(pen)
    p.setBrush(fill)
    p.drawRoundedRect(QtCore.QRectF(0.8 * s, 0.8 * s, 22.4 * s, 22.4 * s), 4.5 * s, 4.5 * s)
    pen = QtGui.QPen(QtGui.QColor(icon), 1.6 * s, QtCore.Qt.SolidLine,
                     QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(QtCore.Qt.NoBrush)
    p.translate(2.4 * s, 2.4 * s)          # アイコンは 24 格子の 0.8 倍の大きさで真ん中に
    p.scale(0.8, 0.8)
    p.drawPath(_icon_path(kind, s))
    p.end()
    return img


def _rgb(color: str) -> tuple[float, float, float]:
    c = QtGui.QColor(color)
    return c.redF(), c.greenF(), c.blueF()


def _matrix(m: vtk.vtkMatrix4x4) -> np.ndarray:
    return np.array([[m.GetElement(r, c) for c in range(4)] for r in range(4)])


def _quad(x0, y0, x1, y1) -> vtk.vtkPolyData:
    """テクスチャを貼る四角 (点の座標はそのまま、テクスチャ座標は 0..1)。"""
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


# ============================================================================
# 3D の計測
# ============================================================================
class Anchor:
    """クリックした点。サーフェスに付いて動くよう、そのアクタの座標でも覚えておく。"""

    def __init__(self, world, actor=None):
        self.world = np.asarray(world, float)
        self.actor = actor
        self.local = None
        if actor is not None:
            inv = np.linalg.inv(_matrix(actor.GetMatrix()))
            self.local = (inv @ np.append(self.world, 1.0))[:3]

    def position(self, renderer) -> np.ndarray:
        """いまの位置。アクタが消えていたら (作り直されたら) 最後に分かっていた位置。"""
        if self.actor is not None and renderer.HasViewProp(self.actor):
            self.world = (_matrix(self.actor.GetMatrix()) @ np.append(self.local, 1.0))[:3]
        return self.world


class Measure3D:
    """3D ビューの計測、キューブの下のボタン、名前付きビューへの移動 (アニメーション)。"""

    def __init__(self, viewer3d, cube=None):
        self.viewer = viewer3d
        self.cube = cube
        self.interactor = viewer3d.interactor
        self.window = self.interactor.GetRenderWindow()
        self.style = self.interactor.GetInteractorStyle()
        self.active = False
        self.measurements: list[tuple[Anchor, Anchor]] = []
        self.pending: Anchor | None = None
        self.on_button = None             # ボタンを押したときに呼ぶ (名前を受け取る)
        self.on_change = None             # 計測が増えたり消えたりしたときに呼ぶ
        self._press = None                # 計測中に押した場所 (まだクリックかドラッグか分からない)
        self._dragging = False
        self._pressed_button = None
        self._hover_button = None
        self._cursor = None
        self._labels: list[vtk.vtkTexturedActor2D] = []
        self._label_cache: dict[tuple[str, float], vtk.vtkTexture] = {}
        self._locators: dict[int, tuple[int, vtk.vtkAbstractCellLocator]] = {}
        self._flight = None

        # 線・点・札を描くレンダラー
        self.overlay = vtk.vtkRenderer()
        self.overlay.InteractiveOff()
        self.overlay.SetLayer(2)
        self._lines = vtk.vtkPolyData()
        self._dots = vtk.vtkPolyData()
        self._rings = vtk.vtkPolyData()
        self._band = vtk.vtkPolyData()
        self._outline = self._add_2d(self._lines, OUTLINE_COLOR, 0.75)
        self._line = self._add_2d(self._lines, MEASURE_COLOR, 1.0)
        self._band_actor = self._add_2d(self._band, MEASURE_COLOR, 0.7)
        self._ring_actor = self._add_2d(self._rings, OUTLINE_COLOR, 0.85)
        self._dot_actor = self._add_2d(self._dots, MEASURE_COLOR, 1.0)

        # キューブの下のボタン
        self.buttons = vtk.vtkRenderer()
        self.buttons.InteractiveOff()
        self.buttons.SetLayer(2)
        self._button_tex = {(kind, a, h): _texture(button_image(kind, a, h))
                            for kind in (MEASURE, VIEWS) for a in (False, True)
                            for h in (False, True)}
        span = BUTTON / (2 * BUTTON + BUTTON_GAP)
        self._button_actors = {}
        for kind, (x0, x1) in ((MEASURE, (0.0, span)), (VIEWS, (1.0 - span, 1.0))):
            coord = vtk.vtkCoordinate()
            coord.SetCoordinateSystemToNormalizedViewport()
            mapper = vtk.vtkPolyDataMapper2D()
            mapper.SetInputData(_quad(x0, 0.0, x1, 1.0))
            mapper.SetTransformCoordinate(coord)
            actor = vtk.vtkTexturedActor2D()
            actor.SetMapper(mapper)
            self.buttons.AddViewProp(actor)
            self._button_actors[kind] = actor
        self._update_buttons()


        # ボタンはイベントの処理を終えてから動かす (メニューを開くと閉じるまで戻らないため)。
        # 3D ビューの子にして、ウィンドウと一緒に消えるようにする
        self._button_timer = QtCore.QTimer(viewer3d)
        self._button_timer.setSingleShot(True)
        self._button_timer.setInterval(0)
        self._button_timer.timeout.connect(self._fire_button)
        self._queued_button = None

        self.timer = QtCore.QTimer(viewer3d)
        self.timer.setInterval(15)
        self.timer.timeout.connect(self._step)
        self.clock = QtCore.QElapsedTimer()

        self._observers: list[tuple[object, int]] = []
        self._forward: dict[str, bool] = {}
        self._layers = self.window.GetNumberOfLayers()
        try:
            self._attach()
        except Exception:
            self.detach()
            raise

    # -- つなぐ・外す --------------------------------------------------------
    def _observe(self, obj, event: str, callback, priority: float = 0.0) -> int:
        tag = obj.AddObserver(event, callback, priority)
        self._observers.append((obj, tag))
        return tag

    def _attach(self):
        if self._layers < 3:
            self.window.SetNumberOfLayers(3)
        self.window.AddRenderer(self.overlay)
        self.window.AddRenderer(self.buttons)
        if self.cube is not None and self.window.HasRenderer(self.cube.renderer):
            # 同じレイヤーは足した順に描くので、キューブを最後に描くよう付け直す
            self.window.RemoveRenderer(self.cube.renderer)
            self.window.AddRenderer(self.cube.renderer)
        self._observe(self.viewer.renderer, "StartEvent", self._sync)
        # 操作スタイルに付けた監視は元の処理の代わりに呼ばれる。ほかに誰も監視して
        # いなければ (ビューキューブが無いとき)、自分のものでないイベントは自分で元に渡す
        for event in ("LeftButtonPressEvent", "LeftButtonReleaseEvent", "MouseMoveEvent",
                      "LeaveEvent"):
            self._forward[event] = not self.style.HasObserver(event)
        # 押す・離すはキューブより先に受け (自分のものなら後ろに渡さない)、
        # 動かすはキューブの後に受ける (カーソルの形を最後に決めるため)
        self._press_tag = self._observe(self.style, "LeftButtonPressEvent", self._on_press, 1.0)
        self._release_tag = self._observe(self.style, "LeftButtonReleaseEvent",
                                          self._on_release, 1.0)
        self._observe(self.style, "MouseMoveEvent", self._on_move, -1.0)
        self._observe(self.style, "LeaveEvent", self._on_leave, -1.0)
        iren = self.window.GetInteractor()
        for event in ("LeftButtonPressEvent", "RightButtonPressEvent", "MiddleButtonPressEvent",
                      "MouseWheelForwardEvent", "MouseWheelBackwardEvent"):
            self._observe(iren, event, self.cancel_flight, 1.0)

    def detach(self):
        """3D ビューから外す (終了時、または作る途中で失敗したとき)。"""
        self.timer.stop()
        self._button_timer.stop()
        self._queued_button = None
        self._release_picks()
        self._flight = None
        for obj, tag in self._observers:
            try:
                obj.RemoveObserver(tag)
            except Exception:                          # noqa: BLE001
                pass
        self._observers = []
        try:
            for ren in (self.overlay, self.buttons):
                if self.window.HasRenderer(ren):
                    self.window.RemoveRenderer(ren)
            if self.window.GetNumberOfLayers() != self._layers and (
                    self.cube is None or not self.window.HasRenderer(self.cube.renderer)):
                self.window.SetNumberOfLayers(self._layers)
        except Exception:                              # noqa: BLE001
            pass

    def _add_2d(self, poly, color: str, opacity: float) -> vtk.vtkActor2D:
        mapper = vtk.vtkPolyDataMapper2D()
        mapper.SetInputData(poly)
        actor = vtk.vtkActor2D()
        actor.SetMapper(mapper)
        prop = actor.GetProperty()
        prop.SetColor(*_rgb(color))
        prop.SetOpacity(opacity)
        self.overlay.AddViewProp(actor)
        return actor

    # -- 描画のたびに --------------------------------------------------------
    def _pixel_ratio(self) -> float:
        """VTK の座標は実ピクセル (Retina では論理ピクセルの 2 倍)。"""
        try:
            return float(self.interactor.devicePixelRatioF())
        except Exception:                              # noqa: BLE001
            return 1.0

    def _display(self, world) -> np.ndarray | None:
        """世界座標の点の画面上の位置 (VTK の向き、下が 0)。カメラの後ろなら None。"""
        cam = self.viewer.renderer.GetActiveCamera()
        if np.dot(np.asarray(world) - np.asarray(cam.GetPosition()),
                  np.asarray(cam.GetDirectionOfProjection())) <= 0:
            return None
        ren = self.viewer.renderer
        ren.SetWorldPoint(*world, 1.0)
        ren.WorldToDisplay()
        return np.asarray(ren.GetDisplayPoint()[:2], float)

    def _sync(self, *_):
        """ボタンの置き場所と、線・点・札の画面上の位置を描く前に決め直す。"""
        self._prune()
        w, h = self.window.GetSize()
        if w <= 0 or h <= 0:
            return
        ratio = self._pixel_ratio()
        self._place_buttons(w, h, ratio)

        segments = []
        for a, b in self.measurements:
            if not (self._shown(a) and self._shown(b)):
                continue                   # 計測は残し、見えていない間は描かない
            pa, pb = a.position(self.viewer.renderer), b.position(self.viewer.renderer)
            da, db = self._display(pa), self._display(pb)
            if da is not None and db is not None:
                segments.append((da, db, format_mm(float(np.linalg.norm(pb - pa)))))
        ends = [p for da, db, _ in segments for p in (da, db)]
        if self.pending is not None and self._shown(self.pending):
            dp = self._display(self.pending.position(self.viewer.renderer))
            if dp is not None:
                ends.append(dp)
        self._set_lines(self._lines, [(da, db) for da, db, _ in segments])
        self._set_dots(self._dots, ends, DOT_RADIUS * ratio)
        self._set_dots(self._rings, ends, (DOT_RADIUS + 1.5) * ratio)
        for actor, width in ((self._outline, LINE_WIDTH + 2.5), (self._line, LINE_WIDTH),
                             (self._band_actor, 1.5)):
            actor.GetProperty().SetLineWidth(width * ratio)
        self._sync_labels(segments, ratio)

    def button_rect(self, view_w: float, view_h: float) -> tuple:
        """キューブの下のボタンの四角 (論理ピクセル、左上が 0)。button_rect() を参照。"""
        return button_rect(view_w, view_h, self.cube is not None)

    def _place_buttons(self, w: int, h: int, ratio: float):
        x, y, bw, bh = (v * ratio for v in self.button_rect(w / ratio, h / ratio))
        x0, top = x, h - y                 # VTK の向き (下が 0) に直す
        y0 = top - bh
        self.buttons.SetViewport(max(0.0, x0 / w), max(0.0, y0 / h),
                                 min(1.0, (x0 + bw) / w), min(1.0, top / h))

    @staticmethod
    def _set_lines(poly: vtk.vtkPolyData, segments):
        points = vtk.vtkPoints()
        lines = vtk.vtkCellArray()
        for a, b in segments:
            i = points.InsertNextPoint(a[0], a[1], 0)
            j = points.InsertNextPoint(b[0], b[1], 0)
            lines.InsertNextCell(2, [i, j])
        poly.SetPoints(points)
        poly.SetLines(lines)
        poly.Modified()

    @staticmethod
    def _set_dots(poly: vtk.vtkPolyData, centers, radius: float, sides: int = 20):
        points = vtk.vtkPoints()
        polys = vtk.vtkCellArray()
        angles = np.linspace(0, 2 * np.pi, sides, endpoint=False)
        for c in centers:
            ids = [points.InsertNextPoint(c[0] + radius * np.cos(a), c[1] + radius * np.sin(a), 0)
                   for a in angles]
            polys.InsertNextCell(len(ids), ids)
        poly.SetPoints(points)
        poly.SetPolys(polys)
        poly.Modified()

    def _label_texture(self, text: str, ratio: float):
        key = (text, ratio)
        if key not in self._label_cache:
            if len(self._label_cache) > 256:
                self._label_cache.clear()
            img = label_image(text, ratio)
            self._label_cache[key] = (_texture(img), img.width(), img.height())
        return self._label_cache[key]

    def _sync_labels(self, segments, ratio: float):
        while len(self._labels) < len(segments):
            actor = vtk.vtkTexturedActor2D()
            actor.SetMapper(vtk.vtkPolyDataMapper2D())
            self.overlay.AddViewProp(actor)
            self._labels.append(actor)
        for i, actor in enumerate(self._labels):
            if i >= len(segments):
                actor.VisibilityOff()
                continue
            da, db, text = segments[i]
            tex, w, h = self._label_texture(text, ratio)
            c = (da + db) / 2 + label_offset(da, db, (w, h), 6 * ratio)
            x0, y0 = int(round(c[0] - w / 2)), int(round(c[1] - h / 2))
            actor.GetMapper().SetInputData(_quad(0, 0, w, h))
            actor.SetTexture(tex)
            actor.SetDisplayPosition(x0, y0)
            actor.VisibilityOn()

    # -- 計測 -----------------------------------------------------------------
    def set_active(self, on: bool):
        on = bool(on)
        if on == self.active:
            return
        self.active = on
        if not on:
            self.clear()
        self._press = None
        self._dragging = False
        self._update_buttons()
        self._update_cursor()
        self.viewer.render()

    def clear(self):
        self.measurements = []
        self.pending = None
        self._band.Initialize()
        self._band.Modified()
        self._release_picks()
        self.viewer.render()
        self._changed()

    def _release_picks(self):
        """拾う対象と面の索引を手放す (消えたメッシュを持ち続けないように)。"""
        self._locators = {}

    @staticmethod
    def _shown(anchor: Anchor) -> bool:
        """点を置いたサーフェスがいま見えているか (別のシリーズのプレビュー中は隠れる)。"""
        return anchor.actor is None or bool(anchor.actor.GetVisibility())

    def _alive(self, anchor: Anchor) -> bool:
        return anchor.actor is None or self.viewer.renderer.HasViewProp(anchor.actor)

    def _prune(self):
        """サーフェスが消えた・作り直された (別のシリーズに替わった) 計測を捨てる。"""
        keep = [(a, b) for a, b in self.measurements if self._alive(a) and self._alive(b)]
        pending = self.pending if self.pending is None or self._alive(self.pending) else None
        if len(keep) == len(self.measurements) and pending is self.pending:
            if self._locators:
                inputs = {id(a.GetMapper().GetInput()) for a in self._surface_actors()
                          if a.GetMapper() is not None}
                if any(key not in inputs for key in self._locators):
                    self._release_picks()
            return
        self.measurements, self.pending = keep, pending
        if pending is None:
            self._band.Initialize()
            self._band.Modified()
        self._release_picks()
        self._changed()

    def _changed(self):
        if self.on_change is not None:
            self.on_change()

    def _surface_actors(self) -> list:
        actors = getattr(self.viewer, "_actors", None)
        if isinstance(actors, dict):
            found = list(actors.values())
        else:
            coll = self.viewer.renderer.GetActors()
            found = [coll.GetItemAsObject(i) for i in range(coll.GetNumberOfItems())]
        return [a for a in found if a.GetVisibility() and a.GetPickable()]

    def _locator(self, data) -> vtk.vtkAbstractCellLocator | None:
        """大きなメッシュでもクリックがすぐ当たるよう、面の索引を作っておく。"""
        if not isinstance(data, vtk.vtkDataSet) or data.GetNumberOfCells() < 5000:
            return None
        key = id(data)
        cached = self._locators.get(key)
        if cached is not None and cached[0] == data.GetMTime() and cached[2] is data:
            return cached[1]
        loc = vtk.vtkStaticCellLocator()
        loc.SetDataSet(data)
        loc.BuildLocator()
        self._locators[key] = (data.GetMTime(), loc, data)
        return loc

    def pick(self, x: int, y: int):
        """画面上の点 (VTK の向き) にあるサーフェスの点。無ければ None。"""
        actors = self._surface_actors()
        if not actors:
            return None
        # 拾うたびに作り直す (前に拾ったアクタやメッシュを持ち続けないように)
        picker = vtk.vtkCellPicker()
        picker.SetTolerance(0.0005)
        picker.PickFromListOn()
        alive = set()
        for actor in actors:
            picker.AddPickList(actor)
            data = actor.GetMapper().GetInput() if actor.GetMapper() else None
            loc = self._locator(data)
            if loc is not None:
                picker.AddLocator(loc)
                alive.add(id(data))
        self._locators = {k: v for k, v in self._locators.items() if k in alive}
        if not picker.Pick(x, y, 0, self.viewer.renderer):
            return None
        return Anchor(picker.GetPickPosition(), picker.GetActor())

    def click(self, x: int, y: int) -> bool:
        """計測中のクリック。点を置けたら True。"""
        anchor = self.pick(x, y)
        if anchor is None:
            return False
        if self.pending is None or not self._shown(self.pending):
            self.pending = anchor          # 1 点目が隠れていたら、置き直す
        else:
            first, self.pending = self.pending, None
            if np.linalg.norm(anchor.world - first.world) > 1e-6:
                self.measurements.append((first, anchor))
            self._band.Initialize()
            self._band.Modified()
        self._changed()
        self.viewer.render()
        return True

    # -- マウス ---------------------------------------------------------------
    def _abort(self, tag: int, on: bool):
        cmd = self.style.GetCommand(tag)
        if cmd is not None:
            cmd.SetAbortFlag(1 if on else 0)

    def button_at(self, x: int, y: int):
        if not self.buttons.IsInViewport(x, y):
            return None
        x0, _, x1, _ = self.buttons.GetViewport()
        w, _ = self.window.GetSize()
        nx = (x - x0 * w) / max(1.0, (x1 - x0) * w)
        span = BUTTON / (2 * BUTTON + BUTTON_GAP)
        if nx <= span:
            return MEASURE
        if nx >= 1.0 - span:
            return VIEWS
        return None                    # 2 つのボタンのすき間

    def _fire_button(self):
        button, self._queued_button = self._queued_button, None
        if button is not None and self.on_button is not None:
            self.on_button(button)

    def _cube_hit(self, x: int, y: int) -> bool:
        try:
            return self.cube is not None and self.cube.hit(x, y) is not None
        except Exception:                              # noqa: BLE001
            return False

    def _on_press(self, *_):
        x, y = self.interactor.GetEventPosition()
        self._press = None
        self._dragging = False
        button = self.button_at(x, y)
        if button is not None:
            self._pressed_button = button
            self._abort(self._press_tag, True)
            return
        self._pressed_button = None
        if self.active and not self._cube_hit(x, y):
            if self.cube is not None:
                self.cube.cancel()
            self._press = (x, y)
            self._abort(self._press_tag, True)
            return
        self._abort(self._press_tag, False)
        if self._forward["LeftButtonPressEvent"]:
            self.style.OnLeftButtonDown()

    def _on_release(self, *_):
        x, y = self.interactor.GetEventPosition()
        if self._pressed_button is not None:
            button, self._pressed_button = self._pressed_button, None
            self._abort(self._release_tag, True)
            if self.button_at(x, y) == button:
                self._queued_button = button
                self._button_timer.start()
            return
        if self._press is not None and not self._dragging:
            press, self._press = self._press, None
            self._abort(self._release_tag, True)
            # 動かした分の移動イベントが届かなかったときも、離した場所で見分ける
            if math.hypot(x - press[0], y - press[1]) <= DRAG_PX * self._pixel_ratio():
                self.click(x, y)
            return
        self._press = None
        self._dragging = False
        self._abort(self._release_tag, False)
        if self._forward["LeftButtonReleaseEvent"]:
            self.style.OnLeftButtonUp()

    def _on_move(self, *_):
        x, y = self.interactor.GetEventPosition()
        started = False
        if self._press is not None and not self._dragging:
            ratio = self._pixel_ratio()
            if math.hypot(x - self._press[0], y - self._press[1]) > DRAG_PX * ratio:
                # クリックではなくドラッグだった: 元の回転をここから始める
                self._dragging = True
                self.style.OnLeftButtonDown()
                started = True
        # ビューキューブがいれば、この移動はもう (回転の前に) 元に渡されている。
        # 回転を始めた移動だけは、ここでもう一度渡して回し始める
        if self._forward["MouseMoveEvent"] or started:
            self.style.OnMouseMove()
        busy = self.style.GetState() != 0
        self._set_hover_button(None if busy else self.button_at(x, y))
        self._update_band(x, y, busy)
        self._update_cursor(x, y)

    def _on_leave(self, *_):
        self._set_hover_button(None)
        if self.pending is not None:
            self._band.Initialize()
            self._band.Modified()
            self.viewer.render()
        if self._forward["LeaveEvent"]:
            self.style.OnLeave()

    def _update_band(self, x: int, y: int, busy: bool):
        """1 点目を置いたあと、その点からマウスまで細い線を引いておく。"""
        if self.pending is None:
            return
        start = None if busy or not self._shown(self.pending) \
            or self._cube_hit(x, y) or self.button_at(x, y) else \
            self._display(self.pending.position(self.viewer.renderer))
        self._set_lines(self._band, [] if start is None else [(start, (x, y))])
        if not busy:                   # 回している最中は回転のほうが描き直す
            self.viewer.render()

    def _set_hover_button(self, button):
        if button == self._hover_button:
            return
        self._hover_button = button
        self._update_buttons()
        if button is None:
            QtWidgets.QToolTip.hideText()
        else:
            QtWidgets.QToolTip.showText(QtGui.QCursor.pos(), BUTTON_TIPS[button], self.interactor)
        self.viewer.render()

    def _update_cursor(self, x: int | None = None, y: int | None = None):
        if x is None:
            shape = QtCore.Qt.ArrowCursor
        elif self.button_at(x, y) is not None or self._cube_hit(x, y):
            shape = QtCore.Qt.PointingHandCursor
        elif self.active:
            shape = QtCore.Qt.CrossCursor
        else:
            shape = QtCore.Qt.ArrowCursor
        if self.interactor.cursor().shape() != shape:
            self.interactor.setCursor(QtGui.QCursor(shape))

    def _update_buttons(self):
        for kind, actor in self._button_actors.items():
            active = kind == MEASURE and self.active
            actor.SetTexture(self._button_tex[(kind, active, self._hover_button == kind)])

    def button_global_pos(self, kind: str) -> QtCore.QPoint:
        """ボタンの左下 (メニューを出す場所) の画面座標。"""
        x0, y0, x1, _ = self.buttons.GetViewport()
        w, h = self.window.GetSize()
        ratio = self._pixel_ratio()
        span = BUTTON / (2 * BUTTON + BUTTON_GAP)
        left = x0 if kind == MEASURE else x0 + (x1 - x0) * (1 - span)
        local = QtCore.QPoint(int(left * w / ratio), int((h - y0 * h) / ratio) + 2)
        return self.interactor.mapToGlobal(local)

    # -- 名前付きビューへ移る -------------------------------------------------
    def fly_to(self, state: dict):
        """保存した視点へ、ビューキューブと同じ速さで滑らかに移る。"""
        if self.cube is not None:
            self.cube.cancel()
        start = clean_camera(self.viewer.save_camera())
        end = clean_camera(state)
        if start is None or end is None:
            return
        self._flight = (start, end)
        self.clock.start()
        self.timer.start()
        self._step()

    def stop_flight(self):
        """移り終えた視点まで一気に進める。"""
        if self._flight is not None:
            self.timer.stop()
            self._finish_flight()

    def cancel_flight(self, *_):
        """いまの視点のまま、移るのをやめる。"""
        self.timer.stop()
        self._flight = None

    def _step(self):
        if self._flight is None:
            self.timer.stop()
            return
        t = self.clock.elapsed() / DURATION_MS
        if t >= 1.0:
            self.timer.stop()
            self._finish_flight()
            return
        start, end = self._flight
        self._apply_camera(interpolate_camera(start, end, ease(t)))

    def _finish_flight(self):
        flight, self._flight = self._flight, None
        if flight is not None:
            self._apply_camera(flight[1])

    def _apply_camera(self, state: dict):
        cam = self.viewer.renderer.GetActiveCamera()
        cam.SetFocalPoint(*state["focal_point"])
        cam.SetPosition(*state["position"])
        cam.SetViewUp(*state["view_up"])
        cam.SetParallelScale(state["parallel_scale"])
        cam.SetViewAngle(state["view_angle"])
        cam.OrthogonalizeViewUp()
        self.viewer.renderer.ResetCameraClippingRange()
        self.viewer.render()


# ============================================================================
# 2D 断面の計測
# ============================================================================
class _SliceOverlay(QtWidgets.QWidget):
    """断面の画像の上に重ねて計測を描く、透明でクリックを通す部品。"""

    def __init__(self, owner: "Measure2D", key, canvas: QtWidgets.QLabel):
        super().__init__(canvas)
        self.owner = owner
        self.key = key
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground)
        self.setGeometry(canvas.rect())

    def paintEvent(self, _event):                      # noqa: N802
        self.owner.paint(self, self.key)


class Measure2D(QtCore.QObject):
    """2D 断面 (元コードの Viewer2D と、4 分割の断面) で 2 点の距離を測る。

    断面の画像 (キャンバス) ごとに、キーで見分ける。元の viewer2d のキャンバスは
    軸の番号 (0, 1, 2)、あとから足したもの (4 分割) は (名前, 軸) をキーにする。
    計測は断面の上の mm の座標 (軸、断面の位置、面内の 2 点) で持つので、どの
    キャンバスで測ったかによらず、同じ断面 (向きと位置) を出しているキャンバスには
    すべて出る。4 分割の Axial で測った計測は、3D + 断面に戻して同じ断面を出せば
    そこにも出る (逆も同じ)。別の断面に動かすと出さず、戻すとまた出る。
    画素が何 mm かは、キャンバスごとに、その画像を描いた Viewer2D の範囲から求める。
    """

    def __init__(self, viewer2d):
        super().__init__(viewer2d)
        self.viewer = viewer2d
        self.active = False
        self.on_change = None
        self.measurements: list[dict] = []
        self.pending: dict | None = None
        self.cursor_at: tuple[object, QtCore.QPointF] | None = None
        self.canvases: dict = {}
        self.sliders: dict = {}
        self.axes: dict = {}               # キー -> 断面の軸
        self.viewers: dict = {}            # キー -> その画像を描く Viewer2D
        self.overlays: dict = {}
        # 画像ごとの (断面の位置, 面内の範囲, 幅, 高さ)。画像を置いたときに覚える。
        # 元コードは描き直しに失敗すると前の画像を残すので、今のボリュームから
        # 計算し直すと、残った画像と食い違う
        self.geometry: dict = {}
        self._detached = False
        self.add_viewer(viewer2d)

    def add_viewer(self, viewer, name=None, axes=None) -> list:
        """Viewer2D のキャンバスで測れるようにする。足したキャンバスのキーを返す。

        name を付けると (name, 軸) をキーにする (元の viewer2d と見分けるため)。
        axes を渡すと、その軸のキャンバスだけを使う (4 分割の断面は 1 面しか描かない)。
        """
        ref = weakref.ref(self)
        keys = []
        for axis, canvas in viewer._canvases.items():
            if axes is not None and axis not in axes:
                continue
            key = axis if name is None else (name, axis)
            if key in self.canvases:
                raise ValueError(f"キャンバス {key!r} はもう足してあります")
            self.canvases[key] = canvas
            self.sliders[key] = viewer._sliders[axis]
            self.axes[key] = axis
            self.viewers[key] = viewer
            self.overlays[key] = _SliceOverlay(self, key, canvas)
            self.overlays[key].show()
            canvas.installEventFilter(self)
            canvas.set_image = self._wrap_set_image(ref, key, canvas.set_image)
            # キャンバス (や重ねた部品) が先に消えたら、もう触らないよう外す
            for obj in (canvas, self.overlays[key]):
                obj.destroyed.connect(lambda *_, k=key: (ref() is not None
                                                         and ref()._forget(k)))
            if self.active:
                canvas.setMouseTracking(True)
                canvas.setCursor(QtCore.Qt.CrossCursor)
            keys.append(key)
        mine = tuple(keys)

        # ボリュームが替わったら (別のシリーズ、セッションの読み込み) 計測は意味を失う
        set_volumes, clear = viewer.set_volumes, viewer.clear

        def wrapped_set_volumes(fixed, moving, *args, **kwargs):
            tool = ref()
            if tool is not None and not tool._detached \
                    and (fixed is not getattr(viewer, "_fixed", None)
                         or moving is not getattr(viewer, "_moving", None)):
                tool.clear()
                # 今ある画像は前のボリュームのもの。描き直しに失敗するとそのまま残るので、
                # 新しい画像が置かれるまで測れないようにする (別のシリーズどうしを結ばない)
                for key in mine:
                    tool.geometry.pop(key, None)
            return set_volumes(fixed, moving, *args, **kwargs)

        def wrapped_clear(*args, **kwargs):
            tool = ref()
            if tool is not None and not tool._detached:
                tool.clear()
            return clear(*args, **kwargs)

        viewer.set_volumes = wrapped_set_volumes
        viewer.clear = wrapped_clear
        return keys

    def detach(self):
        """キャンバスから外す (ウィンドウを閉じるとき)。

        閉じる途中で部品が先に消えても、残ったキャンバスのイベントや描画が
        消えた部品に触らないようにする (PyQt の例外はアプリごと落とす)。
        """
        if self._detached:
            return
        self._detached = True
        self.measurements = []
        self.pending = None
        self.cursor_at = None
        for key, canvas in list(self.canvases.items()):
            try:
                canvas.removeEventFilter(self)
                canvas.setMouseTracking(False)
                canvas.unsetCursor()
            except RuntimeError:                       # もう消えた部品
                pass
            try:
                self.overlays[key].hide()
            except RuntimeError:
                pass
        self.canvases, self.sliders, self.axes, self.viewers = {}, {}, {}, {}
        self.overlays, self.geometry = {}, {}
        self.on_change = None

    def _forget(self, key):
        """消えたキャンバスを外す (Qt が部品を消したとき)。"""
        overlay = self.overlays.pop(key, None)
        for table in (self.canvases, self.sliders, self.axes, self.viewers, self.geometry):
            table.pop(key, None)
        if self.cursor_at is not None and self.cursor_at[0] == key:
            self.cursor_at = None
        if overlay is not None:
            try:
                overlay.hide()
            except RuntimeError:                       # 重ねた部品も消えている
                pass

    @staticmethod
    def _wrap_set_image(ref, key, original):
        def set_image(image, *args, **kwargs):
            tool = ref()
            if tool is not None and not tool._detached:
                tool._remember(key, image)
            return original(image, *args, **kwargs)
        return set_image

    def _remember(self, key, image):
        """元コードの refresh() が置こうとしている画像の、断面での位置と範囲を覚える。"""
        from app.core import resample
        if key not in self.canvases:
            return
        self.geometry[key] = None
        if image is None or image.isNull():
            return
        try:
            bounds = getattr(self.viewers[key], "_bounds", None)
            if bounds is None:
                return
            axis = self.axes[key]
            frac = self.sliders[key].value() / 100.0
            position = float(bounds[0][axis] + (bounds[1][axis] - bounds[0][axis]) * frac)
            self.geometry[key] = (position, resample.plane_extent(bounds, axis),
                                  image.width(), image.height())
        except Exception:                              # noqa: BLE001
            log.debug("断面の位置を覚えられませんでした", exc_info=True)

    # -- 断面と画像の対応 -----------------------------------------------------
    def slice_info(self, key):
        """(断面の位置 mm, 面内の範囲, 画像の幅, 高さ)。表示していなければ None。"""
        canvas = self.canvases.get(key)
        image = getattr(canvas, "_pixmap", None)
        if canvas is None or image is None or image.isNull():
            return None
        info = self.geometry.get(key)
        if info is None or (info[2], info[3]) != (image.width(), image.height()):
            return None
        return info

    @staticmethod
    def image_rect(canvas: QtWidgets.QLabel) -> QtCore.QRectF | None:
        """画像が実際に描かれている四角 (QLabel は縮めた画像を真ん中に置く)。"""
        shown = canvas.pixmap() if canvas is not None else None
        if shown is None or shown.isNull():
            return None
        size = QtCore.QSizeF(shown.size()) / max(shown.devicePixelRatioF(), 1e-6)
        area = QtCore.QRectF(canvas.contentsRect())
        return QtCore.QRectF(area.center().x() - size.width() / 2,
                             area.center().y() - size.height() / 2,
                             size.width(), size.height())

    def to_plane(self, key, pos: QtCore.QPointF):
        info = self.slice_info(key)
        rect = self.image_rect(self.canvases.get(key))
        if info is None or rect is None or not rect.contains(pos):
            return None
        position, extent, w, h = info
        fx = (pos.x() - rect.x()) / rect.width()
        fy = (pos.y() - rect.y()) / rect.height()
        return position, canvas_to_plane(fx, fy, w, h, extent)

    def to_canvas(self, key, uv, info=None, rect=None) -> QtCore.QPointF | None:
        info = info or self.slice_info(key)
        rect = rect or self.image_rect(self.canvases.get(key))
        if info is None or rect is None:
            return None
        _, extent, w, h = info
        fx, fy = plane_to_canvas(uv[0], uv[1], w, h, extent)
        return QtCore.QPointF(rect.x() + fx * rect.width(), rect.y() + fy * rect.height())

    # -- 操作 ---------------------------------------------------------------
    def set_active(self, on: bool):
        self.active = bool(on)
        if not self.active:
            self.measurements = []
            self.pending = None
        self.cursor_at = None
        for canvas in self.canvases.values():
            canvas.setMouseTracking(self.active)
            if self.active:
                canvas.setCursor(QtCore.Qt.CrossCursor)
            else:
                canvas.unsetCursor()
        self._repaint()

    def clear(self):
        self.measurements = []
        self.pending = None
        self._repaint()
        if self.on_change is not None:
            self.on_change()

    def click(self, key, pos: QtCore.QPointF) -> bool:
        hit = self.to_plane(key, pos)
        if hit is None:
            return False
        axis = self.axes[key]
        position, uv = hit
        if self.pending is None or self.pending["axis"] != axis \
                or abs(self.pending["position"] - position) > POSITION_TOL:
            self.pending = {"axis": axis, "position": position, "a": uv}
        else:
            first, self.pending = self.pending, None
            if math.hypot(uv[0] - first["a"][0], uv[1] - first["a"][1]) > 1e-6:
                self.measurements.append({**first, "b": uv})
        if self.on_change is not None:
            self.on_change()
        self._repaint()
        return True

    def _repaint(self):
        for overlay in self.overlays.values():
            overlay.update()

    def eventFilter(self, obj, event):                 # noqa: N802
        key = next((k for k, c in self.canvases.items() if c is obj), None)
        if key is None:
            return False
        kind = event.type()
        if kind == QtCore.QEvent.Resize:
            self.overlays[key].setGeometry(obj.rect())
        elif not self.active:
            return False
        elif kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
            self.click(key, QtCore.QPointF(event.pos()))
            return True
        elif kind == QtCore.QEvent.MouseMove:
            self.cursor_at = (key, QtCore.QPointF(event.pos()))
            if self.pending is not None:
                self.overlays[key].update()
        elif kind == QtCore.QEvent.Leave:
            self.cursor_at = None
            self.overlays[key].update()
        return False

    # -- 描く -----------------------------------------------------------------
    def paint(self, widget: QtWidgets.QWidget, key):
        info = self.slice_info(key)
        rect = self.image_rect(self.canvases.get(key))
        if info is None or rect is None or (not self.measurements and self.pending is None):
            return
        axis = self.axes[key]
        position = info[0]
        here = [m for m in self.measurements
                if m["axis"] == axis and abs(m["position"] - position) <= POSITION_TOL]
        pending = self.pending if (self.pending is not None and self.pending["axis"] == axis
                                   and abs(self.pending["position"] - position)
                                   <= POSITION_TOL) else None
        if not here and pending is None:
            return
        p = QtGui.QPainter(widget)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setClipRect(rect)
        segments = []
        for m in here:
            a = self.to_canvas(key, m["a"], info, rect)
            b = self.to_canvas(key, m["b"], info, rect)
            dist = math.hypot(m["b"][0] - m["a"][0], m["b"][1] - m["a"][1])
            segments.append((a, b, format_mm(dist)))
        ends = [q for a, b, _ in segments for q in (a, b)]
        if pending is not None:
            start = self.to_canvas(key, pending["a"], info, rect)
            ends.append(start)
            if self.cursor_at is not None and self.cursor_at[0] == key:
                p.setPen(QtGui.QPen(QtGui.QColor(MEASURE_COLOR), 1.5, QtCore.Qt.DashLine))
                p.drawLine(start, self.cursor_at[1])
        for width, color in ((LINE_WIDTH + 2.5, OUTLINE_COLOR), (LINE_WIDTH, MEASURE_COLOR)):
            pen = QtGui.QPen(QtGui.QColor(color), width)
            pen.setCapStyle(QtCore.Qt.RoundCap)
            p.setPen(pen)
            for a, b, _ in segments:
                p.drawLine(a, b)
        p.setPen(QtCore.Qt.NoPen)
        for radius, color in ((DOT_RADIUS + 1.5, OUTLINE_COLOR), (DOT_RADIUS, MEASURE_COLOR)):
            p.setBrush(QtGui.QColor(color))
            for c in ends:
                p.drawEllipse(c, radius, radius)
        p.setClipping(False)
        for a, b, text in segments:
            # Qt は下向きが正なので、上向きのずれは y を反転して使う
            box = label_rect(text, QtCore.QPointF(0, 0))
            off = label_offset((a.x(), -a.y()), (b.x(), -b.y()), (box.width(), box.height()))
            center = QtCore.QPointF((a.x() + b.x()) / 2 + off[0], (a.y() + b.y()) / 2 - off[1])
            paint_label(p, label_rect(text, center), text)
        p.end()


# ============================================================================
# まとめ役: 表示メニュー、ショートカット、名前付きビューの保存
# ============================================================================
def view_menu(window: QtWidgets.QMainWindow) -> QtWidgets.QMenu:
    """「表示」メニュー (ほかの機能も使うので、あればそれを使い、無ければ作る)。"""
    for action in window.menuBar().actions():
        menu = action.menu()
        if menu is not None and action.text().replace("&", "") == VIEW_MENU_TITLE:
            return menu
    return window.menuBar().addMenu(VIEW_MENU_TITLE)


class MeasureController(QtCore.QObject):
    # セッションに保存される名前付きビューを利用者が変えた (保存・削除)。
    # 題名の未保存の印 (window_title.py) がこれを聞く。復元で取り込んだときは出さない
    session_changed = QtCore.pyqtSignal()

    def __init__(self, window, tool3d: Measure3D, tool2d: Measure2D | None):
        super().__init__(window)
        self.window = window
        self.tool3d = tool3d
        self.tool2d = tool2d
        self.views: list[dict] = self._load_views()

        self.action = QtWidgets.QAction("距離を測る", window)
        self.action.setCheckable(True)
        self.action.setShortcut(QtGui.QKeySequence("M"))
        self.action.setToolTip(BUTTON_TIPS[MEASURE])
        self.action.toggled.connect(self.set_active)
        self.clear_action = QtWidgets.QAction("計測を消す", window)
        self.clear_action.triggered.connect(self.clear)
        self.clear_action.setEnabled(False)

        self.escape = QtWidgets.QShortcut(QtGui.QKeySequence(QtCore.Qt.Key_Escape), window)
        self.escape.setContext(QtCore.Qt.WindowShortcut)
        self.escape.setEnabled(False)
        self.escape.activated.connect(lambda: self.action.setChecked(False))

        menu = view_menu(window)
        if menu.actions():
            menu.addSeparator()
        menu.addAction(self.action)
        menu.addAction(self.clear_action)
        self.views_menu = menu.addMenu("名前付きビュー")
        self.views_menu.aboutToShow.connect(lambda: self.populate(self.views_menu))

        tool3d.on_button = self.on_button
        tool3d.on_change = self._update_clear
        if tool2d is not None:
            tool2d.on_change = self._update_clear

    # -- 計測 -----------------------------------------------------------------
    def set_active(self, on: bool):
        if on:
            # 移動ハンドル (move_gizmo.py) をドラッグしている途中なら、動かさずに取り消す。
            # 計測中のハンドルは隠れて押せなくなる (MoveGizmo.measuring)
            gizmo = getattr(self.window, "move_gizmo", None)
            cancel = getattr(gizmo, "cancel_drag", None)
            if callable(cancel):
                cancel()
        self.tool3d.set_active(on)
        if self.tool2d is not None:
            self.tool2d.set_active(on)
        self.escape.setEnabled(bool(on))
        if self.action.isChecked() != bool(on):
            self.action.setChecked(bool(on))
        if on:
            self.window.statusBar().showMessage(
                "距離を測る: 2 点をクリックします (ドラッグで回転、Esc で終了)", 6000)
        else:
            self.window.statusBar().clearMessage()
        self._update_clear()

    def clear(self):
        self.tool3d.clear()
        if self.tool2d is not None:
            self.tool2d.clear()
        self._update_clear()

    def _update_clear(self):
        any_2d = self.tool2d is not None and bool(self.tool2d.measurements or self.tool2d.pending)
        self.clear_action.setEnabled(
            bool(self.tool3d.measurements or self.tool3d.pending) or any_2d)

    def on_button(self, kind: str):
        if kind == MEASURE:
            self.action.toggle()
            return
        menu = QtWidgets.QMenu(self.window)
        self.populate(menu)
        menu.exec_(self.tool3d.button_global_pos(VIEWS))
        menu.deleteLater()

    # -- 名前付きビュー -------------------------------------------------------
    def _settings(self):
        if hasattr(self.window, "_qsettings"):
            return self.window._qsettings()
        return QtCore.QSettings("head3Dv1", "head3Dv1")

    def _load_views(self) -> list[dict]:
        try:
            return clean_views(self._settings().value(SETTINGS_KEY))
        except Exception:                              # noqa: BLE001
            log.warning("名前付きビューを読み込めませんでした", exc_info=True)
            return []

    def _store_views(self):
        try:
            self._settings().setValue(SETTINGS_KEY, json.dumps(self.views, ensure_ascii=False))
        except Exception:                              # noqa: BLE001
            log.warning("名前付きビューを保存できませんでした", exc_info=True)

    def populate(self, menu: QtWidgets.QMenu):
        # clear() は addMenu で作った下のメニューを消さないので、自分で外して消す
        for sub in menu.findChildren(QtWidgets.QMenu, options=QtCore.Qt.FindDirectChildrenOnly):
            sub.setParent(None)
            sub.deleteLater()
        menu.clear()
        menu.addAction("現在の視点を保存…", self.save_current)
        if not self.views:
            return
        menu.addSeparator()
        for view in self.views:
            menu.addAction(view["name"], lambda v=view: self.go(v["name"]))
        menu.addSeparator()
        delete = menu.addMenu("削除")
        for view in self.views:
            delete.addAction(view["name"], lambda v=view: self.delete(v["name"]))

    def save_current(self):
        name, ok = QtWidgets.QInputDialog.getText(
            self.window, "視点を保存", "名前:", text=next_view_name(self.views))
        name = name.strip()
        if ok and name:
            self.save_view(name)

    def save_view(self, name: str) -> bool:
        camera = clean_camera(self.tool3d.viewer.save_camera())
        if camera is None or not name.strip():
            return False
        self._set_views(merge_views(self.views, [{"name": name.strip(), "camera": camera}]))
        return True

    def delete(self, name: str):
        self._set_views([v for v in self.views if v["name"] != name])

    def _set_views(self, views: list[dict]):
        """利用者の操作で一覧を変える。変わったときだけ保存し、知らせる。"""
        if views == self.views:
            return
        self.views = views
        self._store_views()
        self.session_changed.emit()

    def go(self, name: str) -> bool:
        view = next((v for v in self.views if v["name"] == name), None)
        if view is None:
            return False
        self.tool3d.fly_to(view["camera"])
        return True

    # -- セッション -----------------------------------------------------------
    def add_to_settings(self, d: dict) -> dict:
        d = dict(d)
        d[SESSION_KEY] = [dict(v) for v in self.views]
        return d

    def take_from_settings(self, d: dict):
        incoming = clean_views(d.get(SESSION_KEY)) if isinstance(d, dict) else []
        if incoming:
            self.views = merge_views(self.views, incoming)
            self._store_views()

    def close(self):
        # 2D は先に外す (計測を止めるときに、もう消えた断面に触らないように)
        if self.tool2d is not None:
            self.tool2d.detach()
        self.action.setChecked(False)
        self.tool3d.detach()


def install_measure(window) -> MeasureController | None:
    """3D (と 2D) の計測と名前付きビューを付ける。"""
    viewer3d = getattr(window, "viewer3d", None)
    if viewer3d is None or not hasattr(viewer3d, "interactor") \
            or not hasattr(viewer3d, "save_camera"):
        log.warning("3D ビューが想定と異なるため、計測と名前付きビューを付けません")
        return None
    try:
        tool3d = Measure3D(viewer3d, getattr(window, "view_cube", None))
    except Exception:                                  # noqa: BLE001
        log.exception("計測の道具を作れませんでした")
        return None

    tool2d = None
    viewer2d = getattr(window, "viewer2d", None)
    if isinstance(getattr(viewer2d, "_canvases", None), dict) \
            and isinstance(getattr(viewer2d, "_sliders", None), dict) \
            and hasattr(viewer2d, "set_volumes") and hasattr(viewer2d, "clear") \
            and all(hasattr(c, "set_image") for c in viewer2d._canvases.values()):
        try:
            tool2d = Measure2D(viewer2d)
        except Exception:                              # noqa: BLE001
            log.exception("2D 断面の計測を付けられませんでした")
    else:
        log.warning("2D 断面が想定と異なるため、断面での計測は付けません")

    controller = MeasureController(window, tool3d, tool2d)

    # 名前付きビューをセッションに含める (元コードは self._collect_settings() などを呼ぶ)
    collect = window._collect_settings
    apply = window._apply_settings

    def collect_settings():
        return controller.add_to_settings(collect())

    def apply_settings(d, include_transform=False):
        apply(d, include_transform=include_transform)
        if include_transform:                          # セッションの復元のときだけ
            controller.take_from_settings(d)

    window._collect_settings = collect_settings
    window._apply_settings = apply_settings

    close_viewer = viewer3d.close_viewer

    def close():
        controller.close()           # 描画先を片付ける前にタイマーと監視を外す
        close_viewer()

    viewer3d.close_viewer = close
    return controller
