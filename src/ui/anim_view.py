"""B 区：GIF 动画预览（M3）+ 左侧方向/动作按钮矩阵 + 底部整行控制条。

布局（M8，M35 改回独立列）：
- 外层 QVBoxLayout：
    - 内嵌 QHBoxLayout：左 = ButtonMatrix 纵列（独立列，不遮挡画布）| 右 = canvas
    - 底部 = 控制条（QHBoxLayout），跨左+右整行
- 100% 原尺寸、透明无边框、并集 bbox 对齐
- 播放 / 暂停、FPS 滑杆 (1–60)、上一帧 / 下一帧、循环模式
- 默认透明融入 UI，可切换棋盘格背景（方便检查 alpha 毛边）
- A 区点击某帧 → goto_frame(idx) 跳转并暂停

显向 overlay（M8，M35 弱化 + 双色区分）：
- 3x3 网格（中心留给动画帧），8 个方向热区：NW/N/NE/W/E/SW/S/SE
- 沉浸式：仅 hover / 拖拽时显示该方向热区，离开画布后全部隐藏
- 视觉弱化：格子淡到「能区分、知道可点」即可；金色 = 当前方向，米白 = 悬浮指向
- 点击某方向 = 触发 direction_overlay_clicked(direction)，等同按钮矩阵的方向点击
- 按住并拖拽：以画布中心为原点计算角度，按 45° 分桶连续切换方向 → 模拟 idle 旋转
- 不在当前模板 directions 内的方向（如 W/NE/SW）不响应点击/拖拽
"""
from __future__ import annotations

import math

import numpy as np
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer, Signal, QPointF, QRectF, QSize
from PySide6.QtGui import (QBrush, QColor, QImage, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient)
from PySide6.QtWidgets import (
    QAbstractScrollArea, QButtonGroup, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

from . import stage_decor
from .hover_scroll import enable_hover_scroll
from .worker import DecodeWorker


FPS_MIN, FPS_MAX = 1, 60

# 左侧按钮矩阵独立列宽度（M35：独立列布局，不再悬浮遮挡画布）
LEFT_PANEL_WIDTH = 96

# 8 方向网格槽位：(方向名, (row, col))；中心 (1,1) 留空放动画
OVERLAY_SLOTS: list[tuple[str, tuple[int, int]]] = [
    ("NW", (0, 0)), ("N", (0, 1)), ("NE", (0, 2)),
    ("W",  (1, 0)),               ("E",  (1, 2)),
    ("SW", (2, 0)), ("S", (2, 1)), ("SE", (2, 2)),
]

# 屏幕 y 向下时，atan2(dy, dx) 角度 → 方向映射（按 45° 分桶，中心偏移 22.5°）
ANGLE_TO_DIR = ["E", "SE", "S", "SW", "W", "NW", "N", "NE"]


class _MatrixScrollArea(QScrollArea):
    """QScrollArea 子类：viewport 尺寸变化时同步 widget 宽度，避免 widget 比 viewport 宽被裁边。

    setWidgetResizable(True) + 在 resizeEvent 里 setFixedWidth(viewport.width()) 双保险：
    offscreen / 某些主题下 widgetResizable 不生效导致 widget 比 viewport 宽被裁边，
    这里主动同步 widget 宽度到 viewport。
    """

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        w = self.widget()
        if w is not None:
            vp_w = self.viewport().width()
            if vp_w > 0:
                w.setFixedWidth(vp_w)


def _img_to_pixmap(img) -> QPixmap:
    arr = np.asarray(img.convert("RGBA"))
    h, w = arr.shape[:2]
    qimg = QImage(arr.tobytes(), w, h, w * 4, QImage.Format_RGBA8888)
    return QPixmap.fromImage(qimg)


class _AnimCanvas(QLabel):
    """带可选棋盘格背景 + 显向 overlay 的画布，居中绘制当前帧。"""

    direction_overlay_clicked = Signal(str)  # 点击/拖拽某方向热区时发出
    zoom_changed = Signal(str)               # M44.2c：Ctrl+滚轮改了缩放档位（"fit" / "1" / "2" / "4"）

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("background: transparent; border: none;")
        self._pixmap: QPixmap | None = None
        self._checker = False
        self._cell = 16
        # M36：空帧提示（当前序列全部为全透明占位图）→ 画布中央显示警示文字
        self._blank_hint = False
        # M44.2c：缩放档位。"fit" = 画面比画布大时缩小到刚好放下（不会放大，放大会糊）；
        # "1" / "2" / "4" = 固定倍数（放大用最近邻，像素边缘清晰）
        self._zoom = "1"                   # 默认原大小（用户要求：画布初始 1×）；「适应」是可选档位
        # M44.2c：「焦点」= 画面里有内容的那块区域的中心（像素坐标，相对帧图左上角）。
        # 画面比舞台大（放大后，或画布对齐时的整张大画布）放不下时，以它为中心显示，
        # 不然角色偏离画布中心时，头/脚会跑到舞台外面，又没法拖动画面（见 _origin）
        self._focus: tuple[float, float] | None = None
        # M44.2c：用户拖动画面的偏移（相对「基准位置」）。切换缩放档位、双击都会清零
        self._pan: tuple[int, int] = (0, 0)
        self._pan_drag: tuple[QPointF, tuple[int, int]] | None = None   # 正在拖：(按下的位置, 按下时的偏移)
        self._cursor_kind = None                                        # 当前设置的光标种类（None = 默认）

        # 显向 overlay 状态
        self._overlay_enabled = False          # 「显向」toggle 控制；False 时鼠标事件完全透明
        self._overlay_dirs: set[str] = set()   # 当前 tpl.directions，只响应这些方向
        self._current_dir: str | None = None   # 当前选中的方向（overlay 高亮显示）
        self._hover_dir: str | None = None     # 鼠标 hover 所在方向槽位（None = 未 hover 到任何槽）
        self._drag_origin: QPointF | None = None
        self._drag_last_dir: str | None = None
        self.setMouseTracking(False)           # 由 _on_overlay_enabled_changed 按需开启

        # M50：舞台装饰（场景背景 + 四周遮罩 + 阵图），画在角色帧下面，纯预览。
        # 状态见 stage_decor.DEFAULT_STATE；pixmap 只在 token 变了才重新加载。
        self._stage: dict = dict(stage_decor.DEFAULT_STATE)
        self._scene_token: str = ""
        self._scene_pm: QPixmap | None = None
        self._array_token: str = ""
        self._array_pm: QPixmap | None = None

    # ---------------- 配置 API ----------------
    def set_checker(self, enabled: bool) -> None:
        self._checker = enabled
        self.update()

    def set_blank_hint(self, enabled: bool) -> None:
        """M36：空帧提示开关——序列全透明时画布中央显示「⚠ 空帧」。"""
        if self._blank_hint != enabled:
            self._blank_hint = enabled
            self.update()

    def set_dir_overlay_enabled(self, enabled: bool) -> None:
        """「显向」toggle：True 时鼠标 hover/拖拽可看到方向热区，False 时画布完全透明。"""
        self._overlay_enabled = enabled
        self.setMouseTracking(enabled)
        if not enabled:
            self._hover_dir = None
            self._drag_origin = None
            self._drag_last_dir = None
        self._update_cursor()
        self.update()

    def set_available_dirs(self, dirs: set[str]) -> None:
        """同步当前模板 directions：只响应这些方向的热区点击/拖拽。"""
        self._overlay_dirs = set(dirs)
        self.update()

    def set_current_dir(self, direction: str | None) -> None:
        """同步当前选中方向：overlay 中该方向以金色高亮。"""
        self._current_dir = direction
        self.update()

    def set_frame(self, pix: QPixmap | None) -> None:
        self._pixmap = pix
        self._update_cursor()
        self.update()

    # ---------------- M50：舞台装饰（场景背景 + 遮罩 + 阵图）----------------
    def set_stage_decor(self, state: dict) -> None:
        """M50：设置舞台装饰状态（键见 `stage_decor.DEFAULT_STATE`）。

        允许只传部分键（缺的用默认值补上）。
        背景/阵图的 pixmap 只在 token 变了才重新加载（12fps 重绘不重复读盘）；
        文件不存在 → 当作没图，不报错。
        """
        st = dict(stage_decor.DEFAULT_STATE)
        st.update(state or {})
        self._stage = st
        scene_tok = str(st.get("scene") or "")
        if scene_tok != self._scene_token:
            self._scene_token = scene_tok
            self._scene_pm = stage_decor.load_pixmap(scene_tok)
        array_tok = str(st.get("array") or "")
        if array_tok != self._array_token:
            self._array_token = array_tok
            self._array_pm = stage_decor.load_pixmap(array_tok)
        self.update()

    # ---------------- M44.2c：缩放 ----------------
    ZOOM_STEPS = ("fit", "1", "2", "4")      # Ctrl+滚轮按这个顺序切换

    def set_focus(self, focus: tuple[float, float] | None) -> None:
        """设置显示焦点（整条序列有内容区域的中心）；None = 没有，按画面中心显示。"""
        self._focus = focus
        self._update_cursor()
        self.update()

    # ---- 画面放在舞台哪里：「基准位置」+「用户拖动的偏移」----
    def _bases(self, w: int, h: int, s: float) -> tuple[int, int]:
        """基准位置：画面（缩放后 w×h）左上角在舞台里的位置，不含用户拖动。横、竖两个方向分别算：

        - 画面放得下（≤ 舞台）：居中。和以前完全一样，「画布对齐」想要的角色位置稳定也不变
        - 放不下：让焦点（内容中心）尽量落在舞台中央，同时画面边缘不离开舞台（不露出空白底）
        """
        def axis(view: int, size: int, focus: float | None) -> int:
            if size <= view or focus is None:
                return (view - size) // 2
            off = round(view / 2 - focus * s)
            return max(view - size, min(0, off))          # 夹在 [view - size, 0] 之间
        fx, fy = self._focus if self._focus is not None else (None, None)
        return axis(self.width(), w, fx), axis(self.height(), h, fy)

    def _limits(self, w: int, h: int, s: float) -> tuple[tuple[int, int], tuple[int, int]]:
        """用户最多能把画面往哪拖：((横向最小, 横向最大), (竖向最小, 竖向最大))。

        以基准位置为 0：往一边拖到画面边缘贴着舞台边缘为止（再拖会露出空白）。
        画面放得下的方向不能拖，范围是 (0, 0)。
        """
        bx, by = self._bases(w, h, s)
        lx = (self.width() - w - bx, -bx) if w > self.width() else (0, 0)
        ly = (self.height() - h - by, -by) if h > self.height() else (0, 0)
        return lx, ly

    def _origin(self, w: int, h: int, s: float) -> tuple[int, int]:
        """画面左上角最终画在舞台的什么位置 = 基准位置 + 用户拖动的偏移（偏移被夹在允许范围内）。"""
        bx, by = self._bases(w, h, s)
        lx, ly = self._limits(w, h, s)
        px = max(lx[0], min(lx[1], self._pan[0]))
        py = max(ly[0], min(ly[1], self._pan[1]))
        return bx + px, by + py

    # ---------------- M44.2c：拖动画面 ----------------
    def _shown_size(self) -> tuple[int, int, float] | None:
        """当前画面缩放后的尺寸（宽, 高, 倍数）；还没有画面返回 None。"""
        if self._pixmap is None:
            return None
        s = self._scale()
        return (max(1, round(self._pixmap.width() * s)),
                max(1, round(self._pixmap.height() * s)), s)

    def _can_pan(self) -> bool:
        """画面比舞台大（横向或竖向放不下）才有得拖。"""
        shown = self._shown_size()
        return shown is not None and (shown[0] > self.width() or shown[1] > self.height())

    def pan(self) -> tuple[int, int]:
        return self._pan

    def set_pan(self, px: int, py: int) -> None:
        """设置拖动偏移（自动夹在允许范围内）。(0, 0) = 回到基准位置。"""
        shown = self._shown_size()
        if shown is not None:
            w, h, s = shown
            lx, ly = self._limits(w, h, s)
            px = max(lx[0], min(lx[1], int(px)))
            py = max(ly[0], min(ly[1], int(py)))
        else:
            px, py = 0, 0
        if (px, py) != self._pan:
            self._pan = (px, py)
            self.update()

    def _update_cursor(self) -> None:
        """光标提示：能拖动时显示「手」（拖动中是「抓紧的手」）。

        「显向」开着时左键拖动是切方向，不是拖画面，所以不显示手。
        只在光标种类真的变了才去设置，避免播放时每一帧都重设光标。
        """
        if self._pan_drag is not None:
            kind = Qt.ClosedHandCursor
        elif self._can_pan() and not self._overlay_enabled:
            kind = Qt.OpenHandCursor
        else:
            kind = None
        if kind != self._cursor_kind:
            self._cursor_kind = kind
            if kind is None:
                self.unsetCursor()
            else:
                self.setCursor(kind)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_cursor()              # 舞台大小变了，「画面比舞台大」的判断可能变了

    def zoom(self) -> str:
        return self._zoom

    def set_zoom(self, zoom: str) -> None:
        """设置缩放档位（"fit" / "1" / "2" / "4"）；不认识的值忽略。"""
        if zoom in self.ZOOM_STEPS and zoom != self._zoom:
            self._zoom = zoom
            self._pan = (0, 0)             # 换了倍数，原来的偏移没有意义了：回到基准位置
            self._update_cursor()
            self.update()

    def _step_zoom(self, direction: int) -> None:
        """往大（+1）/ 往小（-1）切一档，已到头不动；发 zoom_changed 通知界面同步按钮。"""
        i = self.ZOOM_STEPS.index(self._zoom) + (1 if direction > 0 else -1)
        i = max(0, min(len(self.ZOOM_STEPS) - 1, i))
        if self.ZOOM_STEPS[i] != self._zoom:
            self.set_zoom(self.ZOOM_STEPS[i])
            self.zoom_changed.emit(self._zoom)

    def _scale(self) -> float:
        """当前帧该按多少倍画出来。"""
        if self._zoom != "fit":
            return float(self._zoom)
        pix = self._pixmap
        if pix is None or pix.width() <= 0 or pix.height() <= 0:
            return 1.0
        # 适应：只缩小不放大。留 8px 边距，免得角色贴着画布边；最小缩到 5%，防止窗口被拖得很小时缩没了
        avail_w, avail_h = self.width() - 16, self.height() - 16
        if avail_w <= 0 or avail_h <= 0:
            return 1.0                                      # 还没排版好：先按原大小
        return max(0.05, min(1.0, avail_w / pix.width(), avail_h / pix.height()))

    def wheelEvent(self, event) -> None:
        """Ctrl + 滚轮：切换缩放档位（适应 → 1× → 2× → 4×）。不按 Ctrl 的滚轮不处理。"""
        if event.modifiers() & Qt.ControlModifier and event.angleDelta().y() != 0:
            self._step_zoom(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)

    # ---------------- 内部：角度 ↔ 方向 ----------------
    @staticmethod
    def _angle_to_dir(angle_deg: float) -> str:
        """把 atan2(dy, dx) 角度（0=右、90=下、180=左、270=上）映射到 8 方向。"""
        idx = int(((angle_deg + 22.5) % 360) / 45) % 8
        return ANGLE_TO_DIR[idx]

    def _slot_dir_at(self, pos: QPointF) -> str | None:
        """鼠标位置 → 3x3 网格槽位对应的方向；中心槽返回 None。"""
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return None
        col = int(pos.x() / w * 3)
        row = int(pos.y() / h * 3)
        if row == 1 and col == 1:
            return None
        for d, (r, c) in OVERLAY_SLOTS:
            if (r, c) == (row, col):
                return d
        return None

    def _slot_rect(self, direction: str) -> QRectF | None:
        """方向 → 3x3 网格中该槽位的 QRectF。"""
        for d, (r, c) in OVERLAY_SLOTS:
            if d == direction:
                w, h = self.width(), self.height()
                return QRectF(w / 3 * c, h / 3 * r, w / 3, h / 3)
        return None

    # ---------------- 事件 ----------------
    def enterEvent(self, event) -> None:
        if self._overlay_enabled:
            self.setMouseTracking(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_dir = None
        self._drag_origin = None
        self._drag_last_dir = None
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        # M44.2c：拖动画面。「显向」关着：左键拖；任何时候：中键拖
        # （「显向」开着时左键拖动是切方向，不能抢）。画面放得下时没得拖，直接放行
        if ((event.button() == Qt.MiddleButton
             or (event.button() == Qt.LeftButton and not self._overlay_enabled))
                and self._can_pan()):
            self._pan_drag = (event.position(), self._pan)
            self._update_cursor()
            event.accept()
            return
        if self._overlay_enabled and event.button() == Qt.LeftButton:
            pos = event.position()
            self._drag_origin = pos
            # 拖拽起始角度
            center = QPointF(self.width() / 2, self.height() / 2)
            dx = pos.x() - center.x()
            dy = pos.y() - center.y()
            if dx * dx + dy * dy > 1e-6:
                angle = math.degrees(math.atan2(dy, dx))
                self._drag_last_dir = self._angle_to_dir(angle)
            else:
                self._drag_last_dir = None
            self.update()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._pan_drag is not None:
            # 拖动中：鼠标往哪动，画面就跟着往哪动（set_pan 会自动夹住，不会拖出空白）
            start_pos, start_pan = self._pan_drag
            pos = event.position()
            self.set_pan(start_pan[0] + round(pos.x() - start_pos.x()),
                         start_pan[1] + round(pos.y() - start_pos.y()))
            event.accept()
            return
        if not self._overlay_enabled:
            super().mouseMoveEvent(event)
            return
        pos = event.position()
        if self._drag_origin is not None:
            # 拖拽模式：以画布中心为原点算角度
            center = QPointF(self.width() / 2, self.height() / 2)
            dx = pos.x() - center.x()
            dy = pos.y() - center.y()
            # 拖拽距离足够才响应（防抖）
            if dx * dx + dy * dy > 36:  # >6px
                angle = math.degrees(math.atan2(dy, dx))
                new_dir = self._angle_to_dir(angle)
                if new_dir != self._drag_last_dir and new_dir in self._overlay_dirs:
                    self.direction_overlay_clicked.emit(new_dir)
                    self._drag_last_dir = new_dir
                self._hover_dir = self._drag_last_dir
                self.update()
        else:
            # hover 模式
            new_hover = self._slot_dir_at(pos)
            if new_hover != self._hover_dir:
                self._hover_dir = new_hover
                self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._pan_drag is not None and event.button() in (Qt.LeftButton, Qt.MiddleButton):
            self._pan_drag = None
            self._update_cursor()
            event.accept()
            return
        if self._overlay_enabled and event.button() == Qt.LeftButton:
            pos = event.position()
            if self._drag_origin is not None:
                # 区分「点击」与「拖拽」：位移 < 8px 视为点击
                dx = pos.x() - self._drag_origin.x()
                dy = pos.y() - self._drag_origin.y()
                if dx * dx + dy * dy < 64:
                    slot = self._slot_dir_at(pos)
                    if slot and slot in self._overlay_dirs:
                        self.direction_overlay_clicked.emit(slot)
            self._drag_origin = None
            self._drag_last_dir = None
            self.update()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        """双击：把拖动过的画面放回原位（回到以内容中心为准的基准位置）。"""
        if self._pan != (0, 0):
            self.set_pan(0, 0)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    # ---------------- M50：舞台装饰绘制 ----------------
    def _paint_stage_decor(self, painter: QPainter) -> None:
        """M50：场景背景 → 四周变暗遮罩 → 阵图（都在角色帧下面；角色保持清晰）。"""
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        st = self._stage
        if st.get("scene_on") and self._scene_pm is not None and not self._scene_pm.isNull():
            self._draw_cover(painter, self._scene_pm, w, h)
            self._draw_vignette(painter, w, h, st.get("vignette", 0))
        if st.get("array_on") and self._array_pm is not None and not self._array_pm.isNull():
            self._draw_array(painter, self._array_pm, w, h, st)

    @staticmethod
    def _draw_cover(painter: QPainter, pm: QPixmap, w: int, h: int) -> None:
        """场景图等比放大铺满整块画布（cover），居中裁掉多余部分（不拉伸变形）。"""
        iw, ih = pm.width(), pm.height()
        if iw <= 0 or ih <= 0:
            return
        scale = max(w / iw, h / ih)
        sw, sh = w / scale, h / scale
        sx, sy = (iw - sw) / 2.0, (ih - sh) / 2.0
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.drawPixmap(QRectF(0, 0, w, h), pm, QRectF(sx, sy, sw, sh))
        painter.setRenderHint(QPainter.SmoothPixmapTransform, False)

    @staticmethod
    def _draw_vignette(painter: QPainter, w: int, h: int, strength) -> None:
        """四周变暗遮罩：椭圆径向渐变，中心透明、边缘变黑；strength 0–100 调最深处 alpha。"""
        try:
            s = max(0, min(100, int(strength)))
        except (TypeError, ValueError):
            s = 0
        if s <= 0:
            return
        g = QRadialGradient(QPointF(0.5, 0.5), 0.75)
        g.setCoordinateMode(QRadialGradient.ObjectBoundingMode)
        g.setColorAt(0.0, QColor(0, 0, 0, 0))
        g.setColorAt(0.45, QColor(0, 0, 0, 0))
        g.setColorAt(1.0, QColor(0, 0, 0, round(255 * s / 100)))
        painter.fillRect(QRectF(0, 0, w, h), QBrush(g))

    @staticmethod
    def _draw_array(painter: QPainter, pm: QPixmap, w: int, h: int, st: dict) -> None:
        """阵图：居中，按原像素 × 缩放%，可调透明度与混合模式（M50）。"""
        try:
            sc = max(0.01, int(st.get("array_scale", 100)) / 100.0)
            op = max(0, min(100, int(st.get("array_opacity", 100)))) / 100.0
        except (TypeError, ValueError):
            sc, op = 1.0, 1.0
        if op <= 0:
            return
        aw, ah = pm.width() * sc, pm.height() * sc
        x, y = (w - aw) / 2.0, (h - ah) / 2.0
        mode = stage_decor.BLEND_MODE_BY_KEY.get(
            str(st.get("array_blend") or "normal"), QPainter.CompositionMode_SourceOver)
        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.setOpacity(op)
        if mode != QPainter.CompositionMode_SourceOver:
            painter.setCompositionMode(mode)
        painter.drawPixmap(QRectF(x, y, aw, ah), pm, QRectF(pm.rect()))
        painter.restore()

    # ---------------- 绘制 ----------------
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, False)
        painter.setRenderHint(QPainter.Antialiasing, True)

        if self._checker:
            w, h = self.width(), self.height()
            c1, c2 = QColor(40, 40, 40), QColor(60, 60, 60)
            for y in range(0, h, self._cell):
                for x in range(0, w, self._cell):
                    brush = QBrush(c1 if ((x // self._cell) + (y // self._cell)) % 2 == 0 else c2)
                    painter.fillRect(x, y, self._cell, self._cell, brush)

        # M50：场景背景 → 四周遮罩 → 阵图，画在角色帧下面（纯预览，不影响导出）
        self._paint_stage_decor(painter)

        if self._pixmap is not None:
            s = self._scale()
            pw, ph = self._pixmap.width(), self._pixmap.height()
            w, h = max(1, round(pw * s)), max(1, round(ph * s))
            x, y = self._origin(w, h, s)
            if (w, h) == (pw, ph):
                painter.drawPixmap(x, y, self._pixmap)          # 原大小：和以前完全一样
            else:
                # 缩小用平滑插值（不然斜边全是锯齿）；放大用最近邻（上面默认关掉了平滑），像素边缘清晰
                painter.setRenderHint(QPainter.SmoothPixmapTransform, s < 1.0)
                painter.drawPixmap(QRectF(x, y, w, h), self._pixmap, QRectF(self._pixmap.rect()))
                painter.setRenderHint(QPainter.SmoothPixmapTransform, False)

        # M36：空帧提示——全透明占位图序列，画布中央给出明确警示
        if self._blank_hint and self._pixmap is not None:
            text = "⚠ 空帧 · 图片全透明（占位图）"
            font = painter.font()
            font.setPixelSize(15)
            painter.setFont(font)
            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(text) + 24
            th = fm.height() + 12
            rect = QRectF((self.width() - tw) / 2, (self.height() - th) / 2, tw, th)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(30, 32, 35, 225))
            painter.drawRoundedRect(rect, 6, 6)
            painter.setPen(QColor("#E79A9A"))
            painter.drawText(rect, Qt.AlignCenter, text)

        # 显向 overlay：仅在「显向」开启 且 (hover 或 拖拽) 时绘制
        if self._overlay_enabled and (self._hover_dir or self._drag_origin is not None):
            painter.setRenderHint(QPainter.Antialiasing, True)
            self._paint_dir_overlay(painter)

        painter.end()

    def _paint_dir_overlay(self, painter: QPainter) -> None:
        """绘制 3x3 方向热区（M35 弱化版：淡到「能区分、知道可点」即可）。

        双色语义：金色 = 当前方向（与按钮矩阵选中态同色系）；
        米白 = 鼠标悬浮/拖拽指向（瞬时反馈）。两者不再同色。
        """
        w, h = self.width(), self.height()
        font = painter.font()
        font.setPointSize(13)
        font.setBold(True)
        painter.setFont(font)

        active_dir = self._drag_last_dir or self._hover_dir

        for d, (r, c) in OVERLAY_SLOTS:
            rect = self._slot_rect(d)
            if rect is None:
                continue
            is_active = (d == active_dir)
            is_avail = d in self._overlay_dirs
            is_current = (d == self._current_dir) and not is_active

            # 背景填充：整体极淡，仅提示可点击
            if is_active:
                bg = QColor(232, 228, 217, 38)         # 悬浮：米白高亮
            elif is_current:
                bg = QColor(212, 175, 55, 30)          # 当前方向：金色弱底
            else:
                bg = QColor(150, 161, 173, 10)         # 其他：极弱灰
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(bg))
            painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 6, 6)

            # 边框：M35.1 高亮格（当前/悬浮）不画边框线——格子边界靠 3x3 等分
            # 与底色已可辨，实线（金/白）反而抢眼（用户反馈去掉）；其余格淡虚线
            if not (is_active or is_current):
                pen = QPen(QColor(150, 161, 173, 40 if is_avail else 22))
                pen.setStyle(Qt.DashLine)
                pen.setWidth(1)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 6, 6)

            # 文字：当前方向用金色，悬浮用全亮米白，其余淡灰
            if is_active:
                text_color = QColor(232, 228, 217, 240)
            elif is_current:
                text_color = QColor(212, 175, 55, 220)
            elif is_avail:
                text_color = QColor(232, 228, 217, 120)
            else:
                text_color = QColor(90, 99, 110, 90)
            painter.setPen(QPen(text_color))
            painter.drawText(rect, Qt.AlignCenter, d)


class _NoWheelCombo(QComboBox):
    """M54b：屏蔽鼠标滚轮切换选项的 QComboBox（穿戴下拉框用）。

    右栏「显示层 / 穿戴」是可滚动的长面板：滚轮经过下拉框时，QComboBox 默认
    会直接改选项，导致滚动面板时误穿/误关特效、翅膀、坐骑等资源（实测反馈）。
    这里让滚轮事件不被接受（ignore），Qt 会把它冒泡给父级滚动区正常滚动面板；
    要改选项请点击展开下拉选择（键盘上下键仍可用）。
    """

    def wheelEvent(self, event) -> None:
        event.ignore()


class PartToggles(QFrame):
    """B 区右侧悬浮的逐部件显隐 toggle 列表（组视图）。

    每部件一行（部件名 + 勾选态），点击某行切换该层显隐；按 layer_order
    从底到顶排列。默认全部可见，发出的 toggled(part, visible) 由上层负责过滤。

    按钮列表放在滚动区内：部件多 / B 区较矮时滚动而非裁剪或挤压；
    高度上限由 AnimView._reposition_toggles 按宿主可用高度动态设置。
    """

    toggled = Signal(str, bool)   # (part 名, 是否可见)
    fx_dressed = Signal(str)      # M26：穿戴特效 key（"" = 不穿戴）
    wing_dressed = Signal(str)    # M28：穿戴翅膀 key（"" = 不穿戴）
    look_dressed = Signal(str, str)  # M38：(部位槽位 body/hair/weapon, 形象组 key；"" = 脱下)
    mount_dressed = Signal(str)    # M54：穿戴坐骑组 key（"" = 不穿/关闭）
    scale_changed = Signal(str, float)  # M48：(部件 key, 缩放系数) 右键菜单改了层缩放

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(
            "PartToggles, PartToggles QFrame, PartToggles QWidget { background: rgba(30,32,35,210); border: none; }"
        )
        self.setAutoFillBackground(False)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 6, 8, 6)
        outer.setSpacing(4)
        self._outer = outer           # M44.1b：content_height() 按它的边距/间距实测面板高度

        title = QLabel("显示层")
        # M44.1：字号 11 → 13（可读性规范：不再出现 11px）
        title.setStyleSheet("color: #96A1AD; font-size: 13px; letter-spacing: 1px;")
        outer.addWidget(title)
        self._title_lbl = title       # M44.2a：停靠到右栏时隐藏（右栏区块标题已写「显示层 / 穿戴」）

        # M26/M28：穿戴行——全局可穿戴资源库（特效 / 翅膀），任意套装可挑一个穿上。
        # 选完特效可直接 Ctrl+方向键微调偏移，与显示层操作集中在一处。
        def add_wear_row(caption: str, handler) -> tuple[QLabel, QComboBox]:
            label = QLabel(caption)
            label.setStyleSheet("color: #96A1AD; font-size: 13px; letter-spacing: 1px;")
            outer.addWidget(label)
            combo = _NoWheelCombo()
            combo.setFixedHeight(24)
            combo.setStyleSheet(
                "QComboBox { background: #2A2E33; border: 1px solid #3A3F46; border-radius: 4px;"
                " color: #E8E4D9; padding: 2px 6px; font-size: 13px; }"
                "QComboBox:hover { border-color: #D4AF37; }"
                "QComboBox QAbstractItemView { background: #2A2E33; color: #E8E4D9;"
                " selection-background-color: #D4AF37; selection-color: #1E2023; }"
            )
            combo.currentIndexChanged.connect(handler)
            outer.addWidget(combo)
            label.hide()      # 无对应资源库 / 单部件视图时隐藏
            combo.hide()
            return label, combo

        self._fx_label, self._fx_combo = add_wear_row("穿戴特效", self._on_fx_changed)
        self._wing_label, self._wing_combo = add_wear_row("穿戴翅膀", self._on_wing_changed)
        # M38：跨 ID 穿戴——时装/头发/武器（当前形象缺哪类才显示哪类的下拉）
        self._body_label, self._body_combo = add_wear_row(
            "穿戴时装", lambda i: self.look_dressed.emit("body", self._body_combo.itemData(i) or ""))
        self._hair_label, self._hair_combo = add_wear_row(
            "穿戴头发", lambda i: self.look_dressed.emit("hair", self._hair_combo.itemData(i) or ""))
        self._weapon_label, self._weapon_combo = add_wear_row(
            "穿戴武器", lambda i: self.look_dressed.emit("weapon", self._weapon_combo.itemData(i) or ""))
        # M54：穿戴坐骑——骑乘动作（ride_idle / ride_run）时叠所选坐骑，选「无」= 关闭
        self._mount_label, self._mount_combo = add_wear_row(
            "穿戴坐骑", lambda i: self.mount_dressed.emit(self._mount_combo.itemData(i) or ""))

        # 按钮列表滚动区：高度受限时出现滚动条，按钮不再溢出裁剪
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setSizeAdjustPolicy(QAbstractScrollArea.AdjustToContents)
        self._scroll.setStyleSheet(
            "QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }"
        )
        enable_hover_scroll(self._scroll)
        list_host = QWidget()
        list_host.setStyleSheet("background: transparent;")
        self._list = QVBoxLayout(list_host)
        self._list.setContentsMargins(0, 0, 0, 0)
        self._list.setSpacing(4)
        self._list.addStretch(1)          # 按钮顶部对齐，余量留白
        self._scroll.setWidget(list_host)
        outer.addWidget(self._scroll, 1)

        self._items: list[tuple[str, QPushButton]] = []
        self._visible: dict[str, bool] = {}
        self._labels: dict[str, str] = {}          # M48：{行 key: 中文名}，改文字时用
        self._scale_info: dict[str, tuple[str, float]] = {}   # M48：{行 key: (缩放 key, 比例)}

    # ---------------- M26/M28：穿戴行（特效 / 翅膀）----------------
    @staticmethod
    def _fill_wear_combo(combo: QComboBox, items: list[tuple[str, str]], current: str) -> None:
        """填充穿戴下拉框（无 + 选项列表）；重建期间 blockSignals 防误发射。"""
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("无", "")
        for key, name in items:
            combo.addItem(name, key)
        idx = combo.findData(current)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.blockSignals(False)

    def _set_wear_library(self, label: QLabel, combo: QComboBox,
                          items: list[tuple[str, str]], current: str) -> None:
        """设置某个穿戴下拉框：空列表则隐藏（无资源库 / 单部件视图）。"""
        if not items:
            label.hide()
            combo.hide()
            return
        self._fill_wear_combo(combo, items, current)
        label.show()
        combo.show()

    def set_fx_library(self, items: list[tuple[str, str]], current: str = "") -> None:
        """M26：设置「穿戴特效」下拉框。items = [(特效 key, 显示名), ...]。"""
        self._set_wear_library(self._fx_label, self._fx_combo, items, current)

    def set_wing_library(self, items: list[tuple[str, str]], current: str = "") -> None:
        """M28：设置「穿戴翅膀」下拉框。items = [(翅膀 key, 显示名), ...]。"""
        self._set_wear_library(self._wing_label, self._wing_combo, items, current)

    def set_body_library(self, items: list[tuple[str, str]], current: str = "") -> None:
        """M38：设置「穿戴时装」下拉框。items = [(形象组 key, 显示名), ...]。"""
        self._set_wear_library(self._body_label, self._body_combo, items, current)

    def set_hair_library(self, items: list[tuple[str, str]], current: str = "") -> None:
        """M38：设置「穿戴头发」下拉框。"""
        self._set_wear_library(self._hair_label, self._hair_combo, items, current)

    def set_weapon_library(self, items: list[tuple[str, str]], current: str = "") -> None:
        """M38：设置「穿戴武器」下拉框。"""
        self._set_wear_library(self._weapon_label, self._weapon_combo, items, current)

    def set_mount_library(self, items: list[tuple[str, str]], current: str = "") -> None:
        """M54：设置「穿戴坐骑」下拉框。items = [(坐骑组 key, 显示名), ...]。"""
        self._set_wear_library(self._mount_label, self._mount_combo, items, current)

    def _on_fx_changed(self, index: int) -> None:
        """特效下拉框切换 → 发出穿戴信号（重建期间被 blockSignals 屏蔽）。"""
        if index < 0:
            return
        key = self._fx_combo.itemData(index)
        self.fx_dressed.emit(key if key else "")

    def _on_wing_changed(self, index: int) -> None:
        """翅膀下拉框切换 → 发出穿戴信号（重建期间被 blockSignals 屏蔽）。"""
        if index < 0:
            return
        key = self._wing_combo.itemData(index)
        self.wing_dressed.emit(key if key else "")

    def content_height(self) -> int:
        """M44.1b：面板完整显示所需的高度（像素），按实际控件逐项累加。

        为什么不再手写公式：旧公式把每个文字行写死成 18px，并且每个穿戴项
        只算了一个 4px 间距——实际上「标签」和「下拉框」是两行，各自和下一行之间
        都有间距。字号调大后误差累积（5 个穿戴项少算 20px），最后一个部件按钮
        被截掉一半（实测截图）。现在直接读控件的建议高度 + 布局的真实间距，
        以后改字号、加穿戴项都不用再改这里。
        """
        lay = self._outer
        m = lay.contentsMargins()
        h = m.top() + m.bottom()
        rows = 0                                    # 参与排列的可见行数（用于算间距个数）
        for i in range(lay.count()):
            w = lay.itemAt(i).widget()
            if w is None or w is self._scroll or not w.isVisibleTo(self):
                continue                            # 隐藏的穿戴行不占位置
            # 建议高度要夹在控件自己的最小/最大高度之间（下拉框 setFixedHeight(24)）
            hint = w.sizeHint().height()
            h += max(w.minimumHeight(), min(hint, w.maximumHeight()))
            rows += 1
        # 部件按钮列表（在滚动区里）：每个按钮固定 24px，按钮之间间距同 self._list
        n = len(self._items)
        if n:
            h += n * 24 + (n - 1) * self._list.spacing()
            rows += 1                               # 滚动区本身也是一行
        if rows > 1:
            h += (rows - 1) * lay.spacing()         # 行与行之间的间距
        return h + 2                                # 留 2px 余量，避免边框贴边被裁

    @property
    def wear_selector_count(self) -> int:
        """M28：可见的穿戴下拉框数量（供 _reposition_toggles 计算面板高度）。"""
        return sum(1 for c in (self._fx_combo, self._wing_combo, self._body_combo,
                               self._hair_combo, self._weapon_combo,
                               self._mount_combo) if c.isVisible())

    def wear_selector_hint_width(self) -> int:
        """M28：可见穿戴下拉框的最大建议宽度（供 _reposition_toggles 算面板宽度）。"""
        ws = [c.sizeHint().width() for c in (self._fx_combo, self._wing_combo,
                                             self._body_combo, self._hair_combo,
                                             self._weapon_combo,
                                             self._mount_combo) if c.isVisible()]
        return max(ws) if ws else 0

    def set_parts(self, parts: dict[str, str], hidden: set[str],
                  scale_info: dict[str, tuple[str, float]] | None = None) -> None:
        """parts = {part 名: 中文名}；hidden = 当前应隐藏的 part 集合。

        scale_info（M48）= {行 key: (缩放 key, 当前比例)}，只有列在里面的行能缩放。
        缩放 key 是**资源名**（如 50302401_shadow），和行 key（toggle_key，如 shadow）
        不一定相同——同一个资源在组视图和单部件视图里要用同一份缩放记忆。

        可缩放的行挂右键菜单，不动布局——content_height() 把每行硬编码成 24px，
        加控件会撑高行导致面板裁切。

        清旧按钮时先 hide 再延迟销毁：removeWidget 只解除布局管理，控件
        仍原地绘制（deleteLater 要等事件循环），快速切换组时新旧按钮会层叠。
        """
        for _, btn in self._items:
            self._list.removeWidget(btn)
            btn.hide()
            btn.deleteLater()
        self._items.clear()
        self._visible.clear()

        scale_info = scale_info or {}
        for part, cn in parts.items():
            is_hidden = part in hidden
            info = scale_info.get(part)
            scale_key, scale = info if info else ("", 1.0)
            btn = QPushButton(self._row_text(part, cn, not is_hidden, scale))
            btn.setCheckable(True)
            btn.setChecked(not is_hidden)
            btn.setFixedHeight(24)
            btn.setStyleSheet(
                "QPushButton { background: #2A2E33; border: 1px solid #3A3F46; border-radius: 4px;"
                " color: #96A1AD; padding: 2px 8px; font-size: 13px; text-align: left; }"
                "QPushButton:checked { color: #D4AF37; border-color: #D4AF37; }"
                "QPushButton:hover { border-color: #D4AF37; }"
            )
            btn.clicked.connect(lambda _, p=part, b=btn: self._on_clicked(p, b))
            if info:
                btn.setContextMenuPolicy(Qt.CustomContextMenu)
                btn.customContextMenuRequested.connect(
                    lambda pos, p=part, c=cn, b=btn, k=scale_key:
                    self._show_scale_menu(p, c, b, pos, k))
                btn.setToolTip("右键：缩放这一层（轴心 = 画布中心）")
            self._list.addWidget(btn)
            self._items.append((part, btn))
            self._visible[part] = not is_hidden
        self._labels = dict(parts)
        self._scale_info = dict(scale_info)

    @staticmethod
    def _row_text(part: str, cn: str, visible: bool, scale: float) -> str:
        """一行的文字：勾选框 + 名称 + 缩放不为 100% 时的比例后缀。"""
        text = f"{'☑' if visible else '☐'} {cn or part}"
        if scale != 1.0:
            text += f" · {scale:.0%}"
        return text

    def _show_scale_menu(self, part: str, cn: str, btn: QPushButton, pos,
                         scale_key: str) -> None:
        """M48：右键菜单选这一层的缩放比例（轴心 = 该层原始画布中心，只缩小不放大）。"""
        from PySide6.QtWidgets import QMenu

        current = (self._scale_info.get(part) or ("", 1.0))[1]
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #2A2E33; color: #E8E4D9; border: 1px solid #3A3F46; padding: 4px; border-radius: 4px; }"
            "QMenu::item { padding: 6px 18px; font-size: 14px; border-radius: 2px; }"
            "QMenu::item:selected { background: #D4AF37; color: #1E2023; font-weight: bold; }"
            "QMenu::item:disabled { color: #96A1AD; }"
            "QMenu::separator { height: 1px; background: #3A3F46; margin: 4px 6px; }"
        )
        head = menu.addAction(f"缩放 · {cn or part} · 当前 {current:.0%}")
        head.setEnabled(False)
        menu.addSeparator()
        chosen: dict[str, float] = {}
        for pct in (100, 90, 80, 70, 60, 50, 40, 30, 20):
            act = menu.addAction(f"{pct}%" + ("   ✓" if abs(current - pct / 100) < 1e-6 else ""))
            chosen[act] = pct / 100
        menu.addSeparator()
        reset = menu.addAction("↺ 重置为 100%")
        act = menu.exec(btn.mapToGlobal(pos))
        if act is None:
            return
        s = 1.0 if act is reset else chosen.get(act, 1.0)
        self._scale_info[part] = (scale_key, s)
        btn.setText(self._row_text(part, self._labels.get(part, ""),
                                   self._visible.get(part, True), s))
        self.scale_changed.emit(scale_key, s)

    def _on_clicked(self, part: str, btn: QPushButton) -> None:
        visible = btn.isChecked()
        self._visible[part] = visible
        scale = (self._scale_info.get(part) or ("", 1.0))[1]
        btn.setText(self._row_text(part, self._labels.get(part, ""), visible, scale))
        self.toggled.emit(part, visible)


class AnimView(QFrame):
    frame_clicked = Signal(int)  # B 区点击当前帧时发出（与 A 区保持一致）
    direction_overlay_clicked = Signal(str)  # 画布内点击/拖拽某方向热区时发出（等同按钮矩阵的方向点击）
    fx_offset_changed = Signal(str, int, int)  # (part_key, dx, dy) 特效偏移微调
    mount_offset_changed = Signal(str, int, int)  # M54b：(记忆token, dx, dy) 坐骑整组偏移微调
    layer_panel_toggled = Signal(bool)  # M36.2：显示层面板开关变化（上层持久化用）
    export_requested = Signal()  # M45：点了「⤓ 导出」按钮（具体导出由主窗口负责）
    frame_changed = Signal(int)  # M44.2b：画布换到了第几帧（胶片条据此画金色框）
    zoom_changed = Signal(str)   # M44.2c：缩放档位变了（"fit"/"1"/"2"/"4"），主窗口据此记忆

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        # ---- 上半：标题行 + 叠加层（canvas 铺底，按钮矩阵浮于其上）----
        self._title = QLabel("B · GIF 动画预览（并集 bbox · 防抖动）")
        # M44.1：区标题字号 12 → 14（正文 ≥14px 规范）
        self._title.setStyleSheet("color: #96A1AD; font-size: 14px; letter-spacing: 1px;")
        # M45：标题行右侧放「⤓ 导出」按钮。底栏已经放满了，标题行右边是空的
        #（M44 新布局里导出入口也在舞台标题行）。标题放不下时自己被截短，不挤按钮。
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self._title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._title.setMinimumWidth(0)
        header.addWidget(self._title, 1)
        # M44.2c：舞台缩放 [适应 | 1× | 2× | 4×]（Ctrl+滚轮也能切）。
        # 小怪（几十像素）放大 2×/4× 看细节；大图（整张渲染画布）「适应」自动缩小到放得下。
        zoom_box = QWidget()
        zoom_lay = QHBoxLayout(zoom_box)
        zoom_lay.setContentsMargins(0, 0, 0, 0)
        zoom_lay.setSpacing(0)
        zoom_style = (
            "QPushButton { color: #96A1AD; background: #2A2E33; border: 1px solid #3A3F46;"
            " padding: 0 8px; font-size: 13px; %s }"
            "QPushButton:hover { color: #E8E4D9; }"
            "QPushButton:checked { color: #1E2023; background: #D4AF37; border-color: #D4AF37;"
            " font-weight: 600; }"
        )
        self._zoom_group = QButtonGroup(self)               # 互斥：同时只有一档高亮
        self._zoom_group.setExclusive(True)
        self._zoom_btns: dict[str, QPushButton] = {}
        round_l = "border-top-left-radius: 4px; border-bottom-left-radius: 4px;"
        round_r = "border-top-right-radius: 4px; border-bottom-right-radius: 4px;"
        for key, text, corner in (("fit", "适应", round_l), ("1", "1×", ""), ("2", "2×", ""),
                                  ("4", "4×", round_r)):
            btn = QPushButton(text)
            btn.setCheckable(True)
            btn.setFixedHeight(24)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(zoom_style % corner)
            self._zoom_group.addButton(btn)
            zoom_lay.addWidget(btn)
            self._zoom_btns[key] = btn
        self._zoom_btns["1"].setChecked(True)       # 默认 1×，和画布 _zoom 的初始值一致
        self._zoom_btns["fit"].setToolTip("适应：画面比舞台大时缩小到刚好放下（小图不放大）")
        self._zoom_btns["1"].setToolTip("原大小")
        self._zoom_btns["2"].setToolTip("放大 2 倍（最近邻，像素边缘清晰）")
        self._zoom_btns["4"].setToolTip("放大 4 倍（最近邻，像素边缘清晰）")
        zoom_box.setToolTip("缩放（也可以按住 Ctrl 滚动鼠标滚轮）\n"
                            "放大后画面比舞台大：按住鼠标左键拖动画面（「显向」开着时改用鼠标中键拖），双击恢复")
        header.addWidget(zoom_box)
        self._zoom_group.buttonToggled.connect(self._on_zoom_button_toggled)

        self._export_btn = QPushButton("⤓ 导出")
        self._export_btn.setToolTip("把当前动画导出成 GIF / APNG（快捷键：Ctrl+E）\n"
                                    "叠层、穿戴和预览完全一样")
        self._export_btn.setFixedHeight(24)
        self._export_btn.setStyleSheet(
            "QPushButton { background: #2A2E33; border: 1px solid #3A3F46; border-radius: 4px;"
            " color: #E8E4D9; padding: 0 12px; font-size: 13px; }"
            "QPushButton:hover { border-color: #D4AF37; color: #D4AF37; }"
        )
        self._export_btn.clicked.connect(self.export_requested)
        header.addWidget(self._export_btn)
        outer.addLayout(header)
        self._header = header         # M44.2a：底栏放不下的「棋盘格」稍后插到这一行（见下方）

        # M35：按钮矩阵独立列（不再悬浮遮挡画布）——左 = 矩阵列 | 右 = 画布区
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(4)

        # 左：方向/动作按钮矩阵容器（透明底，固定宽）。
        # M35.1：不能加 Qt.AlignTop——对齐会退化为按 sizeHint 计算容器高度，
        # 而 QScrollArea 的 sizeHint 在主窗口环境下会塌缩（实测 52px），
        # 导致按钮列只剩标题+第一个按钮；由布局直接拉伸占满整列高度。
        self._matrix_container = QFrame()
        self._matrix_container.setAutoFillBackground(False)
        self._matrix_container.setStyleSheet(
            "QFrame, QWidget { background: transparent; border: none; }"
        )
        ml = QVBoxLayout(self._matrix_container)
        ml.setContentsMargins(0, 0, 2, 0)
        ml.setSpacing(0)
        self._matrix_container.setFixedWidth(LEFT_PANEL_WIDTH)

        self._matrix_scroll = _MatrixScrollArea()
        self._matrix_scroll.setWidgetResizable(True)
        self._matrix_scroll.setFrameShape(QFrame.NoFrame)
        self._matrix_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._matrix_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        enable_hover_scroll(self._matrix_scroll)
        self._matrix_scroll.setStyleSheet(
            "QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }"
        )
        self._matrix_scroll.viewport().setAutoFillBackground(False)
        ml.addWidget(self._matrix_scroll, 1)
        body.addWidget(self._matrix_container)

        # 右：canvas host——canvas 铺满；toggles / HUD 为手动定位悬浮子控件，
        # 不进布局只占自身尺寸，其余区域点击不受影响。
        canvas_host = QWidget()
        self._stack_host = canvas_host
        canvas_host.setStyleSheet("background: transparent;")
        host_lay = QVBoxLayout(canvas_host)
        host_lay.setContentsMargins(0, 0, 0, 0)
        self._canvas = _AnimCanvas()
        self._canvas.direction_overlay_clicked.connect(self.direction_overlay_clicked)
        self._canvas.zoom_changed.connect(self._on_canvas_zoom_changed)   # Ctrl+滚轮 → 同步按钮
        host_lay.addWidget(self._canvas)
        canvas_host.installEventFilter(self)

        # 右侧逐部件显隐 toggle（组视图用）
        self._toggles = PartToggles(canvas_host)
        self._toggles.hide()
        self._toggles_active = False   # M36.2：是否处于组视图（面板数据已就绪）
        # M44.2a：按钮矩阵和显示层是否已移到右栏检查器（见 dock_side_panels）
        self._docked = False
        self._dock_placeholder: QLabel | None = None

        # M44.3：悬浮 HUD 已下线——帧数账目改放右栏「帧数账目」区块（见 ui/ad_matrix.py），不再遮挡画布
        body.addWidget(canvas_host, 1)
        outer.addLayout(body, 1)

        # ---- 底部整行：控制条 ----
        bar = QHBoxLayout()
        bar.setSpacing(8)

        # M44.2a：只留图标（▶ = 播放，⏸ = 暂停），固定宽度。文字版「⏸ 暂停」在窄 B 区里会被截成「暂(」
        self._play_btn = QPushButton("▶")
        self._play_btn.setFixedWidth(44)
        self._play_btn.setCheckable(True)
        self._play_btn.clicked.connect(self._toggle_play)
        self._play_btn.setToolTip("播放 / 暂停（快捷键：空格）")
        bar.addWidget(self._play_btn)

        # M44.1：「◀ 上一帧」「下一帧 ▶」缩成图标按钮，完整说明放进悬停提示。
        # 原因：1280 宽窗口下底栏放不下全部控件，按钮文字被截断（实测截图）；
        # 现在有了 , . 快捷键，按钮本身不需要写全称。省出约 100px 给 FPS 滑杆。
        # 用 |◀ ▶| 而不是 ◀ ▶：和「▶ 播放」区分开，一看就是「走一帧」。
        self._prev_btn = QPushButton("|◀")
        self._prev_btn.setToolTip("上一帧（快捷键：逗号 ,）")
        self._prev_btn.setFixedWidth(44)
        self._prev_btn.clicked.connect(self._prev_frame)
        bar.addWidget(self._prev_btn)

        self._next_btn = QPushButton("▶|")
        self._next_btn.setToolTip("下一帧（快捷键：句号 .）")
        self._next_btn.setFixedWidth(44)
        self._next_btn.clicked.connect(self._next_frame)
        bar.addWidget(self._next_btn)

        bar.addWidget(QLabel("FPS"))
        self._fps_slider = QSlider(Qt.Horizontal)
        self._fps_slider.setRange(FPS_MIN, FPS_MAX)
        self._fps_slider.setValue(12)
        # M44.1：只设最大宽度时，底栏按钮一多滑杆会被挤成一个点（1280 宽窗口实测）。
        # 加最小宽度，保证任何窗口宽度下都能拖动。
        self._fps_slider.setMinimumWidth(100)     # 100 足够拖动；再大会挤掉右边按钮
        self._fps_slider.setMaximumWidth(160)
        self._fps_slider.valueChanged.connect(self._on_fps_changed)
        bar.addWidget(self._fps_slider)
        self._fps_label = QLabel("12")
        self._fps_label.setStyleSheet("color: #D4AF37; min-width: 20px;")
        bar.addWidget(self._fps_label)

        self._loop_chk = QCheckBox("循环")
        self._loop_chk.setChecked(True)
        self._loop_chk.setStyleSheet("color: #96A1AD;")
        bar.addWidget(self._loop_chk)

        self._checker_chk = QCheckBox("棋盘格")
        self._checker_chk.setChecked(False)
        self._checker_chk.setStyleSheet("color: #96A1AD;")
        self._checker_chk.toggled.connect(self._canvas.set_checker)
        # M44.2a：按钮矩阵移到右栏后 B 区变窄（默认约 410px），底栏放不下全部控件，
        # 按钮文字被截断（实测截图「暂停」「棋盘格」「HUD」都只剩半截）。
        # 「棋盘格」是只影响画布显示的开关，挪到 B 区标题行（M44 规划里舞台标题行就放这类开关）
        self._header.insertWidget(1, self._checker_chk)

        # M36.2：显示层面板开关（组视图右上角的部件显隐/穿戴面板；默认开，上层持久化）
        self._layer_btn = QPushButton("☰ 显示层")
        self._layer_btn.setCheckable(True)
        self._layer_btn.setChecked(True)
        self._layer_btn.setToolTip(
            "显示层面板开关（组视图）：\n"
            "收起/展开右上角的 部件显隐 + 穿戴特效/穿戴翅膀 面板"
        )
        self._layer_btn.setStyleSheet(
            "QPushButton:checked { color: #D4AF37; border-color: #D4AF37; }"
        )
        self._layer_btn.toggled.connect(self._on_layer_toggled)
        bar.addWidget(self._layer_btn)

        bar.addStretch(1)
        outer.addLayout(bar)

        # 状态
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._advance)

        self._canvas_align = False                  # M34 固定画布对齐（随 show_sequence 传入）
        self._worker: DecodeWorker | None = None
        # 已请求停止、但还没真正结束的旧 worker。留着引用防止 Python 提前回收
        # （QThread 还在跑就被销毁会崩溃），它们结束后在 _reap_workers 里清掉。
        self._dying: list[DecodeWorker] = []
        self._frames: list[QPixmap] = []
        self._labels: list[str] = []
        self._index = 0
        self._fps = 12
        self._on_fps_changed(12)
        self._pending_box: tuple[int, int, int, int] | None = None   # M44.2c：解码中累计的内容范围
        self._pending_frames: list[QPixmap] = []   # 新序列解码中缓存（整体替换用）
        self._pending_labels: list[str] = []
        self._resume_paused = False                 # M24 自动刷新：解码后恢复暂停态（一次性）
        self._resume_idx = 0
        # 特效偏移微调状态
        self._flat_mask: list[bool] = []
        self._fx_part_keys: list[str] = []          # 各层 part_key（仅特效层有值）
        self._fx_offsets: dict[int, tuple[int, int]] = {}
        # M28：真正的特效层索引。穿戴的翅膀 flat_mask 也是 True（需居中对齐），
        # 但按 (方向,动作) 取帧、对齐本就准确，不参与 Ctrl+方向键偏移微调。
        self._fx_layer_indices: set[int] = set()
        # M54b：可微调的坐骑层（整个坐骑组同移）及偏移记忆 token
        self._mount_layer_indices: set[int] = set()
        self._mount_offset_token: str = ""
        self.setFocusPolicy(Qt.StrongFocus)          # 接收键盘事件
        # 微调防抖：连续按键合并为一次刷新（避免每次都重新解码全部帧导致卡顿）
        self._fx_debounce = QTimer(self)
        self._fx_debounce.setSingleShot(True)
        self._fx_debounce.setInterval(180)           # 180ms 内的连续按键合并
        self._fx_debounce.timeout.connect(self._flush_fx_offset)
        self._pending_fx: tuple[str, int, int] | None = None
        self._pending_mount: tuple[str, int, int] | None = None

    # ---------------- 公共 API ----------------
    def sizeHint(self) -> QSize:
        return QSize(500, 400)

    def minimumSizeHint(self) -> QSize:
        return QSize(200, 200)

    def set_matrix_widget(self, widget) -> None:
        """注入方向/动作按钮矩阵（ButtonMatrix 实例），显示在 B 区左侧 QScrollArea 内。

        不主动 setFixedWidth——交给 QScrollArea 的 widgetResizable=True 自动对齐 viewport 宽度；
        按钮矩阵高度超过 B 区时由垂直滚动条接管，避免按钮被裁切。
        """
        old = self._matrix_scroll.takeWidget()
        if old is not None:
            old.setParent(None)
        self._matrix_scroll.setWidget(widget)

    # ---------------- M44.2c：舞台标题行 ----------------
    def add_stage_toggle(self, widget: QWidget) -> None:
        """往舞台标题行放一个只影响舞台显示的开关（如「画布对齐」），排在标题右边、棋盘格前面。"""
        self._header.insertWidget(1, widget)

    def set_zoom(self, zoom: str) -> None:
        """由程序设置缩放档位（启动时恢复上次的选择）。不发 zoom_changed 信号。"""
        if zoom not in self._zoom_btns:
            return
        self._zoom_group.blockSignals(True)
        self._zoom_btns[zoom].setChecked(True)
        self._zoom_group.blockSignals(False)
        self._canvas.set_zoom(zoom)

    def zoom(self) -> str:
        return self._canvas.zoom()

    def _on_zoom_button_toggled(self, btn, checked: bool) -> None:
        """用户点了缩放按钮。互斥按钮组切换时先发「旧的弹起」再发「新的按下」，只处理后一次。"""
        if not checked:
            return
        key = next(k for k, b in self._zoom_btns.items() if b is btn)
        self._canvas.set_zoom(key)
        self.zoom_changed.emit(key)

    def _on_canvas_zoom_changed(self, zoom: str) -> None:
        """Ctrl+滚轮在画布里切了档位 → 把按钮的高亮同步过去，并通知主窗口记忆。"""
        self._zoom_group.blockSignals(True)
        self._zoom_btns[zoom].setChecked(True)
        self._zoom_group.blockSignals(False)
        self.zoom_changed.emit(zoom)

    def dock_side_panels(self) -> tuple[QWidget | None, "PartToggles", QLabel]:
        """M44 阶段 2a：把按钮矩阵和显示层面板交出来，放到右栏检查器里。

        返回 (按钮矩阵, 显示层面板, 占位提示)，由主窗口放进右栏。之后：
        - B 区左边的按钮列隐藏，画布占满整个 B 区
        - 显示层面板不再浮在画布右上角，跟着右栏的布局走（只算高度，不再挪位置）
        - 底栏「☰ 显示层」按钮隐藏（右栏区块标题负责展开/折叠），但开关逻辑照旧，
          设置记忆 display/layer_panel 和相关测试都不受影响
        - 单部件资源 / 未选中时，显示层位置显示一行占位提示，而不是一片空白
        不调用这个方法时，行为和以前完全一样。
        """
        self._docked = True
        matrix = self._matrix_scroll.takeWidget()     # 按钮矩阵直接放右栏，不再套一层内部滚动区
        self._matrix_container.hide()
        self._layer_btn.hide()
        tog = self._toggles
        tog.setParent(None)                           # 交给右栏；右栏 addWidget 时会重新设置父控件
        tog._title_lbl.hide()
        tog.setMinimumWidth(0)
        tog.setMaximumWidth(16777215)                 # 取消浮动时 setFixedSize 留下的固定宽度
        # 下拉框按内容自动撑宽会把右栏撑出横向滚动，改成「最少显示 8 个字、多余的省略」
        for combo in (tog._fx_combo, tog._wing_combo, tog._body_combo,
                      tog._hair_combo, tog._weapon_combo, tog._mount_combo):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)
        self._dock_placeholder = QLabel("当前选中的是单个部件，没有可开关的叠层。\n（在左栏点组头，可看叠层和穿戴效果）")
        self._dock_placeholder.setWordWrap(True)
        self._dock_placeholder.setStyleSheet("color: #7A828C; font-size: 13px; padding: 2px 0;")
        self._dock_placeholder.setVisible(not self._toggles_active)
        return matrix, tog, self._dock_placeholder

    def set_dir_overlay_enabled(self, enabled: bool) -> None:
        """「显向」toggle：开 = 画布响应 hover/拖拽方向热区；关 = 画布完全透明。"""
        self._canvas.set_dir_overlay_enabled(enabled)

    def set_stage_decor(self, state: dict) -> None:
        """M50：舞台装饰（场景背景 / 四周遮罩 / 阵图）状态，转发给画布。"""
        self._canvas.set_stage_decor(state)

    def set_available_dirs(self, dirs: set[str]) -> None:
        """同步模板 directions：限制 overlay 只响应这些方向。"""
        self._canvas.set_available_dirs(dirs)

    def set_current_dir(self, direction: str | None) -> None:
        """同步当前选中方向（overlay 金色高亮）。"""
        self._canvas.set_current_dir(direction)

    def show_part_toggles(self, parts: dict[str, str], hidden: set[str],
                          scale_info: dict[str, tuple[str, float]] | None = None) -> None:
        """组视图：显示右侧逐部件显隐 toggle。parts = {part 名: 中文名}。

        scale_info（M48）：{行 key: (缩放 key, 当前比例)}，只有列在里面的行能缩放。
        """
        self._toggles_active = True
        if self._dock_placeholder is not None:
            self._dock_placeholder.hide()
        self._toggles.set_parts(parts, hidden, scale_info)
        # M36.2：面板开关关闭时保持隐藏（数据已就绪，打开开关即显示）
        if self._layer_btn.isChecked():
            self._toggles.show()
            self._reposition_toggles()

    def hide_part_toggles(self) -> None:
        """单部件视图/无选中：隐藏右侧 toggle 列表。"""
        self._toggles_active = False
        self._toggles.hide()
        if self._dock_placeholder is not None:
            self._dock_placeholder.show()

    def set_layer_panel_visible(self, visible: bool) -> None:
        """M36.2：启动恢复显示层面板开关（不重复发信号）。"""
        if self._layer_btn.isChecked() != visible:
            self._layer_btn.blockSignals(True)
            self._layer_btn.setChecked(visible)
            self._layer_btn.blockSignals(False)
        if self._toggles_active:
            if visible and not self._toggles.isVisible():
                self._toggles.show()
                self._reposition_toggles()
            elif not visible:
                self._toggles.hide()

    def _on_layer_toggled(self, visible: bool) -> None:
        if self._toggles_active:
            if visible:
                self._toggles.show()
                self._reposition_toggles()
            else:
                self._toggles.hide()
        self.layer_panel_toggled.emit(visible)

    def set_fx_part_keys(self, keys: list[str]) -> None:
        """设置各层 part_key 列表（与 layers 同序），供键盘微调信号使用。

        由 app.py 在调用 show_sequence 后调用。
        """
        self._fx_part_keys = keys

    def set_fx_layer_indices(self, indices: set[int]) -> None:
        """M28：标记哪些层是「真正的特效层」（扁平结构资源）。

        穿戴的翅膀 flat_mask 也是 True（独立资源需居中对齐），但它按
        (方向,动作) 取帧、对齐本就准确，不需要微调 → 靠这个集合排除。
        """
        self._fx_layer_indices = set(indices)

    def set_mount_layer_indices(self, indices: set[int], token: str = "") -> None:
        """M54b：标记可微调的坐骑层（整组同移）与偏移记忆 token。"""
        self._mount_layer_indices = set(indices)
        self._mount_offset_token = token

    def _nudge_mount(self, dx: int, dy: int) -> None:
        """M54b：坐骑整组同移 (dx, dy)，并入队防抖保存。"""
        if not self._mount_layer_indices:
            return
        idx0 = min(self._mount_layer_indices)
        old = self._fx_offsets.get(idx0, (0, 0))
        new = (old[0] + dx, old[1] + dy)
        for i in self._mount_layer_indices:
            self._fx_offsets[i] = new
        self._pending_mount = (self._mount_offset_token, new[0], new[1])
        self._fx_debounce.start()

    def keyPressEvent(self, event) -> None:
        """Ctrl+方向键 / Ctrl+Shift+方向键：微调层偏移（每次 5px，防抖刷新）。

        - Ctrl+方向键：微调特效层（M26）；当前没有可调特效层时改为微调坐骑（M54b）
        - Ctrl+Shift+方向键：微调坐骑整组（M54b，影子/ride_back/ride_front 同移）
        防抖机制：按键只更新本地偏移值并入队，180ms 后才真正触发重绘/重新合成。
        避免连续按键时每次都重新解码全部帧（20帧特效场景会明显卡顿）。
        """
        if (event.modifiers() & Qt.ControlModifier and
                event.key() in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down)):
            step = 5
            dx, dy = 0, 0
            key = event.key()
            if key == Qt.Key_Left:
                dx = -step
            elif key == Qt.Key_Right:
                dx = step
            elif key == Qt.Key_Up:
                dy = -step
            elif key == Qt.Key_Down:
                dy = step
            shift = bool(event.modifiers() & Qt.ShiftModifier)
            if shift and self._mount_layer_indices:
                self._nudge_mount(dx, dy)
                return
            # M28：优先定位真正的特效层——穿戴的翅膀 flat_mask 也是 True
            #（需居中对齐），但它按 (方向,动作) 取帧、对齐本就准确，不参与微调。
            fx_idx = min(self._fx_layer_indices) if self._fx_layer_indices else None
            if fx_idx is None and not self._fx_layer_indices and self._mount_layer_indices:
                # M54b：没有真正可调的特效层时，Ctrl+方向键直接调坐骑
                self._nudge_mount(dx, dy)
                return
            if fx_idx is None:
                for i, is_flat in enumerate(self._flat_mask):
                    if is_flat:
                        fx_idx = i
                        break
            if fx_idx is None or fx_idx >= len(self._fx_part_keys):
                super().keyPressEvent(event)
                return
            # 更新本地偏移（立即生效于后续合成）
            old = self._fx_offsets.get(fx_idx, (0, 0))
            new = (old[0] + dx, old[1] + dy)
            self._fx_offsets[fx_idx] = new
            key_name = self._fx_part_keys[fx_idx] if fx_idx < len(self._fx_part_keys) else f"layer{fx_idx}"
            # 入队并重启防抖计时器（连续按键只触发最后一次）
            self._pending_fx = (key_name, new[0], new[1])
            self._fx_debounce.start()
        else:
            super().keyPressEvent(event)

    def _flush_fx_offset(self) -> None:
        """防抖到期：真正发出偏移变更信号（触发保存 + 重新合成）。"""
        if self._pending_fx is not None:
            key_name, dx, dy = self._pending_fx
            self._pending_fx = None
            self.fx_offset_changed.emit(key_name, dx, dy)
        if self._pending_mount is not None:
            token, dx, dy = self._pending_mount
            self._pending_mount = None
            self.mount_offset_changed.emit(token, dx, dy)

    def _reposition_toggles(self) -> None:
        """显示层靠右上角；高度超出宿主时限制并交由内部滚动。"""
        host, tog = self._stack_host, self._toggles
        if self._docked:
            # M44.2a：已在右栏里——宽度跟右栏，高度按内容算（右栏整列会滚动，不需要限高）
            if tog._items or tog.wear_selector_count:
                tog.setFixedHeight(tog.content_height())
            return
        btns = [b for _, b in tog._items]
        n = len(btns)
        if n:
            # 尺寸手动按内容计算：QScrollArea 的 sizeHint 在按钮刚加入时
            # 不会自动失效（拿到的是过期小尺寸），不能依赖 adjustSize。
            w = max(b.sizeHint().width() for b in btns) + 16 + 10  # 边距 + 滚动条余量
            # M44.1b：高度改为按实际控件逐项累加（见 PartToggles.content_height 的说明），
            # 修复字号调大后最下面的「☑ 整体」被截掉一半
            h = tog.content_height()
            # M26/M28：有穿戴下拉框时，面板宽度至少要放得下下拉框
            if tog.wear_selector_count:
                w = max(w, tog.wear_selector_hint_width() + 16 + 10)
            tog.setFixedSize(w, h)
        # 高度上限：超出宿主则收窄到宿主高度，内部滚动接管
        max_h = host.height() - 8
        if n and tog.height() > max_h and max_h > 80:
            tog.setMaximumHeight(max_h)
        # M35：host 已是纯画布区（不含左侧按钮列），右上角直接贴边
        x = max(4, host.width() - tog.width() - 8)
        y = 4  # 右上角：紧贴顶部
        tog.move(x, y)
        tog.raise_()

    def eventFilter(self, obj, event) -> bool:
        """stack_host 尺寸变化（splitter 拖动/窗口缩放）时同步 toggle 位置。"""
        if obj is self._stack_host and event.type() == QEvent.Type.Resize:
            self._reposition_toggles()
        return super().eventFilter(obj, event)

    def part_toggles_signal(self):
        """暴露 toggled 信号供上层连接。"""
        return self._toggles.toggled

    def fx_dressed_signal(self):
        """M26：暴露 fx_dressed 信号供上层连接（穿戴特效切换）。"""
        return self._toggles.fx_dressed

    def layer_scale_changed_signal(self):
        """M48：暴露 scale_changed 信号供上层连接（右键菜单改了层缩放）。"""
        return self._toggles.scale_changed

    def set_fx_library(self, items: list[tuple[str, str]], current: str = "") -> None:
        """M26：把全局特效库灌进显示层面板的下拉框；空列表则隐藏。"""
        self._toggles.set_fx_library(items, current)
        self._reposition_toggles()

    def wing_dressed_signal(self):
        """M28：暴露 wing_dressed 信号供上层连接（穿戴翅膀切换）。"""
        return self._toggles.wing_dressed

    def set_wing_library(self, items: list[tuple[str, str]], current: str = "") -> None:
        """M28：把全局翅膀库灌进显示层面板的下拉框；空列表则隐藏。"""
        self._toggles.set_wing_library(items, current)
        self._reposition_toggles()

    def look_dressed_signal(self):
        """M38：穿戴时装/头发/武器信号 (部位槽位, 形象组 key)。"""
        return self._toggles.look_dressed

    def set_body_library(self, items: list[tuple[str, str]], current: str = "") -> None:
        """M38：把可穿戴的时装（body）形象组灌进下拉框；空列表则隐藏。"""
        self._toggles.set_body_library(items, current)
        self._reposition_toggles()

    def set_hair_library(self, items: list[tuple[str, str]], current: str = "") -> None:
        """M38：把可穿戴的头发（hair）形象组灌进下拉框。"""
        self._toggles.set_hair_library(items, current)
        self._reposition_toggles()

    def set_weapon_library(self, items: list[tuple[str, str]], current: str = "") -> None:
        """M38：把可穿戴的武器（weapon）形象组灌进下拉框。"""
        self._toggles.set_weapon_library(items, current)
        self._reposition_toggles()

    def mount_dressed_signal(self):
        """M54：暴露 mount_dressed 信号供上层连接（穿戴坐骑切换）。"""
        return self._toggles.mount_dressed

    def set_mount_library(self, items: list[tuple[str, str]], current: str = "") -> None:
        """M54：把可穿戴的坐骑组列表灌进「穿戴坐骑」下拉框；空列表则隐藏。"""
        self._toggles.set_mount_library(items, current)
        self._reposition_toggles()

    def show_sequence(
        self,
        layers: list[list[Path]],
        flat_mask: list[bool] | None = None,
        fx_offsets: dict[int, tuple[int, int]] | None = None,
        start_idx: int = 0,
        canvas_align: bool = False,
        layer_scales: dict[int, float] | None = None,
    ) -> None:
        """layers[0] 为最底层；多层即同 ID 叠层合成。

        切换体验（M6）：**延迟清空 + 整体替换**——保留旧动画继续播放直到
        新序列全部解码完成，避免切换瞬间画布闪黑。

        canvas_align（M34）：固定画布对齐——窗口=原始渲染画布、普通层不平移，
        跨视图（有无武器/不同部件组合）角色位置纹丝不动。

        layer_scales（M48）：层缩放 {层下标: 系数}，轴心 = 该层原始画布中心。
        """
        self._stop_worker()
        if not layers or all(len(layer) == 0 for layer in layers):
            self._frames = []
            self._labels = []
            self._index = 0
            self._canvas.set_frame(None)
            self._canvas.set_blank_hint(False)
            self._play_btn.setChecked(False)
            self._play_btn.setText("▶")
            self._timer.stop()
            self._title.setText("B · GIF 动画预览（无帧）")
            return

        self._title.setText("B · GIF 动画预览 · 解码中…")
        self._pending_box = None
        self._pending_frames = []
        self._pending_labels = []
        self._canvas.set_blank_hint(False)   # M36：新序列解码前清掉旧空帧提示
        # 存储特效层信息供键盘微调使用
        self._flat_mask = flat_mask or []
        self._fx_offsets = fx_offsets or {}
        self._canvas_align = canvas_align           # M34：标题文案用
        # part_keys 需要由调用方通过 set_fx_part_keys 设置（app.py 在调用 show_sequence 后设置）
        self._worker = DecodeWorker(layers, flat_mask=flat_mask, fx_offsets=fx_offsets,
                                    canvas_align=canvas_align, layer_scales=layer_scales)
        self._worker.frame_ready.connect(self._on_frame)
        self._worker.finished.connect(self._on_done)
        self._worker.start()

    def goto_frame(self, idx: int) -> None:
        """跳转到指定帧并暂停，方便对照 A 区细节。"""
        self._pause()
        self._set_index(idx)

    # ---------------- M44.1：快捷键用的公共方法 ----------------
    # 主窗口注册的快捷键（空格 / , / . / Home / End）只调用这里的方法，
    # 不直接碰内部的按钮和定时器，以后改播放逻辑时快捷键不用跟着改。
    def toggle_play(self) -> None:
        """空格：播放 ↔ 暂停。

        直接模拟点一下「播放」按钮：按钮的勾选状态、文字、定时器
        都走原来的 _toggle_play 逻辑，保证和鼠标点击效果完全一样。
        """
        if not self._frames:          # 还没有帧（未选中资源 / 解码中）→ 什么都不做
            return
        self._play_btn.click()

    def step_frame(self, delta: int) -> None:
        """逗号 / 句号：上一帧（delta=-1）/ 下一帧（delta=+1），自动暂停。"""
        if delta < 0:
            self._prev_frame()        # 原有方法：会先暂停，再循环回绕到上一帧
        else:
            self._next_frame()

    def goto_edge(self, last: bool) -> None:
        """Home / End：跳到第一帧 / 最后一帧，并暂停。"""
        if not self._frames:
            return
        self._pause()
        self._set_index(len(self._frames) - 1 if last else 0)

    def current_index(self) -> int:
        """当前显示的是第几帧（从 0 开始），测试和状态显示用。"""
        return self._index

    def is_playing(self) -> bool:
        return self._timer.isActive()

    def set_resume_state(self, paused: bool, idx: int) -> None:
        """下一次序列解码完成后的恢复方式（M24 自动刷新用，一次性）。

        paused=True：恢复到暂停态并跳到第 idx 帧（clamp 到有效范围），用于
        重扫前正在逐帧对照的场景；默认（False）解码完成后自动播放不变。
        """
        self._resume_paused = paused
        self._resume_idx = idx

    # ---------------- 内部 ----------------
    def _stop_worker(self, wait: bool = False) -> None:
        """让当前解码线程停下。

        wait=False（默认，切换序列时用）：只发中断请求，**不阻塞界面线程**。
            旧 worker 的残留信号靠 _on_frame/_on_done 里的 sender() 校验丢弃。
            以前这里写 quit()+wait()，而 DecodeWorker.run 没有事件循环、quit() 无效，
            wait() 会把界面线程锁到整条序列解码完（实测 896ms）——连续翻条目时
            每次点击都要付一遍上一条的剩余解码时间，这就是卡顿的主因。
        wait=True（关窗/清理时用）：等它真正结束，避免线程还在跑就被销毁。
        """
        w = self._worker
        self._worker = None
        if w is not None and w.isRunning():
            w.requestInterruption()
            if wait:
                w.wait()
            else:
                # thread_done 在线程真正结束时发 → 自动回收，不必等下一次切换才清理
                w.thread_done.connect(self._reap_workers)
                self._dying.append(w)
        self._reap_workers()

    def _reap_workers(self) -> None:
        """清掉已经结束的旧 worker（deleteLater 交给事件循环）。"""
        still = []
        for w in self._dying:
            if w.isRunning():
                still.append(w)
            else:
                w.deleteLater()
        self._dying = still

    def wait_workers(self) -> None:
        """等所有解码线程结束（关窗 / atexit 兜底用，避免 QThread 还在跑就被销毁）。"""
        self._stop_worker(wait=True)
        for w in self._dying:
            w.requestInterruption()
            w.wait()
        self._dying = []

    def _on_frame(self, idx: int, img, label: str) -> None:
        # sender() 竞态防护：旧 worker 残留的 queued 信号直接忽略
        if self._worker is None or self.sender() is not self._worker:
            return
        self._pending_frames.append(_img_to_pixmap(img))
        self._pending_labels.append(label)
        # M44.2c：累计「有内容的范围」（所有帧的并集），解码完用它的中心当显示焦点
        try:
            box = img.getchannel("A").getbbox()          # 透明的地方不算；整张全透明得到 None
        except (ValueError, AttributeError):              # 没有透明通道：当作整张都有内容
            box = (0, 0, img.width, img.height)
        if box is not None:
            b = self._pending_box
            self._pending_box = box if b is None else (
                min(b[0], box[0]), min(b[1], box[1]), max(b[2], box[2]), max(b[3], box[3]))

    def _on_done(self, total: int) -> None:
        if self._worker is None or self.sender() is not self._worker:
            return
        self._frames = self._pending_frames
        self._labels = self._pending_labels
        self._pending_frames = []
        self._pending_labels = []
        box, self._pending_box = self._pending_box, None
        self._canvas.set_focus(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2) if box else None)
        # M36：整条序列全透明 → 画布中央显示空帧警示，标题同步标注
        all_blank = getattr(self._worker, "all_blank", False)
        self._canvas.set_blank_hint(all_blank and bool(self._frames))
        align = "画布对齐" if self._canvas_align else "并集 bbox"
        blank_seg = "⚠ 空帧占位 · " if all_blank else ""
        self._title.setText(f"B · GIF 动画预览（{total} 帧 · {blank_seg}{align} · 防抖动）")
        if not self._frames:
            return
        resume_paused = self._resume_paused
        resume_idx = self._resume_idx
        self._resume_paused = False      # 一次性，只对下一帧序列生效
        if resume_paused:
            self.goto_frame(min(resume_idx, len(self._frames) - 1))
            return
        self._index = 0
        self._canvas.set_frame(self._frames[0])
        self.frame_changed.emit(0)                   # M44.2b：新序列从第 0 帧开始播
        self._play_btn.setChecked(True)
        self._play_btn.setText("⏸")
        self._timer.start()

    def _toggle_play(self, checked: bool) -> None:
        if not self._frames:
            self._play_btn.setChecked(False)
            return
        if checked:
            self._timer.start()
            self._play_btn.setText("⏸")
        else:
            self._timer.stop()
            self._play_btn.setText("▶")

    def _pause(self) -> None:
        self._play_btn.setChecked(False)
        self._timer.stop()
        self._play_btn.setText("▶")

    def _advance(self) -> None:
        if not self._frames:
            return
        next_idx = self._index + 1
        if next_idx >= len(self._frames):
            if self._loop_chk.isChecked():
                next_idx = 0
            else:
                self._pause()
                return
        self._set_index(next_idx)

    def _prev_frame(self) -> None:
        if not self._frames:
            return
        self._pause()
        self._set_index((self._index - 1) % len(self._frames))

    def _next_frame(self) -> None:
        if not self._frames:
            return
        self._pause()
        self._set_index((self._index + 1) % len(self._frames))

    def _set_index(self, idx: int) -> None:
        self._index = max(0, min(idx, len(self._frames) - 1))
        self._canvas.set_frame(self._frames[self._index])
        self.frame_changed.emit(self._index)         # M44.2b：通知胶片条（播放、逐帧、跳帧都走这里）

    def _on_fps_changed(self, value: int) -> None:
        self._fps = max(FPS_MIN, min(FPS_MAX, value))
        self._fps_label.setText(str(self._fps))
        self._timer.setInterval(int(1000 / self._fps))
