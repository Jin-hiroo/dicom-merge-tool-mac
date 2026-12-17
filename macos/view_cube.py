"""3D ビューの右上に置くビューキューブ (元コードの視点ボタンの代わり)。

面には FRONT や TOP などの英語の字があり、3D の向きに合わせて一緒に回る。
- 面を押すとその向きから見る (元コードの視点ボタンと同じ向き。画面の上は、
  押した面の字がまっすぐ読める向きにする)
- 辺や角を押すと斜めから見る
- 左上の家のアイコンで正面に戻し、全体が収まるようにする
カメラは滑らかに回して切り替える。

VTK のレイヤー 2 に小さなレンダラーを重ねて描く (Qt の部品を VTK の上に重ねると
macOS で透けないことがあるため)。クリックは元の操作スタイルのイベントに
割り込んで受け、キューブの外なら元の回転・移動にそのまま渡す。
"""
from __future__ import annotations

import logging

import numpy as np
import vtk
from PyQt5 import QtCore, QtGui
from scipy.spatial.transform import Rotation, Slerp
from vtkmodules.util import numpy_support

from mac_style import ACCENT, ui_font

log = logging.getLogger("head3Dv1")

SIZE = 112                 # キューブの領域 (論理ピクセル、正方形)
MARGIN = 6                 # 3D ビューの右上の角からの余白
HOME_SIZE = 0.2            # 家のアイコンの大きさ (領域に対する割合)
EDGE = 0.2                 # 面の端からこの幅までは辺・角として扱う (面の一辺 = 1)
DURATION_MS = 260
FACE_COLOR = "#cfd4dc"
FACE_BORDER = "#9aa1ad"
TEXT_COLOR = "#252830"
ICON_COLOR = "#aeb4bf"
HOME = "home"
FRONT = "前 (A)"
# 面の字 (カメラを置く向き -> 字)。向きと左右は元コードの視点ボタンと同じ
FACE_LABELS = {
    (0, -1, 0): "FRONT", (0, 1, 0): "BACK",
    (-1, 0, 0): "LEFT", (1, 0, 0): "RIGHT",
    (0, 0, 1): "TOP", (0, 0, -1): "BOTTOM",
}


def _unit(v) -> np.ndarray:
    v = np.asarray(v, float)
    n = np.linalg.norm(v)
    return v / n if n > 1e-9 else v


def up_for(direction) -> np.ndarray:
    """その向きから見たときの画面の上。体軸 (Z) が上に来るようにする。

    真上・真下から見るときは、前から上・下へ回り込んだときと同じ向き (上の面は
    後ろ側、下の面は前側が画面の上) にする。面の字もこの向きに書くので、
    斜め前から見ても、面を押して真上から見ても字がまっすぐ読める。
    """
    d = _unit(direction)
    z = np.array([0.0, 0.0, 1.0])
    up = z - np.dot(z, d) * d
    if np.linalg.norm(up) < 1e-6:
        up = np.array([0.0, 1.0, 0.0]) if d[2] > 0 else np.array([0.0, -1.0, 0.0])
    return _unit(up)


def region_at(point, edge: float = EDGE) -> tuple[int, int, int]:
    """キューブ表面の点 (各座標 -0.5..0.5) が、どの面・辺・角かを向きで返す。"""
    p = np.asarray(point, float)
    axis = int(np.argmax(np.abs(p)))
    out = [0, 0, 0]
    for i in range(3):
        if i == axis or abs(p[i]) > 0.5 - edge:
            out[i] = 1 if p[i] > 0 else -1
    return tuple(out)


def region_patches(region, edge: float = EDGE, lift: float = 0.004) -> vtk.vtkPolyData:
    """面・辺・角の範囲を、キューブの表面に少し浮かせた四角の集まりで返す (強調表示用)。"""
    points = vtk.vtkPoints()
    polys = vtk.vtkCellArray()
    for axis in range(3):
        if region[axis] == 0:
            continue
        ranges = []
        for i in range(3):
            if i == axis:
                ranges.append(None)
            elif region[i] == 0:
                ranges.append((-0.5 + edge, 0.5 - edge))
            else:
                ranges.append(tuple(sorted((region[i] * (0.5 - edge), region[i] * 0.5))))
        (a, b) = [i for i in range(3) if i != axis]
        corners = ((0, 0), (1, 0), (1, 1), (0, 1))
        ids = []
        for ca, cb in corners:
            p = [0.0, 0.0, 0.0]
            p[axis] = region[axis] * (0.5 + lift)
            p[a] = ranges[a][ca]
            p[b] = ranges[b][cb]
            ids.append(points.InsertNextPoint(p))
        polys.InsertNextCell(4, ids)
    poly = vtk.vtkPolyData()
    poly.SetPoints(points)
    poly.SetPolys(polys)
    return poly


def _texture(image: QtGui.QImage) -> vtk.vtkTexture:
    image = image.convertToFormat(QtGui.QImage.Format_RGBA8888)
    w, h = image.width(), image.height()
    ptr = image.constBits()
    ptr.setsize(image.bytesPerLine() * h)
    rows = np.frombuffer(ptr, np.uint8).reshape(h, image.bytesPerLine())
    rgba = rows[:, :w * 4].reshape(h, w, 4)[::-1].copy()     # VTK は下の行から
    data = vtk.vtkImageData()
    data.SetDimensions(w, h, 1)
    scalars = numpy_support.numpy_to_vtk(rgba.reshape(-1, 4), deep=True,
                                         array_type=vtk.VTK_UNSIGNED_CHAR)
    data.GetPointData().SetScalars(scalars)
    tex = vtk.vtkTexture()
    tex.SetInputData(data)
    tex.InterpolateOn()
    tex.MipmapOn()
    return tex


def face_font(px: int) -> QtGui.QFont:
    """どの面も同じ大きさの字にする (いちばん長い BOTTOM が面に収まる大きさ)。"""
    font = ui_font(QtGui.QFont())
    font.setWeight(QtGui.QFont.DemiBold)
    size = int(px * 0.3)
    while size > 8:
        font.setPixelSize(size)
        widest = max(QtGui.QFontMetrics(font).horizontalAdvance(t)
                     for t in FACE_LABELS.values())
        if widest <= px * 0.84:
            break
        size -= 2
    return font


def face_image(text: str, px: int = 256) -> QtGui.QImage:
    img = QtGui.QImage(px, px, QtGui.QImage.Format_RGBA8888)
    img.fill(QtGui.QColor(FACE_COLOR))
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setRenderHint(QtGui.QPainter.TextAntialiasing)
    pen = QtGui.QPen(QtGui.QColor(FACE_BORDER))
    pen.setWidth(max(2, px // 64))
    p.setPen(pen)
    p.drawRect(QtCore.QRectF(1, 1, px - 2, px - 2))
    p.setFont(face_font(px))
    p.setPen(QtGui.QColor(TEXT_COLOR))
    p.drawText(QtCore.QRectF(0, 0, px, px), QtCore.Qt.AlignCenter, text)
    p.end()
    return img


def home_image(color: str, px: int = 96) -> QtGui.QImage:
    img = QtGui.QImage(px, px, QtGui.QImage.Format_RGBA8888)
    img.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    s = px / 24.0                                     # 24 の格子で描く
    path = QtGui.QPainterPath()
    path.moveTo(3 * s, 11.5 * s)
    path.lineTo(12 * s, 3.5 * s)
    path.lineTo(21 * s, 11.5 * s)
    path.moveTo(5.5 * s, 9.5 * s)
    path.lineTo(5.5 * s, 20.5 * s)
    path.lineTo(10 * s, 20.5 * s)
    path.lineTo(10 * s, 14.5 * s)
    path.lineTo(14 * s, 14.5 * s)
    path.lineTo(14 * s, 20.5 * s)
    path.lineTo(18.5 * s, 20.5 * s)
    path.lineTo(18.5 * s, 9.5 * s)
    pen = QtGui.QPen(QtGui.QColor(color), 2.2 * s, QtCore.Qt.SolidLine,
                     QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
    p.setPen(pen)
    p.drawPath(path)
    p.end()
    return img


def _rgb(color: str) -> tuple[float, float, float]:
    c = QtGui.QColor(color)
    return c.redF(), c.greenF(), c.blueF()


class ViewCube:
    def __init__(self, viewer3d, directions: dict):
        self.viewer = viewer3d
        self.directions = directions               # 元コードの VIEW_DIRECTIONS
        self.interactor = viewer3d.interactor
        self.window = self.interactor.GetRenderWindow()
        self.style = self.interactor.GetInteractorStyle()
        self.hover = None
        self.pressed = None
        self._anim = None

        self.renderer = vtk.vtkRenderer()
        self.renderer.InteractiveOff()
        self.renderer.SetLayer(2)             # 真ん中の XYZ 軸 (レイヤー 1、center_axes.py) より手前
        cam = self.renderer.GetActiveCamera()
        cam.ParallelProjectionOn()
        cam.SetParallelScale(1.0)

        self._faces = {}
        for name, (direction, _up) in directions.items():
            label = FACE_LABELS.get(tuple(int(v) for v in direction), name)
            self._faces[name] = self._add_face(label, direction, up_for(direction))

        self.highlight = vtk.vtkActor()
        self.highlight.SetMapper(vtk.vtkPolyDataMapper())
        prop = self.highlight.GetProperty()
        prop.SetColor(*_rgb(ACCENT))
        prop.SetOpacity(0.55)
        prop.LightingOff()
        self.highlight.PickableOff()
        self.highlight.VisibilityOff()
        self.renderer.AddActor(self.highlight)

        self._home_tex = {False: _texture(home_image(ICON_COLOR)),
                          True: _texture(home_image("#ffffff"))}
        self.home = self._add_home()

        self.picker = vtk.vtkCellPicker()
        self.picker.SetTolerance(0.0005)
        self.picker.PickFromListOn()
        for actor in self._faces.values():
            self.picker.AddPickList(actor)

        self.timer = QtCore.QTimer(viewer3d)
        self.timer.setInterval(15)
        self.timer.timeout.connect(self._step)
        self.clock = QtCore.QElapsedTimer()

        # 部品が全部できてから元の 3D ビューにつなぐ。途中で失敗したら外して元に戻す
        self._observers: list[tuple[object, int]] = []
        self._layers = self.window.GetNumberOfLayers()
        try:
            self._attach()
        except Exception:
            self.detach()
            raise

    def _observe(self, obj, event: str, callback, priority: float = 0.0):
        self._observers.append((obj, obj.AddObserver(event, callback, priority)))

    def _attach(self):
        if self._layers < 3:
            self.window.SetNumberOfLayers(3)
        self.window.AddRenderer(self.renderer)
        self._observe(self.viewer.renderer, "StartEvent", self._sync)
        # 操作スタイルに付けた監視は元の処理の代わりに呼ばれる (外れたら元の処理に渡す)
        self._observe(self.style, "LeftButtonPressEvent", self._on_press)
        self._observe(self.style, "LeftButtonReleaseEvent", self._on_release)
        self._observe(self.style, "MouseMoveEvent", self._on_move)
        self._observe(self.style, "LeaveEvent", self._on_leave)
        # ほかのボタンやホイールで触ったら、回している途中でもそこで止める
        iren = self.window.GetInteractor()
        for event in ("RightButtonPressEvent", "MiddleButtonPressEvent",
                      "MouseWheelForwardEvent", "MouseWheelBackwardEvent"):
            self._observe(iren, event, self.cancel, 1.0)

    def detach(self):
        """3D ビューから外す (終了時、または作る途中で失敗したとき)。"""
        self.timer.stop()
        self._anim = None
        for obj, tag in self._observers:
            try:
                obj.RemoveObserver(tag)
            except Exception:                          # noqa: BLE001
                pass
        self._observers = []
        try:
            if self.window.HasRenderer(self.renderer):
                self.window.RemoveRenderer(self.renderer)
            self.window.SetNumberOfLayers(self._layers)
        except Exception:                              # noqa: BLE001
            pass

    # -- 部品 -------------------------------------------------------------
    def _add_face(self, text, direction, up) -> vtk.vtkActor:
        d = np.asarray(direction, float)
        u = np.asarray(up, float)
        right = np.cross(-d, u)                       # 画面の右 = 視線 x 上
        origin = 0.5 * d - 0.5 * right - 0.5 * u
        plane = vtk.vtkPlaneSource()
        plane.SetOrigin(*origin)
        plane.SetPoint1(*(origin + right))           # テクスチャの右
        plane.SetPoint2(*(origin + u))               # テクスチャの上
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(plane.GetOutputPort())
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        actor.SetTexture(_texture(face_image(text)))
        prop = actor.GetProperty()
        prop.SetAmbient(0.45)
        prop.SetDiffuse(0.6)
        prop.SetSpecular(0.0)
        self.renderer.AddActor(actor)
        return actor

    def _add_home(self) -> vtk.vtkTexturedActor2D:
        lo, hi = 0.02, 0.02 + HOME_SIZE
        points = vtk.vtkPoints()
        for x, y in ((lo, 1 - hi), (hi, 1 - hi), (hi, 1 - lo), (lo, 1 - lo)):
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
        coord = vtk.vtkCoordinate()
        coord.SetCoordinateSystemToNormalizedViewport()
        mapper = vtk.vtkPolyDataMapper2D()
        mapper.SetInputData(poly)
        mapper.SetTransformCoordinate(coord)
        actor = vtk.vtkTexturedActor2D()
        actor.SetMapper(mapper)
        actor.SetTexture(self._home_tex[False])
        self.renderer.AddViewProp(actor)
        return actor

    # -- 描画のたびに -------------------------------------------------------
    def _pixel_ratio(self) -> float:
        """VTK の座標は実ピクセル (Retina では論理ピクセルの 2 倍)。"""
        try:
            return float(self.interactor.devicePixelRatioF())
        except Exception:                              # noqa: BLE001
            return 1.0

    def _sync(self, *_):
        """右上に置き直し、元のカメラと同じ向きにする。"""
        w, h = self.window.GetSize()
        if w <= 0 or h <= 0:
            return
        ratio = self._pixel_ratio()
        s, m = SIZE * ratio, MARGIN * ratio
        self.renderer.SetViewport(max(0.0, (w - m - s) / w), max(0.0, (h - m - s) / h),
                                  (w - m) / w, (h - m) / h)
        main = self.viewer.renderer.GetActiveCamera()
        dop = np.asarray(main.GetDirectionOfProjection())
        cam = self.renderer.GetActiveCamera()
        cam.SetFocalPoint(0, 0, 0)
        cam.SetPosition(*(-dop * 10))
        cam.SetViewUp(*main.GetViewUp())
        cam.SetClippingRange(5, 15)

    def hit(self, x: int, y: int):
        """表示座標 (VTK の向き、下が 0) にあるもの: HOME、面・辺・角の向き、または None。"""
        if not self.renderer.IsInViewport(x, y):
            return None
        x0, y0, x1, y1 = self.renderer.GetViewport()
        w, h = self.window.GetSize()
        nx = (x - x0 * w) / max(1.0, (x1 - x0) * w)
        ny = (y - y0 * h) / max(1.0, (y1 - y0) * h)
        if 0.0 <= nx <= 0.04 + HOME_SIZE and ny >= 0.96 - HOME_SIZE:
            return HOME
        if self.picker.Pick(x, y, 0, self.renderer):
            return region_at(self.picker.GetPickPosition())
        return None

    # -- マウス -------------------------------------------------------------
    def _event_hit(self):
        x, y = self.interactor.GetEventPosition()
        return self.hit(x, y)

    def _on_press(self, *_):
        self.cancel()                 # 回している途中なら、いま見えている向きで止める
        target = self._event_hit()
        if target is None:
            self.style.OnLeftButtonDown()
            return
        self.pressed = target

    def _on_release(self, *_):
        if self.pressed is None:
            self.style.OnLeftButtonUp()
            return
        target, self.pressed = self.pressed, None
        if self._event_hit() == target:
            self.go(target)

    def _on_move(self, *_):
        busy = self.style.GetState() != 0             # 回転・移動の最中は強調しない
        self.set_hover(None if busy else self._event_hit())
        self.style.OnMouseMove()

    def _on_leave(self, *_):
        self.set_hover(None)
        self.style.OnLeave()

    def set_hover(self, target):
        if target == self.hover:
            return
        self.hover = target
        if target is None or target == HOME:
            self.highlight.VisibilityOff()
        else:
            self.highlight.GetMapper().SetInputData(region_patches(target))
            self.highlight.VisibilityOn()
        self.home.SetTexture(self._home_tex[target == HOME])
        cursor = QtCore.Qt.PointingHandCursor if target is not None else QtCore.Qt.ArrowCursor
        self.interactor.setCursor(QtGui.QCursor(cursor))
        self.viewer.render()

    # -- 視点を変える -------------------------------------------------------
    def view_for(self, target):
        """押したものに対応する (カメラを置く向き, 画面の上)。"""
        d = _unit(self.directions[FRONT][0] if target == HOME else target)
        return d, up_for(d)

    def go(self, target):
        direction, up = self.view_for(target)
        cam = self.viewer.renderer.GetActiveCamera()
        start = _frame(-np.asarray(cam.GetDirectionOfProjection()), cam.GetViewUp())
        end = _frame(direction, up)
        self._anim = {
            "slerp": Slerp([0.0, 1.0], Rotation.from_matrix([start, end])),
            "direction": direction, "up": up,
            "fit": target == HOME,
        }
        self.set_hover(None)          # 回ると強調した場所がマウスの下からずれるので消す
        self.clock.start()
        self.timer.start()
        self._step()

    def stop(self):
        """回し終えた向きまで一気に進める。"""
        if self._anim is not None:
            self.timer.stop()
            self._finish()

    def cancel(self, *_):
        """いまの向きのまま回すのをやめる。"""
        self.timer.stop()
        self._anim = None

    def _step(self):
        anim = self._anim
        if anim is None:
            self.timer.stop()
            return
        t = min(1.0, self.clock.elapsed() / DURATION_MS)
        if t >= 1.0:
            self.timer.stop()
            self._finish()
            return
        eased = 1 - (1 - t) ** 3
        m = anim["slerp"]([eased]).as_matrix()[0]
        self._place(m[:, 2], m[:, 1])

    def _finish(self):
        anim, self._anim = self._anim, None
        if anim is None:
            return
        self._place(anim["direction"], anim["up"])
        if anim["fit"]:
            self.viewer.reset_camera()
        self._refresh_hover()

    def _refresh_hover(self):
        """回し終えたら、マウスの下にあるものを強調し直す。"""
        if self.interactor.underMouse() and self.style.GetState() == 0:
            self.set_hover(self._event_hit())

    def _place(self, direction, up):
        cam = self.viewer.renderer.GetActiveCamera()
        focal = np.asarray(cam.GetFocalPoint())
        cam.SetPosition(*(focal + _unit(direction) * cam.GetDistance()))
        cam.SetViewUp(*_unit(up))
        self.viewer.renderer.ResetCameraClippingRange()
        self.viewer.render()


def _frame(back, up) -> np.ndarray:
    """カメラの向きを回転行列にする (列: 右, 上, 視点の側)。"""
    b = _unit(back)
    u = np.asarray(up, float)
    u = u - np.dot(u, b) * b
    u = _unit(u if np.linalg.norm(u) > 1e-6 else up_for(b))
    return np.column_stack([np.cross(u, b), u, b])


def install_view_cube(viewer3d, directions: dict | None = None) -> ViewCube | None:
    """右上にビューキューブを置く。"""
    try:
        if directions is None:
            from app.ui.viewer3d import VIEW_DIRECTIONS as directions
        cube = ViewCube(viewer3d, directions)
    except Exception:                                  # noqa: BLE001
        log.exception("ビューキューブを作れませんでした")
        return None

    close_viewer = viewer3d.close_viewer

    def close():
        cube.detach()                # 描画先を片付ける前にタイマーと監視を外す
        close_viewer()

    viewer3d.close_viewer = close
    return cube
