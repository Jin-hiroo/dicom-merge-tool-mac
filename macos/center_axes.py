"""3D ビューの真ん中 (回転の中心) に重ねて描く XYZ 軸。

元コードの軸の印 (vtkOrientationMarkerWidget と vtkAxesActor。元は左下の小さな印) を
そのまま使い、次のように変える。
- 3D ビューの真ん中に、画面の大きさによらない一定の大きさ (論理ピクセル) で置く
- 見た目は Fusion の軸の印にならう: 矢じりのない細い線 (陰を付けない平らな色。
  X 赤、Y 緑、Z 青) と、線の先の小さな太字の X / Y / Z
- 暗い背景でも明るいモデルの上でも読める色と字にする
- X / Y / Z の字は、軸の線に重ならない場所に毎回置き直す

字の置き場所: vtkAxesActor の字は 3D の決まった点に付くので、軸が手前や奥を向くと
線の先に重なる。そこで vtkAxesActor の字は消し、自分の字 (vtkTextActor) を
軸の印のレンダラーに足して、描くたびに画面上で次のように置く。
- 字は、その軸の線が画面で伸びる向きに出し、3 本のどの線 (線の部品を囲む箱を
  画面に写した点の凸包) にも、先に置いた字にも重ならない、いちばん近い所に置く
  (分離軸の定理で、重ならない最小の距離を計算する)
- 軸がほぼ真っすぐ手前か奥を向くときは、線がほとんど点になるので、
  8 方向のうち、重ならずに最も近くに置ける向きに出す
- 軸の印の領域からはみ出さないように収め、収めて重なるなら別の向きを試す。
  どこにも置けない (とても狭い窓) ときは、その字を出さない
"""
from __future__ import annotations

import logging

import numpy as np
import vtk

log = logging.getLogger("head3Dv1")

# 軸の色 (X, Y, Z)。Fusion と同じ赤・緑・青を、暗い背景で見えるよう少し明るくする
AXIS_COLORS = ((0.95, 0.33, 0.30), (0.42, 0.80, 0.33), (0.33, 0.58, 1.0))
AXIS_NAMES = ("X", "Y", "Z")
AXIS_FONT_SIZE = 13        # 軸の字の大きさ (pt。Retina では VTK が DPI に合わせて大きくする)
AXIS_LINE_WIDTH = 2.0      # 軸の線の太さ (論理ピクセル)
AXES_SIZE = 200            # 真ん中の XYZ 軸の領域 (論理ピクセル、正方形)
AXES_ZOOM = 1.3            # 軸の拡大率 (1 だと領域の 3 分の 1 ほどの長さにしかならない)
LABEL_GAP = 3              # 線と字のすき間 (論理ピクセル)
EPS = 1e-6                 # 境目ちょうどの比較で、浮動小数の誤差を離れているとみなす幅
END_ON = 0.2               # 画面での軸の長さがこの割合より短いと「真っすぐ手前か奥」とみなす
# 軸がほぼ真っすぐ手前か奥を向くときに字を出す向きの候補
FALLBACK_DIRECTIONS = tuple((np.cos(a), np.sin(a)) for a in np.radians(np.arange(8) * 45 + 22.5))
FALLBACK_UNITS = [np.asarray(d) / np.linalg.norm(d) for d in FALLBACK_DIRECTIONS]


def convex_hull(points) -> np.ndarray:
    """2 次元の点の凸包 (反時計回りの頂点)。"""
    pts = sorted(set(map(tuple, np.round(np.asarray(points, float), 6))))
    if len(pts) <= 2:
        return np.asarray(pts, float).reshape(-1, 2)

    def half(seq):
        out: list = []
        for p in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                     - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out
    lower, upper = half(pts), half(reversed(pts))
    return np.asarray(lower[:-1] + upper[:-1], float)


class Obstacle:
    """字が重なってはいけない凸な形 (軸の線、置いた字の枠)。分離軸の候補 (字の枠の 2 辺の
    向きと凸包の各辺の法線) と、各軸に写した範囲を作るときに一度だけ計算しておく。"""

    def __init__(self, points, pad: float = 0.0):
        """pad: 形の外側に足す幅 (線の太さの半分と、なめらかに描くにじみの分)。"""
        hull = convex_hull(points)
        e = np.roll(hull, -1, axis=0) - hull
        n = np.sqrt(e[:, 0] * e[:, 0] + e[:, 1] * e[:, 1])
        keep = n > 1e-9
        self.normals = np.vstack([np.eye(2), np.column_stack([-e[keep, 1], e[keep, 0]])
                                  / n[keep, None]])
        self.empty = len(hull) == 0
        proj = hull @ self.normals.T if not self.empty else np.zeros((1, len(self.normals)))
        self.maxs = proj.max(axis=0) + pad
        self.mins = proj.min(axis=0) - pad


class Obstacles:
    """Obstacle の集まり。描くたびに字の置き場所を何度も確かめるので、全部の
    分離軸を 1 つの配列にまとめて、numpy で一度に計算する。"""

    def __init__(self, items=()):
        self._items: list[Obstacle] = []
        self._arrays = None
        for item in items:
            self.append(item)

    def append(self, item: Obstacle):
        if not item.empty:
            self._items.append(item)
            self._arrays = None

    def __len__(self):
        return len(self._items)

    def arrays(self):
        """(分離軸 M x 2, 上端 M, 下端 M, 形ごとの最初の行)。"""
        if self._arrays is None:
            items = self._items
            starts = np.cumsum([0] + [len(i.normals) for i in items[:-1]]).astype(int)
            self._arrays = (np.vstack([i.normals for i in items]),
                            np.concatenate([i.maxs for i in items]),
                            np.concatenate([i.mins for i in items]), starts)
        return self._arrays

    def margins(self, center, size, gap: float):
        """字の枠の真ん中を center に置いたとき、分離軸ごとの (above, below)。

        枠を d に t だけ動かすと、分離軸 n で離れるのは t * (d . n) >= above か
        t * (d . n) <= below のとき (どちらも gap 込み、境目ちょうども離れているとみなす)。
        """
        n, maxs, mins, _ = self.arrays()
        half = (np.abs(n[:, 0]) * size[0] + np.abs(n[:, 1]) * size[1]) / 2
        c = n @ np.asarray(center, float)
        return maxs + gap + half - c, mins - gap - half - c


def _as_obstacles(obstacles) -> Obstacles:
    return obstacles if isinstance(obstacles, Obstacles) else Obstacles(obstacles)


def fits(center, size, obstacles, gap: float) -> bool:
    """字の枠を center に置いたとき、どの形とも gap 以上離れているか。"""
    obs = _as_obstacles(obstacles)
    if not len(obs):
        return True
    above, below = obs.margins(center, size, gap)
    apart = (above <= EPS) | (below >= -EPS)            # この分離軸で離れている
    return bool(np.logical_or.reduceat(apart, obs.arrays()[3]).all())


def clear_distance(origin, direction, size, obstacles, gap: float) -> float:
    """字の枠 (大きさ size) を origin から direction に動かすとき、どの形とも
    gap 以上離れる最小の距離 t (>= 0)。見つからなければ inf。"""
    d = np.asarray(direction, float)
    return float(_distances(origin, [d / np.linalg.norm(d)], size, obstacles, gap)[0])


def _distances(origin, units, size, obstacles, gap: float) -> np.ndarray:
    """clear_distance を長さ 1 の向き units ごとにまとめて計算する。

    形ごとに分離軸の定理を使う: 分離軸 n で離れるのは t がある値以上か以下の
    ときなので、離れる t の範囲は「t >= 下限のいちばん小さいもの」または
    「t <= 上限のいちばん大きいもの」。すべての形で離れる最小の t は、
    0 か、どれかの形の下限にある。
    """
    obs = _as_obstacles(obstacles)
    if not len(obs):
        return np.zeros(len(units))
    n, _, _, starts = obs.arrays()
    above, below = obs.margins(origin, size, gap)
    above, below = above[:, None], below[:, None]
    s = np.column_stack([n @ d for d in units])          # 分離軸 x 向き
    flat = np.abs(s) < 1e-9                               # 動かしても変わらない分離軸
    always = np.logical_or.reduceat(flat & ((above <= EPS) | (below >= -EPS)), starts)
    safe = np.where(flat, 1.0, s)
    up, down = above / safe, below / safe
    lo = np.minimum.reduceat(np.where(flat, np.inf, np.where(s > 0, up, down)), starts)
    hi = np.maximum.reduceat(np.where(flat, -np.inf, np.where(s > 0, down, up)), starts)
    # 候補 (0 と、各形の正の下限) のうち、すべての形で離れる最小のもの
    cand = np.vstack([np.zeros((1, len(units))), np.where(np.isfinite(lo) & (lo > 0), lo, np.inf)])
    ok = (always[None] | (cand[:, None] >= lo[None] - EPS)
          | (cand[:, None] <= hi[None] + EPS)).all(axis=1) & np.isfinite(cand)
    return np.where(ok, cand, np.inf).min(axis=0)


def place_label(origin, preferred, size, obstacles, gap: float, area, snap=None,
                slack: float = 0.0):
    """字の真ん中の点 (表示座標)。置けなければ None。

    preferred (軸の線が画面で伸びる向き。ほぼ点に見える軸では None) の向きに出し、
    どの形にも重ならない最も近い所に置く。area (left, bottom, right, top) に
    収めるとはみ出す場合は、収めた後でもう一度確かめ、重なるなら 8 方向の候補を
    近い順に試す。字が area より大きければ置かない。
    snap: 実際に描く点にそろえる関数 (ピクセルに丸める)。そろえた後で、
    gap - slack 以上離れているかを確かめ直す (丸めで動く分だけ甘くする)。
    """
    o = np.asarray(origin, float)
    obstacles = _as_obstacles(obstacles)
    left, bottom, right, top = area
    lo = np.array([left + size[0] / 2, bottom + size[1] / 2])
    hi = np.array([right - size[0] / 2, top - size[1] / 2])
    if np.any(hi < lo - EPS):                           # 字が領域より大きい
        return None

    def at(direction, t):
        if not np.isfinite(t):
            return None
        c = np.clip(o + np.asarray(direction) * t, lo, hi)   # 領域からはみ出さないように
        if snap is not None:
            c = snap(c)
            # 丸めで領域の外に出たら、整数ピクセルずつ内側へ戻す (丸めた位置のまま)
            c = c + np.ceil(np.maximum(lo - c - EPS, 0)) - np.ceil(np.maximum(c - hi - EPS, 0))
            if np.any(c < lo - EPS) or np.any(c > hi + EPS):
                return None
        return c if fits(c, size, obstacles, gap - slack) else None

    if preferred is not None:
        c = at(preferred, clear_distance(o, preferred, size, obstacles, gap))
        if c is not None:
            return c
    ts = _distances(o, FALLBACK_UNITS, size, obstacles, gap)
    for t, d in sorted(zip(ts.tolist(), FALLBACK_DIRECTIONS)):
        c = at(d, t)
        if c is not None:
            return c
    return None


def preferred_direction(axis_vector, axis_length: float):
    """字を出したい向き: 軸が画面で十分に長ければ、その軸の向き。
    ほぼ点に見える (真っすぐ手前か奥を向く) なら None。"""
    v = np.asarray(axis_vector, float)
    n = np.linalg.norm(v)
    if axis_length > 0 and n >= END_ON * axis_length:
        return v / n
    return None


class CenterAxes:
    def __init__(self, viewer3d):
        self.viewer = viewer3d
        self.marker = viewer3d._orientation
        self.axes = self.marker.GetOrientationMarker()
        if not isinstance(self.axes, vtk.vtkAxesActor):
            raise TypeError("軸の印が vtkAxesActor ではありません")
        self.window = viewer3d.interactor.GetRenderWindow()
        self.renderer = self.marker.GetRenderer()       # 軸の印を描くレンダラー
        self._label_dpi = None
        self._line_ratio = None
        self._sizes = [(0.0, 0.0)] * 3
        self._offsets = [(0.0, 0.0)] * 3
        self._state = self._bounds = None

        parts = vtk.vtkPropCollection()
        self.axes.GetActors(parts)                       # 棒 3 本と先の円すい 3 つ
        self._parts = [parts.GetItemAsObject(i) for i in range(parts.GetNumberOfItems())]

        # 途中で失敗したら、付けたものを外して元の左下の軸の印のまま残す
        self.labels: list[vtk.vtkTextActor] = []
        self._observers: list[tuple[object, int]] = []
        self._saved = None
        try:
            self._saved = self._snapshot()
            for name, color in zip(AXIS_NAMES, AXIS_COLORS):
                self.labels.append(self._add_label(name, color))
            # 軸の印は優先度 1 の監視でカメラを領域に合わせるので、それより先に置き直す
            self._observe(viewer3d.renderer, "StartEvent", self._place, 2.0)
            self._observe(self.renderer, "StartEvent", self._place_labels)
            self._style_axes()
        except Exception:
            self.detach()
            for label in self.labels:
                self.renderer.RemoveViewProp(label)
            self.labels = []
            if self._saved is not None:
                self._restore(self._saved)
            raise

    def _observe(self, obj, event: str, callback, priority: float = 0.0):
        self._observers.append((obj, obj.AddObserver(event, callback, priority)))

    def detach(self):
        for obj, tag in self._observers:
            try:
                obj.RemoveObserver(tag)
            except Exception:                          # noqa: BLE001
                pass
        self._observers = []

    # -- 部品 -------------------------------------------------------------
    def _snapshot(self) -> dict:
        """元の軸の印の見た目 (失敗したときに戻すため)。"""
        axes = self.axes
        props = []
        for prop in (*self._shaft_props(), *self._tip_props()):
            copy = vtk.vtkProperty()
            copy.DeepCopy(prop)
            props.append((prop, copy))
        return {
            "shaft_type": axes.GetShaftType(),
            "shaft_length": axes.GetNormalizedShaftLength(),
            "tip_length": axes.GetNormalizedTipLength(),
            "labels": axes.GetAxisLabels(),
            "zoom": self.marker.GetZoom() if hasattr(self.marker, "GetZoom") else None,
            "props": props,
        }

    def _restore(self, saved: dict):
        axes = self.axes
        axes.SetShaftType(saved["shaft_type"])
        axes.SetNormalizedShaftLength(*saved["shaft_length"])
        axes.SetNormalizedTipLength(*saved["tip_length"])
        axes.SetAxisLabels(saved["labels"])
        if saved["zoom"] is not None:
            self.marker.SetZoom(saved["zoom"])
        for prop, copy in saved["props"]:
            prop.DeepCopy(copy)

    def _style_axes(self):
        axes = self.axes
        for shaft, tip, color in zip(self._shaft_props(), self._tip_props(), AXIS_COLORS):
            for prop in (shaft, tip):
                prop.SetColor(*color)
                prop.LightingOff()                       # 陰を付けない平らな色
            tip.SetOpacity(0.0)                          # 矢じりは描かない
        # 矢じりのない細い線 (矢じりの長さを 0 にして、線を先まで伸ばす)
        axes.SetShaftTypeToLine()
        axes.SetNormalizedShaftLength(1.0, 1.0, 1.0)
        axes.SetNormalizedTipLength(0.0, 0.0, 0.0)
        axes.AxisLabelsOff()                             # 字は自分で置く (_place_labels)
        self._set_line_width(1.0)
        if hasattr(self.marker, "SetZoom"):
            self.marker.SetZoom(AXES_ZOOM)

    def _shaft_props(self):
        a = self.axes
        return (a.GetXAxisShaftProperty(), a.GetYAxisShaftProperty(), a.GetZAxisShaftProperty())

    def _tip_props(self):
        a = self.axes
        return (a.GetXAxisTipProperty(), a.GetYAxisTipProperty(), a.GetZAxisTipProperty())

    def _set_line_width(self, ratio: float):
        """線の太さは実ピクセルで決まるので、Retina では倍にする。"""
        self._line_ratio = ratio
        for prop in self._shaft_props():
            prop.SetLineWidth(AXIS_LINE_WIDTH * ratio)

    def _add_label(self, text: str, color) -> vtk.vtkTextActor:
        actor = vtk.vtkTextActor()
        actor.SetInput(text)
        prop = actor.GetTextProperty()
        prop.SetColor(*color)
        prop.SetFontSize(AXIS_FONT_SIZE)
        prop.BoldOn()
        prop.ItalicOff()
        prop.ShadowOn()                                  # 明るいモデルの上でも読める
        prop.SetShadowOffset(1, -1)
        prop.SetJustificationToCentered()
        prop.SetVerticalJustificationToCentered()
        prop.UseTightBoundingBoxOn()                     # 字の形の真ん中を点に合わせる
        actor.PickableOff()
        self.renderer.AddViewProp(actor)                 # 最後に足す (途中で失敗しても残さない)
        return actor

    # -- 描画のたびに -------------------------------------------------------
    def _pixel_ratio(self) -> float:
        """VTK の座標は実ピクセル (Retina では論理ピクセルの 2 倍)。"""
        try:
            return float(self.viewer.interactor.devicePixelRatioF())
        except Exception:                              # noqa: BLE001
            return 1.0

    def _place(self, *_):
        """軸の印を 3D ビューの真ん中に、一定の大きさの正方形で置く。"""
        w, h = self.window.GetSize()
        if w <= 0 or h <= 0:
            return
        ratio = self._pixel_ratio()
        if ratio != self._line_ratio:
            self._set_line_width(ratio)
        a = max(1.0, min(AXES_SIZE * ratio, w, h))      # 小さい窓では窓に収める
        x0, y0 = (w - a) / 2, (h - a) / 2
        viewport = (x0 / w, y0 / h, (x0 + a) / w, (y0 + a) / h)
        if not np.allclose(self.marker.GetViewport(), viewport):
            self.marker.SetViewport(*viewport)

    def _matrix(self) -> tuple:
        ren = self.renderer
        return ren.GetActiveCamera().GetCompositeProjectionTransformMatrix(
            ren.GetTiledAspectRatio(), -1, 1).GetData()

    def _projector(self, m=None):
        """3D の点 (N x 3) を表示座標 (N x 2) に写す関数 (WorldToDisplay と同じ計算を
        行列でまとめて行う。点ごとに VTK を呼ぶと描くたびに時間がかかるため)。"""
        mat = np.reshape(self._matrix() if m is None else m, (4, 4))
        w, h = self.window.GetSize()
        vx0, vy0, vx1, vy1 = self.renderer.GetViewport()

        def project(points) -> np.ndarray:
            pts = np.atleast_2d(np.asarray(points, float))
            hom = np.hstack([pts, np.ones((len(pts), 1))]) @ mat.T
            ndc = hom[:, :2] / hom[:, 3:4]
            x = (ndc[:, 0] + 1) / 2 * (vx1 - vx0) * w + vx0 * w
            y = (ndc[:, 1] + 1) / 2 * (vy1 - vy0) * h + vy0 * h
            return np.column_stack([x, y])
        return project

    def _corners(self, bounds) -> list:
        """軸ごとの、線の部品 (棒と、長さ 0 の矢じり) を囲む箱の角 (部品の大きさで覚える)。"""
        if bounds != self._bounds:
            corners: list[list] = [[], [], []]
            for b in bounds:
                center = np.array([(b[0] + b[1]) / 2, (b[2] + b[3]) / 2, (b[4] + b[5]) / 2])
                corners[int(np.argmax(np.abs(center)))] += [
                    (x, y, z) for x in b[0:2] for y in b[2:4] for z in b[4:6]]
            self._bounds = bounds
            self._corner_points = [np.asarray(c, float).reshape(-1, 3) for c in corners]
        return self._corner_points

    def _measure(self, dpi: float):
        """字の枠の大きさと、置く点から見た枠の真ん中のずれ (影は右下に出るので枠は
        置く点に対して上下左右に同じではない)。"""
        text = vtk.vtkTextRenderer.GetInstance()
        sizes, offsets = [], []
        for actor in self.labels:
            box = [0, 0, 0, 0]
            if text.GetBoundingBox(actor.GetTextProperty(), actor.GetInput(), box,
                                   int(round(dpi))):
                # box は端のピクセルを含む範囲
                sizes.append((float(box[1] - box[0] + 1), float(box[3] - box[2] + 1)))
                offsets.append(((box[0] + box[1] + 1) / 2, (box[2] + box[3] + 1) / 2))
            else:
                sizes.append((0.0, 0.0))
                offsets.append((0.0, 0.0))
        self._sizes = sizes
        self._offsets = offsets

    def _place_labels(self, *_):
        """字を線に重ならない場所に置く (軸の印のカメラが今の向きになった後に呼ばれる)。"""
        m = self._matrix()
        dpi, ratio = self.window.GetDPI(), self._pixel_ratio()
        state = (m, self.window.GetSize(), self.renderer.GetViewport(), dpi, ratio,
                 self.axes.GetTotalLength(), tuple(part.GetBounds() for part in self._parts))
        if state == self._state:
            return                      # 何も動いていなければ字もそのまま
        self._state = state
        if dpi != self._label_dpi:
            self._label_dpi = dpi
            self._measure(dpi)
        gap = LABEL_GAP * ratio
        lengths = state[5]
        corners = self._corners(state[6])
        counts = np.cumsum([5] + [len(c) for c in corners])
        # 真ん中、画面の右向きの 1、各軸の線の先、線の部品の角をまとめて写す
        points = self._projector(m)(np.vstack([np.zeros((1, 3)), self._camera_right()[None],
                                               np.diag(lengths), *corners]))
        origin = points[0]
        unit = np.linalg.norm(points[1] - origin)
        tips = points[2:5]
        # 線は太さの半分と、なめらかに描くにじみ (1 ピクセル) の分だけ太らせて考える
        pad = AXIS_LINE_WIDTH * ratio / 2 + 1.0
        obstacles = Obstacles(Obstacle(points[a:b], pad) for a, b in zip(counts, counts[1:]))
        w, h = state[1]
        vx0, vy0, vx1, vy1 = state[2]
        # VTK は領域の端をピクセルに丸めて切り取るので、内側の整数ピクセルに 1 つ余裕を持たせる
        area = (np.ceil(vx0 * w) + 1, np.ceil(vy0 * h) + 1,
                np.floor(vx1 * w) - 1, np.floor(vy1 * h) - 1)
        wanted = [preferred_direction(tips[i] - origin, unit * lengths[i]) for i in range(3)]
        # 向きが決まっている字から置き、置いた字の枠も後の字がよける形に加える
        for i in sorted(range(3), key=lambda i: wanted[i] is None):
            actor, size = self.labels[i], self._sizes[i]
            offset = np.asarray(self._offsets[i])

            def snap(c, offset=offset):
                """字の位置は整数ピクセルなので、丸めた後の枠の真ん中にそろえる。"""
                return np.round(c - offset) + offset
            center = place_label(origin, wanted[i], size, obstacles, gap, area,
                                 snap=snap, slack=1.0)
            if center is None:                          # どこにも置けない (とても狭い窓)
                actor.VisibilityOff()
                continue
            actor.VisibilityOn()
            x, y = np.round(center - offset).astype(int)
            actor.SetDisplayPosition(int(x), int(y))
            half = np.asarray(size) / 2
            obstacles.append(Obstacle([center - half, center + half,
                                       center + [half[0], -half[1]], center + [-half[0], half[1]]]))

    def _camera_right(self) -> np.ndarray:
        """画面の右向きの、長さ 1 の向き (軸の印のカメラ)。"""
        cam = self.renderer.GetActiveCamera()
        right = np.cross(cam.GetDirectionOfProjection(), cam.GetViewUp())
        n = np.linalg.norm(right)
        return right / n if n > 1e-9 else np.array([1.0, 0.0, 0.0])


def install_center_axes(viewer3d) -> CenterAxes | None:
    """元コードの軸の印を、3D ビューの真ん中の見やすい XYZ 軸にする。"""
    try:
        axes = CenterAxes(viewer3d)
    except Exception:                                  # noqa: BLE001
        log.exception("XYZ 軸を真ん中に置けませんでした")
        return None
    close_viewer = viewer3d.close_viewer

    def close():
        axes.detach()                # 描画先を片付ける前に監視を外す
        close_viewer()

    viewer3d.close_viewer = close
    return axes
