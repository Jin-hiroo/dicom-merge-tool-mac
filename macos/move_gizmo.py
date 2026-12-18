"""3D ビューで Moving を直接つかんで動かす移動ハンドルと、重なり誤差の表示。

Fusion の「移動」コマンドにならう。位置合わせのモードで Fixed と Moving が
そろっているとき、Moving の重心に次のハンドルを重ねて描く。
- 平行移動の矢印 3 本 (X 赤、Y 緑、Z 青。位置合わせパネルの色と同じ)
- 回転の輪 3 つ (Roll / Pitch / Yaw)

ハンドルをつかんで動かすと、位置合わせパネルの変換 (元コードの RigidTransform) を
パネル自身の仕組み (undo_stack、_refresh_values、_emit) で書き換える。そのため
数値の欄、元に戻す / やり直す、重なり誤差、2D の重ね表示がいつも一致する。
1 回のドラッグは 1 回の「元に戻す」で戻る。動かす量はパネルで選んでいる刻み
(1 mm、1 度など) にそろえ、Shift を押している間はその 10 分の 1 の刻みにする。
メッシュは作り直さない (元コードのボタンと同じく、行列を差し替えるだけ)。

輪の向き: 元コードの回転は Rz・Ry・Rx の順に重ねるので、Roll の数値を変えると
回る軸は Pitch と Yaw の分だけ傾く。輪はその実際の軸のまわりに描く (Pitch と
Yaw が 0 なら X・Y・Z 軸のまわり)。輪を回すと、その数値だけが変わる。

回転の中心: 元コードは Moving の点の平均 (_set_rotation_center、重心) のまわりに
回す。初期配置が「DICOM 患者座標のまま」なら、ハンドルはちょうどその点にある。
「重心を一致させる」「Z 方向に積む」では元コードの回転の中心がモデルから
離れた所に残る (初期配置の移動を回転の中心に足していない) ので、ハンドルは
いま見えている重心に置き、輪を回すときは、その点が動かないよう平行移動も
合わせて直す。

画面での大きさはカメラの距離によらず一定にする (論理ピクセル)。マウスを
重ねたハンドルは明るく太くする。ハンドルを描いている間は、真ん中の XYZ 軸
(center_axes.py) と同じ色の印が 2 つ重なって紛らわしいので、真ん中の軸を隠す。

マウス: 3D ビューの操作 (vtkRenderWindowInteractor) のイベントを、操作スタイルや
ビューキューブ (view_cube.py) より先に受ける。押した所がハンドルなら、その
イベントを止めて自分で動かし、そうでなければ何もせず、元の回転・移動と
ビューキューブにそのまま渡す。

重なり誤差: 元コードは下の状態の行に「重なり誤差 平均 … / RMS …」を出す
(progress.set_metric)。同じ値を 3D ビューの左下にも小さく出す。字は Qt で描いて
テクスチャにする (VTK の字は日本語を描けないため。ビューキューブの家の
アイコンと同じやり方)。

G キーでハンドルを隠す・出す (元コードが使っていないキー)。
"""
from __future__ import annotations

import logging
import math
import re

import numpy as np
import vtk
from PyQt5 import QtCore, QtGui, QtWidgets
from vtkmodules.util import numpy_support

from mac_style import CARD_BORDER, TEXT_MUTED, ui_font

log = logging.getLogger("head3Dv1")

# ハンドルの色 (位置合わせパネルの X / Y / Z の色と同じ)
AXIS_COLORS = {"x": "#e06c75", "y": "#98c379", "z": "#61afef"}
TRANSLATE_KEYS = ("tx", "ty", "tz")
ROTATE_KEYS = ("rx", "ry", "rz")
ARROW_LENGTH = 104         # 矢印の先までの長さ (論理ピクセル)
ARROW_START = 18           # 矢印の根元 (真ん中を空けて、輪と見分けやすくする)
TIP_LENGTH = 18            # 矢じりの長さ
TIP_RADIUS = 6.5           # 矢じりの根元の半径
RING_RADIUS = 68           # 回転の輪の半径
RING_SEGMENTS = 120
LINE_WIDTH = 2.5           # 線の太さ (論理ピクセル)
HOVER_WIDTH = 4.5          # マウスを重ねた線の太さ
PIVOT_RADIUS = 3.5         # 回転の中心の点の半径
PIVOT_COLOR = "#d6dbe5"
HIT_TOLERANCE = 7          # この距離 (論理ピクセル) までならハンドルをつかめる
BACK_ALPHA = 0.28          # 輪の奥側の濃さ
DIM_ALPHA = 0.22           # ドラッグ中、ほかのハンドルの濃さ
SHORT_ARROW = 0.2          # 画面での矢印の長さがこの割合より短い軸 (ほぼ手前か奥を向く) は出さない
EDGE_ON = 0.2              # 輪の面と視線の角度の cos がこれより小さいと、輪がほぼ線に見える
FINE_DIVISOR = 10.0        # Shift を押している間の刻み (パネルの刻みの何分の 1 か)
HUD_MARGIN = 12            # 重なり誤差の表示と 3D ビューの左下の角の余白 (論理ピクセル)
HUD_FONT_PX = 12
HUD_GOOD = "#7fd4a0"       # 元コードの状態の行の重なり誤差と同じ色
HUD_WARN = "#e5c07b"
HIDE_CENTER_AXES = True    # ハンドルを描いている間、真ん中の XYZ 軸を隠す
TOGGLE_SHORTCUT = "G"
EVENT_PRIORITY = 5.0       # 操作スタイル (0) とビューキューブの監視 (1) より先に受ける

_METRIC_RE = re.compile(r"平均\s*([-\d.]+)\s*mm\s*/\s*RMS\s*([-\d.]+)\s*mm")


# ---------------------------------------------------------------------------
# 計算 (VTK と Qt を使わない部分。テストしやすいように関数にしておく)
# ---------------------------------------------------------------------------
def _same(a: dict, b: dict) -> bool:
    """変換の値 2 つが (ほぼ) 同じか。"""
    return a.keys() == b.keys() and all(abs(float(a[k]) - float(b[k])) < 1e-9 for k in a)


def unit(v) -> np.ndarray:
    v = np.asarray(v, float)
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else v


def snap(delta: float, step: float) -> float:
    """動かした量を刻みにそろえる (動かし始めの値からの差を丸める)。"""
    if step <= 0:
        return float(delta)
    return round(round(float(delta) / step) * step, 6)


def wrap_degrees(angle: float) -> float:
    """-180 以上 180 未満に収める (元コードの RigidTransform.rotate と同じ)。"""
    return (float(angle) + 180.0) % 360.0 - 180.0


def closest_param(origin, axis, ray_origin, ray_dir):
    """直線 origin + s * axis 上で、視線 (ray) にいちばん近い点の s。

    axis は長さ 1。視線と平行に近くて決まらないときは None。
    """
    e = unit(axis)
    d = unit(ray_dir)
    w0 = np.asarray(origin, float) - np.asarray(ray_origin, float)
    b = float(np.dot(e, d))
    denom = 1.0 - b * b
    if denom < 1e-6:
        return None
    return float((b * np.dot(d, w0) - np.dot(e, w0)) / denom)


def ray_plane(point, normal, ray_origin, ray_dir):
    """視線と平面 (point を通り normal に垂直) の交点。平行なら None。"""
    n = unit(normal)
    d = unit(ray_dir)
    denom = float(np.dot(n, d))
    if abs(denom) < 1e-9:
        return None
    t = float(np.dot(n, np.asarray(point, float) - np.asarray(ray_origin, float))) / denom
    return np.asarray(ray_origin, float) + t * d


def signed_angle(v0, v1, normal) -> float:
    """v0 から v1 への、normal まわりの角度 (度。右ねじの向きが正)。"""
    n = unit(normal)
    a = np.asarray(v0, float) - np.dot(v0, n) * n
    b = np.asarray(v1, float) - np.dot(v1, n) * n
    return math.degrees(math.atan2(float(np.dot(n, np.cross(a, b))), float(np.dot(a, b))))


def perpendicular_frame(axis) -> np.ndarray:
    """axis を 1 列目にした正規直交の 3x3 (2・3 列目は輪や矢じりを描く面)。"""
    e = unit(axis)
    helper = np.array([0.0, 0.0, 1.0]) if abs(e[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    u = unit(np.cross(e, helper))
    v = np.cross(e, u)
    return np.column_stack([e, u, v])


def _rigid(values: dict, center=(0.0, 0.0, 0.0), base=None):
    from app.core.transform import RigidTransform
    t = RigidTransform(center=tuple(float(c) for c in center))
    if base is not None:
        t.base = np.asarray(base, float)
    t.set_values(**values)
    return t


def ring_axes(values: dict) -> dict:
    """輪ごとの、その数値を変えたときに実際に回る軸 (世界座標、長さ 1)。

    元コードの回転は Rz @ Ry @ Rx。rx を変えると Rz Ry e_x のまわり、ry を変えると
    Rz e_y のまわり、rz を変えると e_z のまわりに回る。
    """
    rz = _rigid({"rz": values.get("rz", 0.0)}).rotation()
    rzy = _rigid({"ry": values.get("ry", 0.0), "rz": values.get("rz", 0.0)}).rotation()
    return {"rx": unit(rzy @ (1.0, 0.0, 0.0)),
            "ry": unit(rz @ (0.0, 1.0, 0.0)),
            "rz": np.array([0.0, 0.0, 1.0])}


def anchor_point(values: dict, center, base) -> np.ndarray:
    """ハンドルを置く点: Moving の重心 (回転の中心にしている点) がいま見えている所。"""
    m = _rigid(values, center, base).matrix()
    c = np.asarray(center, float)
    return m[:3, :3] @ c + m[:3, 3]


def rotate_about(values: dict, center, base, key: str, angle: float, anchor) -> dict:
    """key (rx/ry/rz) の角度を angle にし、anchor (世界座標) が動かないように
    平行移動も直した値。

    元コードの変換は p -> R (B p - c) + c + t。anchor = q が動かない条件から
    t' = q - c - R' R^T (q - c - t)。初期配置が恒等なら q = c + t なので t は変わらない。
    """
    old = _rigid(values, center, base)
    new_values = dict(values)
    new_values[key] = wrap_degrees(angle)
    new = _rigid(new_values, center, base)
    q = np.asarray(anchor, float)
    c = np.asarray(center, float)
    t = np.array([values["tx"], values["ty"], values["tz"]], float)
    t_new = q - c - new.rotation() @ old.rotation().T @ (q - c - t)
    new_values.update(tx=float(t_new[0]), ty=float(t_new[1]), tz=float(t_new[2]))
    return new_values


def parse_metric(text: str):
    """元コードの状態の行の重なり誤差の文から値を取り出す。

    戻り値: None (表示しない)、"none" (重なりなし)、または (平均, RMS) [mm]。
    """
    text = (text or "").strip()
    if not text:
        return None
    m = _METRIC_RE.search(text)
    if m:
        try:
            return float(m.group(1)), float(m.group(2))
        except ValueError:
            return None
    if text.startswith("重なりなし"):
        return "none"
    return None


def hud_text(metric) -> tuple[str, str]:
    """(見出し, 値) の字。"""
    if metric == "none":
        return "重なり誤差", "重なりなし"
    mean, rms = metric
    return "重なり誤差", f"平均 {mean:.2f} mm   RMS {rms:.2f} mm"


def segment_distances(point, a, b) -> np.ndarray:
    """2 次元の点から、線分 a[i]-b[i] (N x 2) それぞれまでの距離。"""
    p = np.asarray(point, float)
    a = np.atleast_2d(np.asarray(a, float))
    b = np.atleast_2d(np.asarray(b, float))
    ab = b - a
    length2 = np.einsum("ij,ij->i", ab, ab)
    t = np.where(length2 > 1e-12,
                 np.einsum("ij,ij->i", p - a, ab) / np.maximum(length2, 1e-12), 0.0)
    t = np.clip(t, 0.0, 1.0)
    closest = a + ab * t[:, None]
    return np.linalg.norm(closest - p, axis=1)


def world_per_pixel(camera_state: dict, point, height_px: float) -> float:
    """point の深さで、表示の 1 ピクセルが世界座標でどの長さか。手前より後ろなら 0。

    camera_state: position, direction (視線の向き), view_angle (度), parallel,
    parallel_scale。
    """
    if height_px <= 0:
        return 0.0
    if camera_state["parallel"]:
        return 2.0 * camera_state["parallel_scale"] / height_px
    depth = float(np.dot(np.asarray(point, float) - camera_state["position"],
                         unit(camera_state["direction"])))
    if depth <= 1e-6:
        return 0.0
    return 2.0 * depth * math.tan(math.radians(camera_state["view_angle"]) / 2.0) / height_px


def _rgb(color: str, lighten: float = 0.0) -> tuple[float, float, float]:
    c = QtGui.QColor(color)
    r, g, b = c.redF(), c.greenF(), c.blueF()
    return (r + (1 - r) * lighten, g + (1 - g) * lighten, b + (1 - b) * lighten)


def _axis_of(key: str) -> str:
    return key[1]


# ---------------------------------------------------------------------------
# 形 (ハンドルごとの点と線・三角形。ハンドルの向きを 1 列目にした座標で作り、
# 描くたびに世界座標へ写す)
# ---------------------------------------------------------------------------
def arrow_shape(sides: int = 16):
    """矢印: 根元から矢じりの根元までの線と、矢じりの円すい。長さは論理ピクセル。"""
    pts = [(ARROW_START, 0.0, 0.0), (ARROW_LENGTH - TIP_LENGTH, 0.0, 0.0),
           (ARROW_LENGTH, 0.0, 0.0), (ARROW_LENGTH - TIP_LENGTH, 0.0, 0.0)]
    for i in range(sides):
        a = 2 * math.pi * i / sides
        pts.append((ARROW_LENGTH - TIP_LENGTH, TIP_RADIUS * math.cos(a), TIP_RADIUS * math.sin(a)))
    lines = [(0, 1)]
    tris = []
    for i in range(sides):
        j = 4 + i
        k = 4 + (i + 1) % sides
        tris.append((2, j, k))         # 側面
        tris.append((3, k, j))         # 底
    hit = np.array([(ARROW_START, 0.0, 0.0), (ARROW_LENGTH, 0.0, 0.0)])
    return np.asarray(pts, float), lines, tris, hit


def ring_shape():
    a = np.linspace(0.0, 2 * math.pi, RING_SEGMENTS + 1)
    pts = np.column_stack([np.zeros_like(a), RING_RADIUS * np.cos(a), RING_RADIUS * np.sin(a)])
    lines = [tuple(range(RING_SEGMENTS + 1))]
    return pts, lines, [], pts


class Handle:
    """1 つのハンドル (矢印か輪) の VTK の部品。"""

    def __init__(self, key: str, renderer):
        self.key = key
        self.color = AXIS_COLORS[_axis_of(key)]
        if key in TRANSLATE_KEYS:
            self.local, lines, tris, self.hit_local = arrow_shape()
        else:
            self.local, lines, tris, self.hit_local = ring_shape()
        self.points = vtk.vtkPoints()
        self.points.SetNumberOfPoints(len(self.local))
        self.poly = vtk.vtkPolyData()
        self.poly.SetPoints(self.points)
        line_cells = vtk.vtkCellArray()
        for line in lines:
            line_cells.InsertNextCell(len(line), line)
        self.poly.SetLines(line_cells)
        if tris:
            tri_cells = vtk.vtkCellArray()
            for tri in tris:
                tri_cells.InsertNextCell(3, tri)
            self.poly.SetPolys(tri_cells)
        self.colors = vtk.vtkUnsignedCharArray()
        self.colors.SetNumberOfComponents(4)
        self.colors.SetNumberOfTuples(len(self.local))
        self.poly.GetPointData().SetScalars(self.colors)

        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(self.poly)
        mapper.SetColorModeToDirectScalars()
        mapper.SetScalarModeToUsePointData()
        mapper.ScalarVisibilityOn()
        self.actor = vtk.vtkActor()
        self.actor.SetMapper(mapper)
        prop = self.actor.GetProperty()
        prop.LightingOff()                       # 陰を付けない平らな色 (Fusion のハンドル)
        prop.SetLineWidth(LINE_WIDTH)
        self.actor.PickableOff()
        self.actor.VisibilityOff()
        renderer.AddActor(self.actor)
        self.world = np.zeros_like(self.local)
        self.hit_world = np.zeros_like(self.hit_local)
        self.front = np.ones(len(self.local), bool)
        self.shown = False

    def place(self, anchor, frame, scale):
        self.world = anchor + scale * (self.local @ frame.T)
        self.hit_world = anchor + scale * (self.hit_local @ frame.T)
        self.points.SetData(numpy_support.numpy_to_vtk(self.world, deep=True))
        self.points.Modified()

    def paint(self, highlight: bool, alpha: float, line_ratio: float):
        rgb = np.array(_rgb(self.color, 0.45 if highlight else 0.0))
        a = np.where(self.front, alpha, alpha * BACK_ALPHA)
        rgba = np.column_stack([np.tile(rgb, (len(a), 1)), a])
        arr = np.clip(np.round(rgba * 255), 0, 255).astype(np.uint8)
        self.colors.DeepCopy(numpy_support.numpy_to_vtk(arr, deep=True,
                                                        array_type=vtk.VTK_UNSIGNED_CHAR))
        self.colors.Modified()
        self.actor.GetProperty().SetLineWidth(
            (HOVER_WIDTH if highlight else LINE_WIDTH) * line_ratio)


# ---------------------------------------------------------------------------
# 重なり誤差の表示 (3D ビューの左下)
# ---------------------------------------------------------------------------
def hud_image(title: str, value: str, color: str, ratio: float = 1.0) -> QtGui.QImage:
    font = ui_font(QtGui.QFont())
    font.setPixelSize(max(1, int(round(HUD_FONT_PX * ratio))))
    bold = QtGui.QFont(font)
    bold.setWeight(QtGui.QFont.DemiBold)
    fm, fmb = QtGui.QFontMetrics(font), QtGui.QFontMetrics(bold)
    pad_x, pad_y, gap = 9 * ratio, 5 * ratio, 10 * ratio
    w = int(math.ceil(pad_x * 2 + fm.horizontalAdvance(title) + gap + fmb.horizontalAdvance(value)))
    h = int(math.ceil(pad_y * 2 + max(fm.height(), fmb.height())))
    img = QtGui.QImage(w, h, QtGui.QImage.Format_RGBA8888)
    img.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setRenderHint(QtGui.QPainter.TextAntialiasing)
    p.setPen(QtGui.QPen(QtGui.QColor(CARD_BORDER), max(1.0, ratio)))
    p.setBrush(QtGui.QColor(18, 20, 24, 200))
    r = QtCore.QRectF(0.5 * ratio, 0.5 * ratio, w - ratio, h - ratio)
    p.drawRoundedRect(r, 5 * ratio, 5 * ratio)
    p.setFont(font)
    p.setPen(QtGui.QColor(TEXT_MUTED))
    x = pad_x
    p.drawText(QtCore.QRectF(x, 0, w, h), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, title)
    x += fm.horizontalAdvance(title) + gap
    p.setFont(bold)
    p.setPen(QtGui.QColor(color))
    p.drawText(QtCore.QRectF(x, 0, w, h), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, value)
    p.end()
    return img


def _image_data(image: QtGui.QImage) -> vtk.vtkImageData:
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


class MetricHud:
    """重なり誤差を 3D ビューの左下に出す小さな札。"""

    def __init__(self, renderer):
        self.metric = None
        self._key = None
        self.size = (0, 0)
        self.points = vtk.vtkPoints()
        for _ in range(4):
            self.points.InsertNextPoint(0, 0, 0)
        cells = vtk.vtkCellArray()
        cells.InsertNextCell(4, [0, 1, 2, 3])
        tcoords = vtk.vtkFloatArray()
        tcoords.SetNumberOfComponents(2)
        for t in ((0, 0), (1, 0), (1, 1), (0, 1)):
            tcoords.InsertNextTuple(t)
        poly = vtk.vtkPolyData()
        poly.SetPoints(self.points)
        poly.SetPolys(cells)
        poly.GetPointData().SetTCoords(tcoords)
        mapper = vtk.vtkPolyDataMapper2D()
        mapper.SetInputData(poly)
        self.texture = vtk.vtkTexture()
        self.texture.InterpolateOff()            # 1 ピクセルずつそのまま貼る (字をぼかさない)
        self.actor = vtk.vtkTexturedActor2D()
        self.actor.SetMapper(mapper)
        self.actor.SetTexture(self.texture)
        self.actor.PickableOff()
        self.actor.VisibilityOff()
        renderer.AddViewProp(self.actor)

    def set_metric(self, metric) -> bool:
        """値が変わったら True。"""
        if metric == self.metric:
            return False
        self.metric = metric
        return True

    def place(self, visible: bool, ratio: float, avoid=None, view_h: int = 0):
        """avoid は下の表示バーの四角 (論理ピクセル、左上が 0)。重なるならその上に出す。"""
        if not visible or self.metric is None:
            self.actor.VisibilityOff()
            return
        key = (self.metric, ratio)
        if key != self._key:
            self._key = key
            title, value = hud_text(self.metric)
            color = HUD_WARN if self.metric == "none" else HUD_GOOD
            image = hud_image(title, value, color, ratio)
            self.texture.SetInputData(_image_data(image))
            self.size = (image.width(), image.height())
        x0 = y0 = round(HUD_MARGIN * ratio)
        w, h = self.size
        if avoid is not None and view_h > 0:
            bx, by, _bw, _bh = avoid
            if x0 + w > bx * ratio:                 # 横に重なる: バーの上の余白まで上げる
                y0 = round((view_h - by + HUD_MARGIN / 2) * ratio)
        for i, (x, y) in enumerate(((x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h))):
            self.points.SetPoint(i, x, y, 0)
        self.points.Modified()
        self.actor.VisibilityOn()


# ---------------------------------------------------------------------------
# 本体
# ---------------------------------------------------------------------------
class MoveGizmo:
    def __init__(self, window):
        from app.ui.series_panel import ROLE_FIXED, ROLE_MOVING
        self.role_fixed, self.role_moving = ROLE_FIXED, ROLE_MOVING
        self.window = window
        self.viewer = window.viewer3d
        self.panel = window.align_panel
        self.interactor = self.viewer.interactor
        self.render_window = self.interactor.GetRenderWindow()
        self.iren = self.render_window.GetInteractor()
        self.enabled = True
        self.shown = False
        self.hover = None
        self.drag = None
        self._axes_hidden = False
        self._line_ratio = 1.0
        self._scale = 0.0
        self._anchor = np.zeros(3)

        self.renderer = vtk.vtkRenderer()
        self.renderer.InteractiveOff()           # マウスの行き先は元の 3D ビューのまま
        self.renderer.SetLayer(1)                # モデルの上に描く (ビューキューブはレイヤー 2)
        self.handles = {key: Handle(key, self.renderer)
                        for key in (*ROTATE_KEYS, *TRANSLATE_KEYS)}  # 矢印を後に (輪の上に) 描く
        self.pivot = self._make_pivot()
        self.hud = MetricHud(self.renderer)

        # ドラッグ中の更新は、Qt がたまったマウスの動きを処理し終えてからまとめて行う
        self._pending = None
        self._apply_timer = QtCore.QTimer(self.viewer)
        self._apply_timer.setSingleShot(True)
        self._apply_timer.setInterval(0)
        self._apply_timer.timeout.connect(self._apply_pending)

        self._observers: list[tuple[object, int]] = []
        self._commands: dict[str, int] = {}
        self._layers = self.render_window.GetNumberOfLayers()
        self._set_metric = None
        self._emitting = False             # 自分でパネルの値を変えている最中
        # ドラッグを離して値が決まったときに呼ぶもの (履歴の帯、題名の未保存の印)。
        # ドラッグ途中の値 (live_update の間) は記録せず、ここで 1 回だけ記録する
        self.commit_listeners: list = []
        self._listening = False
        try:
            self._attach()
        except Exception:
            self.detach()
            raise

    # -- つなぐ・外す ----------------------------------------------------------
    def _observe(self, obj, event: str, callback, priority: float = 0.0) -> int:
        tag = obj.AddObserver(event, callback, priority)
        self._observers.append((obj, tag))
        return tag

    def _attach(self):
        if self._layers < 2:
            self.render_window.SetNumberOfLayers(2)
        self.render_window.AddRenderer(self.renderer)
        self._observe(self.viewer.renderer, "StartEvent", self._sync, 0.5)
        self.panel.transform_changed.connect(self._on_transform_changed)
        self._listening = True
        for event, callback in (("LeftButtonPressEvent", self._on_press),
                                ("LeftButtonReleaseEvent", self._on_release),
                                ("MouseMoveEvent", self._on_move),
                                ("LeaveEvent", self._on_leave)):
            self._commands[event] = self._observe(self.iren, event, callback, EVENT_PRIORITY)

        # 元コードが状態の行に重なり誤差を書くたびに、3D ビューの左下にも出す
        progress = self.window.progress
        original = progress.set_metric
        self._set_metric = (progress, original, "set_metric" in vars(progress))

        def set_metric(text, _original=original):
            _original(text)
            self._on_metric(text)
        progress.set_metric = set_metric
        self._on_metric(progress.metric.text())

    def detach(self):
        # 閉じるときにドラッグ中なら、そこまで動かした値で決める (履歴と題名に記録してから
        # 元コードが自動保存する)。記録する側への知らせはその後で外す
        try:
            self.settle(commit=True)
        except Exception:                              # noqa: BLE001
            log.exception("move gizmo: could not settle the drag on detach")
        self.commit_listeners.clear()
        self._apply_timer.stop()
        self.drag = None
        for obj, tag in self._observers:
            try:
                obj.RemoveObserver(tag)
            except Exception:                          # noqa: BLE001
                pass
        self._observers = []
        self._commands = {}
        if self._listening:
            try:
                self.panel.transform_changed.disconnect(self._on_transform_changed)
            except (TypeError, RuntimeError):
                pass
            self._listening = False
        if self._set_metric is not None:
            progress, original, own = self._set_metric
            if own:
                progress.set_metric = original
            else:
                del progress.set_metric            # クラスのメソッドに戻す
            self._set_metric = None
        self._show_center_axes(True)
        try:
            if self.render_window.HasRenderer(self.renderer):
                self.render_window.RemoveRenderer(self.renderer)
            if self._layers < 2:
                self.render_window.SetNumberOfLayers(max(1, self._layers))
        except Exception:                              # noqa: BLE001
            pass

    def _abort(self, event: str):
        """このイベントを、操作スタイルやビューキューブに渡さずに止める。"""
        tag = self._commands.get(event)
        if tag is not None:
            self.iren.GetCommand(tag).SetAbortFlag(1)

    def _make_pivot(self) -> vtk.vtkActor:
        """回転の中心に置く小さな丸 (いつも画面に向ける)。"""
        sides = 20
        self._pivot_points = vtk.vtkPoints()
        self._pivot_points.SetNumberOfPoints(sides)
        cells = vtk.vtkCellArray()
        cells.InsertNextCell(sides, list(range(sides)))
        poly = vtk.vtkPolyData()
        poly.SetPoints(self._pivot_points)
        poly.SetPolys(cells)
        a = np.linspace(0.0, 2 * math.pi, sides, endpoint=False)
        self._pivot_local = np.column_stack([np.cos(a), np.sin(a)]) * PIVOT_RADIUS
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(poly)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().LightingOff()
        actor.GetProperty().SetColor(*_rgb(PIVOT_COLOR))
        actor.PickableOff()
        actor.VisibilityOff()
        self.renderer.AddActor(actor)
        return actor

    def _place_pivot(self, anchor, scale):
        cam = self.viewer.renderer.GetActiveCamera()
        up = unit(cam.GetViewUp())
        right = unit(np.cross(cam.GetDirectionOfProjection(), up))
        up = np.cross(right, unit(cam.GetDirectionOfProjection()))
        pts = anchor + scale * (np.outer(self._pivot_local[:, 0], right)
                                + np.outer(self._pivot_local[:, 1], up))
        self._pivot_points.SetData(numpy_support.numpy_to_vtk(pts, deep=True))
        self._pivot_points.Modified()
        self.pivot.VisibilityOn()

    # -- 状態 ---------------------------------------------------------------
    def _pixel_ratio(self) -> float:
        try:
            return float(self.interactor.devicePixelRatioF())
        except Exception:                              # noqa: BLE001
            return 1.0

    def _moving_actor(self):
        return getattr(self.viewer, "_actors", {}).get(self.role_moving)

    def can_drag(self) -> bool:
        w = self.window
        runner = getattr(w, "runner", None)
        if runner is not None and runner.busy:
            return False
        meshes = getattr(w, "_meshes", None)
        if meshes is not None and self.role_moving not in meshes:
            return False
        row = self.panel.rows.get("tx")
        return row is None or row.isEnabled()

    def measuring(self) -> bool:
        """距離の計測 (measure.py) をしている最中か。"""
        measure = getattr(self.window, "measure", None)
        tool = getattr(measure, "tool3d", None)
        return bool(getattr(tool, "active", False))

    def should_show(self) -> bool:
        if not self.enabled or getattr(self.window, "preview_mode", False):
            return False
        if self.measuring():
            # 計測中はハンドルを隠す。ハンドルの下の面もクリックで測れるように、
            # また押してもハンドルが動かないことが見て分かるように (薄くするだけだと
            # つかめそうに見え、ハンドルに隠れた面の点が選べない)
            return False
        steps = getattr(self.window, "workflow_steps", None)
        if steps is not None and getattr(steps, "current", "align") != "align":
            return False                   # 手順タブがあるときは「位置合わせ」でだけ出す
        actor = self._moving_actor()
        if actor is None or not actor.GetVisibility():
            return False
        if self.window.series_panel.by_role(self.role_fixed) is None:
            return False
        return self.can_drag()

    def set_enabled(self, enabled: bool):
        self.enabled = bool(enabled)
        if not self.enabled:
            if self.drag is not None:
                self._end()                # 隠すときはドラッグもそこで終える
            self._set_hover(None, render=False)
        self.viewer.render()

    def toggle(self):
        self.set_enabled(not self.enabled)

    def _values(self) -> dict:
        return self.panel.transform.values()

    def _camera_state(self) -> dict:
        cam = self.viewer.renderer.GetActiveCamera()
        return {"position": np.asarray(cam.GetPosition(), float),
                "direction": np.asarray(cam.GetDirectionOfProjection(), float),
                "view_angle": float(cam.GetViewAngle()),
                "parallel": bool(cam.GetParallelProjection()),
                "parallel_scale": float(cam.GetParallelScale())}

    # -- 描画のたびに -------------------------------------------------------
    def _sync(self, *_):
        ratio = self._pixel_ratio()
        bar = getattr(self.window, "view_bar", None)
        self.hud.place(not getattr(self.window, "preview_mode", False), ratio,
                       avoid=getattr(bar, "rect", None), view_h=self.viewer.interactor.height())
        shown = self.should_show()
        if shown:
            shown = self._place(ratio)
        if not shown:
            for h in self.handles.values():
                h.actor.VisibilityOff()
            self.pivot.VisibilityOff()
            if self.drag is None:
                self._set_hover(None, render=False)
        self.shown = shown
        self._show_center_axes(not shown)

    def _place(self, ratio: float) -> bool:
        """ハンドルを Moving の重心に、画面で一定の大きさになるよう置く。"""
        w, h = self.render_window.GetSize()
        if w <= 0 or h <= 0:
            return False
        t = self.panel.transform
        values = t.values()
        if self.drag is not None:
            anchor = self.drag["anchor"]               # ドラッグ中は動かし始めの点のまま
        else:
            anchor = anchor_point(values, t.center, t.base)
        cam = self._camera_state()
        scale = world_per_pixel(cam, anchor, h) * ratio   # 論理ピクセル -> 世界座標
        if scale <= 0:
            return False
        self._anchor, self._scale, self._line_ratio = anchor, scale, ratio

        main = self.viewer.renderer.GetActiveCamera()
        mine = self.renderer.GetActiveCamera()
        mine.DeepCopy(main)
        reach = scale * (ARROW_LENGTH + TIP_RADIUS) * 1.5
        depth = float(np.dot(anchor - cam["position"], unit(cam["direction"])))
        near = max(1e-3, depth - reach) if cam["parallel"] else max(depth * 1e-3, depth - reach)
        mine.SetClippingRange(near, depth + reach)

        axes = ring_axes(values)
        to_eye = (cam["position"] - anchor) if not cam["parallel"] else -cam["direction"]
        project = self._projector()
        origin2d = project(anchor)[0]
        for key, handle in self.handles.items():
            axis = axes[key] if key in ROTATE_KEYS else np.eye(3)["xyz".index(_axis_of(key))]
            handle.place(anchor, perpendicular_frame(axis), scale)
            if key in ROTATE_KEYS:
                handle.front = (handle.world - anchor) @ unit(to_eye) >= -1e-9 * scale
                handle.shown = True
            else:
                handle.front = np.ones(len(handle.local), bool)
                tip = project(handle.hit_world[1])[0]
                length = np.linalg.norm(tip - origin2d)
                # ほぼ真っすぐ手前か奥を向く矢印は点にしか見えず、つかめないので出さない
                handle.shown = bool(length >= SHORT_ARROW * ARROW_LENGTH * ratio)
            self._paint(handle)
            handle.actor.SetVisibility(bool(handle.shown))
        self._place_pivot(anchor, scale)
        return True

    def _paint(self, handle: Handle):
        active = self.drag["key"] if self.drag is not None else None
        highlight = handle.key in (self.hover, active)
        alpha = DIM_ALPHA if active is not None and handle.key != active else 1.0
        handle.paint(highlight, alpha, self._line_ratio)

    def _show_center_axes(self, show: bool):
        if not HIDE_CENTER_AXES:
            return
        marker = getattr(self.viewer, "_orientation", None)
        renderer = marker.GetRenderer() if marker is not None else None
        if renderer is None:
            return
        hide = not show
        if hide != self._axes_hidden:
            self._axes_hidden = hide
            renderer.SetDraw(0 if hide else 1)

    def _projector(self):
        """3D の点 (N x 3) を表示座標 (N x 2) に写す (元の 3D ビューのカメラ)。"""
        ren = self.viewer.renderer
        cam = ren.GetActiveCamera()
        m = cam.GetCompositeProjectionTransformMatrix(ren.GetTiledAspectRatio(), -1, 1)
        mat = np.array([[m.GetElement(i, j) for j in range(4)] for i in range(4)])
        w, h = self.render_window.GetSize()
        vx0, vy0, vx1, vy1 = ren.GetViewport()

        def project(points) -> np.ndarray:
            pts = np.atleast_2d(np.asarray(points, float))
            hom = np.hstack([pts, np.ones((len(pts), 1))]) @ mat.T
            wcol = np.where(np.abs(hom[:, 3:4]) < 1e-12, 1e-12, hom[:, 3:4])
            ndc = hom[:, :2] / wcol
            x = (ndc[:, 0] + 1) / 2 * (vx1 - vx0) * w + vx0 * w
            y = (ndc[:, 1] + 1) / 2 * (vy1 - vy0) * h + vy0 * h
            return np.column_stack([x, y])
        return project

    def _view_matrix(self):
        """いまのカメラの (合成した投影行列, 幅, 高さ, ビューポート)。"""
        ren = self.viewer.renderer
        cam = ren.GetActiveCamera()
        m = cam.GetCompositeProjectionTransformMatrix(ren.GetTiledAspectRatio(), -1, 1)
        mat = np.array([[m.GetElement(i, j) for j in range(4)] for i in range(4)])
        w, h = self.render_window.GetSize()
        return mat, float(w), float(h), tuple(ren.GetViewport())

    def _ray(self, x: float, y: float):
        """表示座標の点を通る視線 (起点, 向き)。

        ドラッグ中は動かし始めのカメラで求める (途中でカメラが動いても、
        マウスを動かしていないのに Moving が動いたりしないように)。
        """
        frozen = self.drag.get("view") if self.drag is not None else None
        if frozen is not None:
            mat, w, h, (vx0, vy0, vx1, vy1) = frozen
            nx = (float(x) - vx0 * w) / max(1e-9, (vx1 - vx0) * w) * 2 - 1
            ny = (float(y) - vy0 * h) / max(1e-9, (vy1 - vy0) * h) * 2 - 1
            inv = np.linalg.inv(mat)
            pts = []
            for z in (-1.0, 1.0):
                p = inv @ np.array([nx, ny, z, 1.0])
                pts.append(p[:3] / (p[3] if abs(p[3]) > 1e-12 else 1.0))
            return pts[0], unit(pts[1] - pts[0])
        ren = self.viewer.renderer
        pts = []
        for z in (0.0, 1.0):
            ren.SetDisplayPoint(float(x), float(y), z)
            ren.DisplayToWorld()
            p = np.asarray(ren.GetWorldPoint(), float)
            pts.append(p[:3] / (p[3] if abs(p[3]) > 1e-12 else 1.0))
        return pts[0], unit(pts[1] - pts[0])

    # -- つかむ場所 -----------------------------------------------------------
    def _covered(self, x: int, y: int) -> bool:
        """手前のレイヤーの部品 (ビューキューブなど) の上なら True。

        部品は自分のレンダラーのビューポートに描かれるので、その中を部品の場所とみなす。
        描いていないレンダラー (SetDraw(0)) と、見えるものを 1 つも持たないレンダラー
        (置けずに隠した表示バーなど) は、前の置き場所のままでも部品とはみなさない。
        """
        renderers = self.render_window.GetRenderers()
        renderers.InitTraversal()
        for _ in range(renderers.GetNumberOfItems()):
            ren = renderers.GetNextItem()
            if ren is None or ren is self.renderer or ren is self.viewer.renderer:
                continue
            if tuple(ren.GetViewport()) == (0.0, 0.0, 1.0, 1.0):
                continue                   # 画面全体の重ね描き (計測の線など) は部品ではない
            if ren.GetLayer() > self.renderer.GetLayer() and ren.GetDraw() \
                    and ren.VisibleActorCount() > 0 \
                    and ren.IsInViewport(int(x), int(y)):
                return True
        return False

    def hit(self, x: float, y: float):
        """表示座標 (VTK の向き、下が 0) にあるハンドルの key、なければ None。"""
        if not self.shown or self._covered(x, y):
            return None
        ratio = self._line_ratio
        tol = HIT_TOLERANCE * ratio
        project = self._projector()
        mouse = (float(x), float(y))
        best, best_score = None, None
        for key, handle in self.handles.items():
            if not handle.shown:
                continue
            pts = project(handle.hit_world)
            d = segment_distances(mouse, pts[:-1], pts[1:])
            if key in ROTATE_KEYS:
                # 奥側の輪は手前のものよりつかみにくくする
                back = ~(handle.front[:-1] & handle.front[1:])
                score = d + back * (tol * 0.6)
            else:
                score = d - 1.0 * ratio                # 矢印を輪より優先する
            i = int(np.argmin(score))
            if d[i] <= tol and (best_score is None or score[i] < best_score):
                best, best_score = key, float(score[i])
        return best

    def _set_hover(self, key, render: bool = True):
        if key == self.hover:
            return
        self.hover = key
        for handle in self.handles.values():
            self._paint(handle)
        cursor = QtCore.Qt.OpenHandCursor if key is not None else QtCore.Qt.ArrowCursor
        self.interactor.setCursor(QtGui.QCursor(cursor))
        if render:
            self.viewer.render()

    # -- マウス -------------------------------------------------------------
    def _event_position(self):
        x, y = self.iren.GetEventPosition()
        return float(x), float(y)

    def _style_busy(self) -> bool:
        style = self.iren.GetInteractorStyle()
        try:
            return style is not None and style.GetState() != 0
        except Exception:                              # noqa: BLE001
            return False

    def _on_press(self, *_):
        if self.drag is not None:
            # 前のドラッグの「離した」が届いていなかった: それを終えてから、この押しを普通に扱う
            self._end(apply_last=False)
        if not self.shown or self.measuring() or self._style_busy() or not self.can_drag():
            return                         # 計測中の押下は計測 (measure.py) のもの
        x, y = self._event_position()
        key = self.hit(x, y)
        if key is None:
            return                                     # 元の回転・移動とビューキューブへ
        self._abort("LeftButtonPressEvent")
        cube = getattr(self.window, "view_cube", None)
        if cube is not None and hasattr(cube, "cancel"):
            cube.cancel()                  # 回している途中のビューキューブを止める
        self._begin(key, x, y)

    def _left_button_held(self) -> bool:
        try:
            buttons = QtWidgets.QApplication.mouseButtons()
        except Exception:                              # noqa: BLE001
            return True
        return bool(buttons & QtCore.Qt.LeftButton)

    def _on_move(self, *_):
        x, y = self._event_position()
        if self.drag is not None:
            self._abort("MouseMoveEvent")
            if not self._left_button_held() or not self.can_drag():
                # 離したことが届かなかった (別のウィンドウで離した等): ここで終える
                self._end(apply_last=False)
                return
            self._drag_to(x, y)
            return
        if self._style_busy():
            if self.hover is not None:
                self._set_hover(None)
            return
        self._set_hover(self.hit(x, y))

    def _on_release(self, *_):
        if self.drag is None:
            return
        self._abort("LeftButtonReleaseEvent")
        if not self.can_drag():
            self._end(apply_last=False)    # 途中で操作できなくなった: 最後の動きは入れない
            return
        x, y = self._event_position()
        self._drag_to(x, y)
        self._end()

    def _on_leave(self, *_):
        if self.drag is None:
            self._set_hover(None)

    # -- ドラッグ -------------------------------------------------------------
    def _begin(self, key: str, x: float, y: float):
        t = self.panel.transform
        values = t.values()
        anchor = np.array(self._anchor, float)
        origin, direction = self._ray(x, y)
        drag = {"key": key, "start": values, "anchor": anchor, "applied": dict(values),
                "pushed": False,
                "view": self._view_matrix(), "mouse": np.array([x, y]), "center": tuple(t.center),
                "base": np.asarray(t.base, float).copy()}
        if key in TRANSLATE_KEYS:
            axis = np.eye(3)["xyz".index(_axis_of(key))]
            drag["axis"] = axis
            drag["s0"] = closest_param(anchor, axis, origin, direction)
        else:
            axis = ring_axes(values)[key]
            drag["axis"] = axis
            drag["angle"] = 0.0
            cam = self._camera_state()
            view = unit(cam["direction"])
            drag["plane"] = abs(float(np.dot(axis, view))) >= EDGE_ON
            hit = ray_plane(anchor, axis, origin, direction) if drag["plane"] else None
            if hit is None or np.linalg.norm(hit - anchor) < 1e-9:
                drag["plane"] = False
            else:
                drag["last"] = hit - anchor
            if not drag["plane"]:
                # 輪がほぼ線に見えるとき: つかんだ点で輪に沿う向きへの動きを角度にする
                handle = self.handles[key]
                project = self._projector()
                pts = project(handle.world)
                dist = np.linalg.norm(pts - (x, y), axis=1)
                # 線に見える輪は手前と奥の半分が重なるので、近い点のうち手前のものを使う
                near = dist <= dist.min() + HIT_TOLERANCE * self._line_ratio
                cam_pos = self._camera_state()
                depth = (handle.world - cam_pos["position"]) @ unit(cam_pos["direction"])
                candidates = np.flatnonzero(near)
                g = handle.world[int(candidates[np.argmin(depth[candidates])])]
                tangent = unit(np.cross(axis, g - anchor))
                p0, p1 = project(np.vstack([g, g + tangent * self._scale * 10]))
                drag["tangent"] = unit(p1 - p0)
                drag["radius_px"] = RING_RADIUS * self._line_ratio
        self.drag = drag
        self._set_hover(key, render=False)
        for handle in self.handles.values():
            self._paint(handle)
        self.interactor.setCursor(QtGui.QCursor(QtCore.Qt.ClosedHandCursor))
        self.viewer.render()

    def _step(self, key: str, fine: bool) -> float:
        try:
            step = float(self.panel.current_step(key))
        except Exception:                              # noqa: BLE001
            step = 1.0
        return step / FINE_DIVISOR if fine else step

    def target_values(self, x: float, y: float, fine: bool = False):
        """マウスが (x, y) にあるときの変換の値 (動かせないときは None)。"""
        drag = self.drag
        key = drag["key"]
        start = drag["start"]
        step = self._step(key, fine)
        origin, direction = self._ray(x, y)
        if key in TRANSLATE_KEYS:
            if drag["s0"] is None:
                return None
            s = closest_param(drag["anchor"], drag["axis"], origin, direction)
            if s is None:
                return None
            delta = snap(s - drag["s0"], step)
            values = dict(start)
            if delta != 0:
                values[key] = round(start[key] + delta, 6)
            return values
        if drag["plane"]:
            hit = ray_plane(drag["anchor"], drag["axis"], origin, direction)
            if hit is not None and np.linalg.norm(hit - drag["anchor"]) > 1e-9:
                v = hit - drag["anchor"]
                drag["angle"] += signed_angle(drag["last"], v, drag["axis"])
                drag["last"] = v
        else:
            moved = np.array([x, y]) - drag["mouse"]
            drag["angle"] = math.degrees(float(np.dot(moved, drag["tangent"]))
                                         / max(1.0, drag["radius_px"]))
        delta = snap(drag["angle"], step)
        if delta == 0:
            return dict(start)             # 動いていない: 入れた値をそのまま (丸めない)
        angle = start[key] + delta
        return rotate_about(start, drag["center"], drag["base"], key, angle, drag["anchor"])

    def _drag_to(self, x: float, y: float):
        values = self.target_values(x, y, fine=bool(self.iren.GetShiftKey()))
        if values is None:
            return
        self._pending = values
        if not self._apply_timer.isActive():
            self._apply_timer.start()

    def _apply_pending(self):
        values, self._pending = self._pending, None
        if values is None or self.drag is None:
            return
        if not self.can_drag():
            self._end(apply_last=False)
            return
        current = self.panel.transform.values()
        if self.drag.get("external") or not _same(current, self.drag["applied"]):
            # ドラッグ中に「元に戻す」やキーでの微調整などで値が外から変わった:
            # そちらを優先してドラッグをやめる (上書きしない)
            self._end(apply_last=False, external=True)
            return
        if _same(values, current):
            return
        if not self.drag["pushed"]:
            # 1 回のドラッグで 1 回の「元に戻す」: 動かし始めの値を最初の 1 回だけ積む。
            # 積むとやり直しの履歴が消えるので、元の位置で離したとき戻せるよう取っておく
            stack = self.panel.undo_stack
            self.drag["redo"] = list(getattr(stack, "_redo", []))
            self.drag["undo"] = list(getattr(stack, "_undo", []))  # 上限で古いものが消えても戻せるように
            stack.push(self.drag["start"])
            self.drag["pushed"] = True
        self.panel.transform.set_values(**values)
        self.drag["applied"] = self.panel.transform.values()
        self.panel._refresh_values()
        self._emitting = True
        try:
            self.panel._emit()             # -> on_transform_changed (3D・2D・重なり誤差)
        finally:
            self._emitting = False

    def cancel_drag(self):
        """いまのドラッグを取り消す: Moving を動かし始めの位置に戻し、「元に戻す」の
        履歴も押す前のままにする (計測を始めたときなど)。ドラッグ中でなければ何もしない。"""
        drag = self.drag
        if drag is None:
            return
        self._apply_timer.stop()
        self._pending = None               # まだ入れていない動きは捨てる
        external = bool(drag.get("external")) \
            or not _same(self.panel.transform.values(), drag["applied"])
        if not external and drag["pushed"]:
            # 最後に値を入れたのが自分なら、途中で操作できなくなっていても戻す
            # (戻さないと、取り消したはずの動きが残り、「元に戻す」にも積まれたままになる)
            controls = self.can_drag()
            self.panel.transform.set_values(**drag["start"])
            drag["applied"] = self.panel.transform.values()
            self.panel._refresh_values()
            self._emitting = True
            try:
                if controls:
                    self.panel._emit()
                else:
                    # _emit は「元に戻す」のボタンを押せるようにしてしまうので、
                    # 操作できない間は値が変わったことだけを知らせる
                    self.panel.transform_changed.emit()
            finally:
                self._emitting = False
        # 元の位置に戻っていれば、_end が積んだ 1 回を取り消して履歴を戻す
        self._end(apply_last=False, external=external)

    def settle(self, commit: bool = True):
        """ドラッグ中なら終わらせる。commit なら今の値で決め (離したのと同じ)、
        そうでなければ取り消して動かし始めの位置に戻す。ドラッグ中でなければ何もしない。"""
        if self.drag is None:
            return
        if commit:
            self._end(apply_last=True)
        else:
            self.cancel_drag()

    @property
    def live_update(self) -> bool:
        """ドラッグ途中の値をパネルに流している最中か (記録する側はこの間を飛ばす)。"""
        return self._emitting

    def _notify_commit(self):
        for listener in list(self.commit_listeners):
            try:
                listener()
            except Exception:                          # noqa: BLE001
                log.exception("move gizmo: commit listener failed")

    def _on_transform_changed(self):
        """パネルの値が変わった。ドラッグ中に自分以外 (元に戻す等) が変えたら印を付ける。"""
        if self.drag is not None and not self._emitting:
            self.drag["external"] = True

    def _end(self, apply_last: bool = True, external: bool = False):
        """ドラッグを終える。値が動いていれば、ここで 1 回だけ「元に戻す」に積む。"""
        self._apply_timer.stop()
        if apply_last:
            self._apply_pending()
        self._pending = None
        drag, self.drag = self.drag, None
        if drag is None:
            return
        external = external or bool(drag.get("external"))
        if not external and drag["pushed"] \
                and not _same(self.panel.transform.values(), drag["start"]):
            # 動かして離した: ドラッグ途中は記録していないので、決まった値をここで知らせる。
            # 外から値が変わったとき (元に戻す等) は、そちらが自分で記録している
            self._notify_commit()
        if not external and drag["pushed"] \
                and _same(self.panel.transform.values(), drag["start"]):
            # 動かしてから元の位置に戻して離した: 積んだ 1 回を取り消し、やり直しの履歴も戻す
            stack = self.panel.undo_stack
            undo = getattr(stack, "_undo", None)
            redo = getattr(stack, "_redo", None)
            if undo and _same(undo[-1], drag["start"]) and redo is not None:
                undo[:] = drag["undo"]
                redo[:] = drag["redo"]
                sync = getattr(self.panel, "_sync_buttons", None)
                if sync is not None and self.can_drag():   # 操作できないときはボタンを触らない
                    sync()
        x, y = self._event_position()
        self.hover = None
        self._set_hover(self.hit(x, y), render=False)
        if self.hover is None:
            self.interactor.setCursor(QtGui.QCursor(QtCore.Qt.ArrowCursor))
        else:
            self.interactor.setCursor(QtGui.QCursor(QtCore.Qt.OpenHandCursor))
        for handle in self.handles.values():
            self._paint(handle)
        self.viewer.render()

    # -- 重なり誤差 -----------------------------------------------------------
    def _on_metric(self, text: str):
        if self.hud.set_metric(parse_metric(text)):
            # 元コードは 3D を描き直した後に重なり誤差を書くので、もう一度描く
            QtCore.QTimer.singleShot(0, self._render_if_alive)

    def _render_if_alive(self):
        if self._observers:
            self.viewer.render()


def install_toggle_action(window, gizmo: MoveGizmo) -> QtWidgets.QAction:
    """G キーで移動ハンドルを隠す・出す。「表示」メニューがあればそこにも入れる。"""
    action = QtWidgets.QAction("移動ハンドル", window)
    action.setCheckable(True)
    action.setChecked(gizmo.enabled)
    action.setShortcut(QtGui.QKeySequence(TOGGLE_SHORTCUT))
    action.setShortcutContext(QtCore.Qt.WindowShortcut)
    action.setToolTip("3D ビューで Moving をつかんで動かすハンドルを表示する (G)")
    action.toggled.connect(gizmo.set_enabled)
    window.addAction(action)
    # メニューバーの直下だけを見る (findChildren で入れ子のメニューまで探すと、作り直して
    # 消えたメニューの古い Python 側の包みを拾い、macOS で落ちることがある)。
    # 移動ハンドルは計測やビューのバーより先に入るので、「表示」が無ければここで作る
    # (後から入る機能は、あるものを使う)
    bar = window.menuBar()
    menu = next((item.menu() for item in bar.actions()
                 if item.menu() is not None and item.text().replace("&", "") == "表示"), None)
    if menu is None:
        menu = bar.addMenu("表示")
    menu.addAction(action)
    return action


def install_move_gizmo(window) -> MoveGizmo | None:
    """3D ビューに Moving の移動ハンドルと、重なり誤差の表示を置く。"""
    panel = getattr(window, "align_panel", None)
    needed = ("transform", "undo_stack", "rows", "current_step", "_refresh_values", "_emit")
    if panel is None or any(not hasattr(panel, n) for n in needed) \
            or not hasattr(getattr(window, "progress", None), "set_metric") \
            or not hasattr(window, "viewer3d"):
        log.warning("位置合わせパネルが想定と違うので、移動ハンドルを置きません")
        return None
    try:
        gizmo = MoveGizmo(window)
    except Exception:                                  # noqa: BLE001
        log.exception("移動ハンドルを置けませんでした")
        return None
    gizmo.action = install_toggle_action(window, gizmo)

    viewer3d = window.viewer3d
    close_viewer = viewer3d.close_viewer

    def close():
        gizmo.detach()               # 描画先を片付ける前にタイマーと監視を外す
        close_viewer()

    viewer3d.close_viewer = close
    return gizmo


def install_drag_settling(window, gizmo: MoveGizmo):
    """保存と復元の前に、途中のドラッグを終わらせる。

    ほかの機能が _collect_settings などを包み終えてから呼ぶ (いちばん外側に置く)。
    - 保存 (明示保存・自動保存・環境設定): 中身を集める前に今の値で決める。決めた値が
      履歴に入り、題名の未保存の印も保存の開始より前に付くので、保存後に正しく消える
    - 復元: 前のセッションのドラッグが新しいセッションに記録されないよう、取り消す。
      復元に失敗したとき・取り消したとき (結果が空) は今のセッションのままなので触らない
    """
    collect = window._collect_settings
    loaded = window._on_session_loaded

    def collect_settings(*args, **kwargs):
        gizmo.settle(commit=True)
        return collect(*args, **kwargs)

    def on_session_loaded(data, *args, **kwargs):
        if data:                                   # 元コードも空の結果では何もしない
            gizmo.settle(commit=False)
        return loaded(data, *args, **kwargs)

    window._collect_settings = collect_settings
    window._on_session_loaded = on_session_loaded
