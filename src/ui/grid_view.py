"""A 区：序列帧网格显示（M2）。

- 100% 原尺寸、透明无边框、按并集 bbox 裁剪（非破坏性）
- 同 ID 叠层：传多层帧序列，按 layer_order 从下到上合成到统一窗口
- 解码/合成放在 QThread 后台，避免卡 UI（逐帧解码见 imageops 注释）
- 点击某帧 → frame_clicked(index)（M3 接 B 区跳转）
- 布局采用 FlowLayout：按帧实际尺寸从左到右流动排列，视口宽度不足时自动换行

M44 阶段 2b：三种显示模式（标题行右边的三段式按钮）
- 原图：100% 原尺寸，超出时滚动（尊重「画布对齐」开关）
- 自适应：全部帧一屏显示（按内容裁剪）
- 胶片：一行横排、横向滚动，缩略图高度跟着面板高度走（按内容裁剪）——放在 B 区舞台下方当「进度条」用：
  当前播放到的帧有金色框（B 区每换一帧通知一次 set_current），点击某帧 = B 区跳到这一帧并暂停
"""
from __future__ import annotations

import math
import numpy as np
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QPoint, QSize, QRect, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QLayout, QLayoutItem, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .hover_scroll import enable_hover_scroll
from .worker import DecodeWorker


class FlowLayout(QLayout):
    """Qt 官方示例风格的流式布局：子控件按尺寸横向排列，宽度不足自动换行。"""

    def __init__(self, parent=None, margin=0, h_spacing=6, v_spacing=6):
        super().__init__(parent)
        if parent is not None:
            self.setContentsMargins(margin, margin, margin, margin)
        self._h_spacing = h_spacing
        self._v_spacing = v_spacing
        self._items: list[QLayoutItem] = []

    def __del__(self):
        item = self.takeAt(0)
        while item is not None:
            item = self.takeAt(0)

    def addItem(self, item: QLayoutItem):
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> QLayoutItem | None:
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margin = self.contentsMargins()
        size += QSize(margin.left() + margin.right(), margin.top() + margin.bottom())
        return size

    def _do_layout(self, rect, test_only=False) -> int:
        left, top, right, bottom = self.getContentsMargins()
        effective = rect.adjusted(left, top, -right, -bottom)
        x = effective.x()
        y = effective.y()
        line_height = 0

        for item in self._items:
            wid = item.widget()
            space_x = self._h_spacing
            space_y = self._v_spacing
            if wid is not None:
                space_x += wid.style().layoutSpacing(
                    QSizePolicy.ControlType.PushButton,
                    QSizePolicy.ControlType.PushButton,
                    Qt.Orientation.Horizontal,
                )
                space_y += wid.style().layoutSpacing(
                    QSizePolicy.ControlType.PushButton,
                    QSizePolicy.ControlType.PushButton,
                    Qt.Orientation.Vertical,
                )

            next_x = x + item.sizeHint().width() + space_x
            if next_x - space_x > effective.right() and line_height > 0:
                x = effective.x()
                y += line_height + space_y
                next_x = x + item.sizeHint().width() + space_x
                line_height = 0

            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), item.sizeHint()))

            x = next_x
            line_height = max(line_height, item.sizeHint().height())

        return y + line_height - rect.y() + bottom


def _img_to_pixmap(img) -> QPixmap:
    """PIL RGBA → QPixmap（在主线程执行，QPixmap 不可跨线程）。"""
    arr = np.asarray(img.convert("RGBA"))
    h, w = arr.shape[:2]
    qimg = QImage(arr.tobytes(), w, h, w * 4, QImage.Format_RGBA8888)
    return QPixmap.fromImage(qimg)


class _FrameCell(QFrame):
    """单个帧格：图片居中 + 底部帧名标签，固定尺寸保证对齐。"""
    clicked = Signal(int)
    copied = Signal(str)

    # 样式常量（与 B 区按钮风格一致）
    _LABEL_H = 18          # 底部标签高度
    _PAD = 2               # 图片区域内边距

    def __init__(self, idx: int, parent=None):
        super().__init__(parent)
        self._idx = idx
        self._pix: QPixmap | None = None
        self._orig_pix: QPixmap | None = None   # 原图（未缩放），自适应模式按此重算
        self._image = None                      # PIL.Image 原图
        self._label_text = ""
        self._cell_size: QSize | None = None  # 统一格子尺寸（含标签）
        self._current = False                   # M44.2b：是不是 B 区当前播放到的帧（画金色框）
        self.setStyleSheet(
            "_FrameCell { background: transparent; border: 1px solid transparent; border-radius: 4px; }"
            "_FrameCell:hover { background: rgba(212, 175, 55, 0.08); border-color: rgba(212, 175, 55, 0.3); }"
        )
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

    def set_image(self, img) -> None:
        self._image = img

    def set_pixmap(self, pix: QPixmap) -> None:
        self._pix = pix
        self._orig_pix = pix

    def set_label(self, text: str) -> None:
        self._label_text = text

    def set_current(self, current: bool) -> None:
        """M44.2b：标记为「当前帧」——画金色框（只在状态变化时重画，播放时开销很小）。"""
        if self._current != current:
            self._current = current
            self.update()

    def set_cell_size(self, size: QSize) -> None:
        """统一格子尺寸（图片区 + 标签区）。所有 cell 用同一尺寸保证对齐。"""
        self._cell_size = size
        self.setFixedSize(size)
        self.update()

    def rescale_pixmap(self, target_w: int, target_h: int) -> None:
        """自适应模式：按目标图片区尺寸缩放原图（保持比例，居中）。

        target_w/target_h = 图片区可用尺寸（已扣除内边距和标签高度）。
        """
        if self._orig_pix is None or self._orig_pix.isNull():
            return
        scaled = self._orig_pix.scaled(
            target_w, target_h,
            Qt.KeepAspectRatio, Qt.SmoothTransformation,
        )
        self._pix = scaled
        self.update()

    def contextMenuEvent(self, event) -> None:
        """右键上下文菜单：复制当前帧原图（支持去透明边缘与保留透明通道）。"""
        if self._image is None:
            return
        from PySide6.QtWidgets import QMenu
        from ..core.clipboard_util import copy_image_to_clipboard

        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #2A2E33; color: #E8E4D9; border: 1px solid #3A3F46; padding: 4px; border-radius: 4px; }"
            "QMenu::item { padding: 6px 18px; font-size: 14px; border-radius: 2px; }"
            "QMenu::item:selected { background: #D4AF37; color: #1E2023; font-weight: bold; }"
            "QMenu::separator { height: 1px; background: #3A3F46; margin: 4px 6px; }"
        )

        act_crop = menu.addAction(f"📋 复制原图 (去透明边缘 · {self._label_text})")
        font = act_crop.font()
        font.setBold(True)
        act_crop.setFont(font)

        act_full = menu.addAction(f"📋 复制原图 (完整原尺寸 · {self._label_text})")

        action = menu.exec(event.globalPos())
        if action == act_crop:
            ok, msg, (w, h) = copy_image_to_clipboard(self._image, crop_transparent=True)
            if ok:
                self.copied.emit(f"已复制第 {self._label_text} 帧有效原图 ({w}×{h}) 到剪贴板，可直接在 PS 中粘贴")
        elif action == act_full:
            ok, msg, (w, h) = copy_image_to_clipboard(self._image, crop_transparent=False)
            if ok:
                self.copied.emit(f"已复制第 {self._label_text} 帧完整画布 ({w}×{h}) 到剪贴板，可直接在 PS 中粘贴")

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self._idx)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        from PySide6.QtGui import QColor, QFont, QPainter

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)

        rect = self.rect()
        # 图片区（顶部，留出底部标签高度）
        img_rect = QRect(
            self._PAD, self._PAD,
            rect.width() - 2 * self._PAD,
            rect.height() - self._LABEL_H - self._PAD,
        )

        # 画图片（居中、100% 原尺寸，大于区域时按比例缩放但通常不会发生——bbox 已裁剪）
        if self._pix is not None and not self._pix.isNull():
            pix = self._pix
            # 居中绘制：图片左上角对齐 img_rect 左上角
            x = img_rect.x() + (img_rect.width() - pix.width()) // 2
            y = img_rect.y() + (img_rect.height() - pix.height()) // 2
            p.drawPixmap(x, y, pix)

        # 底部标签
        label_rect = QRect(
            0, rect.height() - self._LABEL_H,
            rect.width(), self._LABEL_H,
        )
        p.setPen(QColor("#96A1AD"))
        font = QFont()
        font.setPointSize(8)
        p.setFont(font)
        p.drawText(label_rect, Qt.AlignCenter, self._label_text)

        # M44.2b：当前帧——金色 2px 圆角框（和左栏、按钮的「选中=金色」一致）
        if self._current:
            from PySide6.QtGui import QPen
            p.setPen(QPen(QColor("#D4AF37"), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRect(1, 1, rect.width() - 2, rect.height() - 2), 4, 4)


# M44.2b：胶片模式在面板还没显示出来（高度为 0，比如测试里窗口没 show）时用的缩略图格子高度
STRIP_FALLBACK_H = 130


class GridView(QFrame):
    frame_clicked = Signal(int)
    frame_copied = Signal(str)
    mode_changed = Signal(str)   # M44.2b：用户切换了显示模式（"orig" / "fit" / "strip"）

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        # 标题行：标题 + 右侧「原图 | 自适应」两段式切换
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(0)
        self._title = QLabel("A · 序列帧网格")
        # M44.1：区标题字号 12 → 14
        self._title.setStyleSheet("color: #96A1AD; font-size: 14px; letter-spacing: 1px;")
        # M44.1：标题放不下时允许被截短，不要反过来把右边的「原图|自适应」按钮挤出去
        self._title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._title.setMinimumWidth(0)
        header.addWidget(self._title, 1)
        header.addSpacing(8)          # 标题和按钮之间留点空隙，截短时不会贴着按钮
        # M44.1：原来是单个按钮，文字显示的是「点了会变成什么」（选中自适应时写着「原图」），
        # 和其他开关「高亮 = 当前状态」的逻辑相反，容易看反。
        # 现在改成两个并排按钮，哪个金色高亮就是当前模式，文字固定不变。
        #   - self._orig_btn：原图（100% 原尺寸）
        #   - self._mode_btn：自适应（一屏全显）——沿用旧名字，
        #     app.py 里 `_mode_btn.isChecked()` = 是否自适应 的用法完全不变
        seg_style = (
            "QPushButton { color: #96A1AD; background: #2A2E33; border: 1px solid #3A3F46;"
            " padding: 0 10px; font-size: 13px; }"
            "QPushButton:hover { color: #E8E4D9; }"
            "QPushButton:checked { color: #1E2023; background: #D4AF37; border-color: #D4AF37;"
            " font-weight: 600; }"
        )
        self._orig_btn = QPushButton("原图")
        self._mode_btn = QPushButton("自适应")
        # M44.2b：第三个模式「胶片」——一行横排，放在 B 区下方当进度条用
        self._strip_btn = QPushButton("胶片")
        for btn, corner in ((self._orig_btn, "border-top-left-radius: 4px; border-bottom-left-radius: 4px;"),
                            (self._mode_btn, ""),          # 中间那个不圆角，三个拼起来像一整条
                            (self._strip_btn, "border-top-right-radius: 4px; border-bottom-right-radius: 4px;")):
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(24)
            # 左按钮圆左角、右按钮圆右角，拼起来像一个整体
            btn.setStyleSheet(seg_style.replace("font-size: 13px; }", f"font-size: 13px; {corner} }}", 1))
            header.addWidget(btn)
        self._orig_btn.setToolTip("原图：100% 原尺寸显示，超出时滚动")
        self._mode_btn.setToolTip("自适应：全部帧一屏显示；缩略图按内容裁剪，不受「画布对齐」影响")
        self._strip_btn.setToolTip("胶片：一行横排、横向滚动（鼠标滚轮可左右滚）；当前播放帧金色框，点击跳到该帧")
        self._orig_btn.setChecked(True)               # 默认原图（与旧版默认一致）
        # QButtonGroup 设为互斥：同一时间只能有一个按钮按下
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_group.addButton(self._orig_btn)
        self._mode_group.addButton(self._mode_btn)
        self._mode_group.addButton(self._strip_btn)
        # M44.2b：三个按钮任何一个变化都通知（互斥组切换时会先发「旧按钮弹起」再发「新按钮按下」，
        # 处理函数里只认「按下」那一次）
        self._mode_group.buttonToggled.connect(self._on_mode_button_toggled)
        layout.addLayout(header)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        enable_hover_scroll(self._scroll)  # 鼠标离开自动隐藏滚动条
        # 细滚动条 + 透明轨道：内容不溢出时 AsNeeded 自动隐藏，溢出时才滑出 8px 细条。
        self._scroll.setStyleSheet(
            "QScrollArea { background: #1E2023; border: 1px solid #3A3F46; border-radius: 6px; }"
            "QScrollBar:vertical, QScrollBar:horizontal { background: transparent; border: none; margin: 0; }"
            "QScrollBar:vertical { width: 8px; }"
            "QScrollBar:horizontal { height: 8px; }"
            "QScrollBar::handle { background: #4A4F56; border-radius: 4px; min-height: 24px; min-width: 24px; }"
            "QScrollBar::handle:hover { background: #5A6068; }"
            "QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { background: transparent; border: none; }"
        )
        self._viewport = QWidget()
        self._flow = FlowLayout(self._viewport, margin=8, h_spacing=6, v_spacing=6)
        self._scroll.setWidget(self._viewport)
        layout.addWidget(self._scroll, 1)
        # M44.2b：胶片模式下，鼠标滚轮（上下滚）改成左右滚动，不用去拖底下那根细滚动条
        self._scroll.viewport().installEventFilter(self)
        self._current = -1           # M44.2b：当前帧（B 区正在显示的第几帧），-1 = 没有

        self._canvas_align = False                  # M34 固定画布对齐（随 show_sequence 传入）
        # M44.1：记住上一次 show_sequence 的参数。切换「原图/自适应」时，
        # 如果画布对齐是开的，需要用另一种对齐方式重新解码一遍（见 _on_mode_toggled）
        self._last_args: tuple | None = None
        self._requested_align = False               # 调用方要求的画布对齐（不论当前模式）
        self._worker: DecodeWorker | None = None
        # 已请求停止、但还没真正结束的旧 worker。留着引用防止 Python 提前回收
        # （QThread 还在跑就被销毁会崩溃），它们结束后在 _reap_workers 里清掉。
        self._dying: list[DecodeWorker] = []
        self._cells: list[_FrameCell] = []
        self._pending: list[tuple[int, object, str]] = []  # (idx, PIL.Image, label) 缓存
        # 解码完成后保存，供「原图/自适应」切换重算用
        self._loaded: list[tuple[QPixmap, str, int]] = []  # (pixmap, label, idx)
        self._max_w = self._max_h = 0  # 原图最大尺寸
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(500, 400)

    def minimumSizeHint(self) -> QSize:
        # M44.2b：胶片条放在 B 区下方，允许拖得比较矮（110 ≈ 标题行 + 一排小缩略图）
        return QSize(160, 110)

    # ---------------- M44.2b：显示模式 ----------------
    def mode(self) -> str:
        """当前显示模式："orig"（原图）/ "fit"（自适应）/ "strip"（胶片）。"""
        if self._strip_btn.isChecked():
            return "strip"
        return "fit" if self._mode_btn.isChecked() else "orig"

    def set_mode(self, mode: str) -> None:
        """由程序设置模式（启动时恢复上次的选择）。**不发** mode_changed 信号，也不重新解码。"""
        btn = {"orig": self._orig_btn, "fit": self._mode_btn, "strip": self._strip_btn}.get(mode)
        if btn is None:
            return
        self._mode_group.blockSignals(True)
        btn.setChecked(True)
        self._mode_group.blockSignals(False)
        self._apply_mode_ui()
        if self._loaded:
            self._build_cells()

    def _apply_mode_ui(self) -> None:
        """不同模式下滚动条的规则不一样。

        胶片：只横向滚动，竖向滚动条永远不出现（hover_scroll 鼠标进入时会恢复记下的策略，所以要一起改）
        其他：竖向按需出现；取消胶片模式给内容区设的最小宽度
        """
        strip = self.mode() == "strip"
        v = Qt.ScrollBarAlwaysOff if strip else Qt.ScrollBarAsNeeded
        self._scroll._hover_v_policy = v
        self._scroll.setVerticalScrollBarPolicy(v)
        if not strip:
            self._viewport.setMinimumWidth(0)

    # ---------------- M44.2b：当前帧高亮 ----------------
    def set_current(self, idx: int, follow: bool = False) -> None:
        """B 区换到第 idx 帧时调用：这一帧画金色框。

        follow=True 时把这一帧滚动到看得见的位置（暂停 / 逐帧时用；
        播放时不跟着滚，免得用户手动往后翻的时候被拽回来）。
        """
        if idx == self._current and not follow:
            return
        self._current = idx
        target = None
        for c in self._cells:
            on = c._idx == idx
            c.set_current(on)
            if on:
                target = c
        if follow and target is not None:
            self._scroll.ensureWidgetVisible(target, 40, 0)

    def eventFilter(self, obj, event) -> bool:
        """胶片模式：滚轮上下滚 → 内容左右滚。"""
        if (event.type() == QEvent.Type.Wheel and obj is self._scroll.viewport()
                and self.mode() == "strip"):
            bar = self._scroll.horizontalScrollBar()
            delta = event.angleDelta().y() or event.angleDelta().x()
            bar.setValue(bar.value() - delta)
            return True                  # 已处理，不再让滚动区按「上下滚」处理
        return super().eventFilter(obj, event)

    def show_sequence(
        self,
        layers: list[list[Path]],
        flat_mask: list[bool] | None = None,
        fx_offsets: dict[int, tuple[int, int]] | None = None,
        canvas_align: bool = False,
        layer_scales: dict[int, float] | None = None,
    ) -> None:
        """layers[0] 为最底层；单层即普通序列，多层即同 ID 叠层合成。

        切换体验（M6）：**延迟清空 + 整体替换**——保留旧画面直到新序列
        全部解码完成，避免「先清空再逐帧生长」的闪烁感。期间标题显示解码中。

        canvas_align（M34）：固定画布对齐——窗口=原始渲染画布、普通层不平移，
        跨视图（有无武器/不同部件组合）角色位置纹丝不动。

        layer_scales（M48）：层缩放 {层下标: 系数}，轴心 = 该层原始画布中心。
        """
        self._stop_worker()
        # M44.1：先记下调用方给的参数，切换模式时可以原样重放
        # ⚠ M48：layer_scales 也要存进去，否则切「原图/自适应」会悄悄丢掉缩放
        self._last_args = (layers, flat_mask, fx_offsets, layer_scales)
        self._requested_align = canvas_align
        if not layers or all(len(layer) == 0 for layer in layers):
            self._clear_cells()
            self._title.setText("A · 序列帧网格（无帧）")
            return
        self._title.setText("A · 序列帧网格 · 解码中…")
        self._pending = []
        # M44.1：自适应模式固定用「内容裁剪」（全序列并集 bbox），不用画布对齐。
        # 原因：画布对齐时每帧都是整张渲染画布（主角常见 875×875），
        # 一屏塞 8 帧后角色只剩约 20px，几乎看不清（宝箱怪实测）。
        # 并集 bbox 下同一序列的各帧仍然互相对齐，不影响看帧间位移；
        # 「原图」模式继续尊重画布对齐开关（M34）。
        # M44.2b：胶片和自适应一样用内容裁剪（缩略图小，整张画布会让角色只剩一个点）
        effective_align = canvas_align and self.mode() == "orig"
        self._canvas_align = effective_align        # 标题文案用：实际生效的对齐方式
        self._worker = DecodeWorker(layers, flat_mask=flat_mask, fx_offsets=fx_offsets,
                                    canvas_align=effective_align, layer_scales=layer_scales)
        self._worker.frame_ready.connect(self._on_frame)
        self._worker.finished.connect(self._on_done)
        self._worker.start()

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

    def _clear_cells(self) -> None:
        # M44.2b 修复：先 hide() 再延迟销毁。
        # removeWidget 只是「不再排版」，格子还会留在原地继续画；deleteLater 要等事件循环
        # 轮到它才真正销毁。切换模式/改大小时会连着重建好几次格子，旧格子没来得及销毁，
        # 就和新格子叠在一起（实测截图：切到「自适应」后第一格出现两张图、帧号「0001」重影）。
        # 显示层面板（PartToggles.set_parts）早就是这么处理的，这里同样处理。
        for c in self._cells:
            self._flow.removeWidget(c)
            c.hide()
            c.deleteLater()
        self._cells = []

    def _on_frame(self, idx: int, img, label: str) -> None:
        # sender() 竞态防护：旧 worker 残留的 queued 信号直接忽略
        if self._worker is None or self.sender() is not self._worker:
            return
        self._pending.append((idx, img, label))

    def _on_done(self, total: int) -> None:
        if self._worker is None or self.sender() is not self._worker:
            return
        self._clear_cells()
        if not self._pending:
            self._title.setText("A · 序列帧网格（无帧）")
            return

        # 计算统一格子尺寸：取所有帧最大宽高 + 标签高度 + 内边距
        # （并集 bbox 后各帧尺寸本应一致，取 max 兼容异常情况）
        max_w = max_h = 0
        pixmaps: list[QPixmap] = []
        for _idx, img, _label in self._pending:
            pix = _img_to_pixmap(img)
            pixmaps.append(pix)
            max_w = max(max_w, pix.width())
            max_h = max(max_h, pix.height())

        # 保存解码结果，供「原图/自适应」切换重算（保留原 PIL.Image 供右键导出）
        self._loaded = [(pixmaps[i], label, idx, img) for i, (idx, img, label) in enumerate(self._pending)]
        self._max_w, self._max_h = max_w, max_h

        self._build_cells()
        pixmaps.clear()
        self._pending = []
        # M36：整条序列全透明 → 标题标注空帧占位
        all_blank = getattr(self._worker, "all_blank", False)
        blank_seg = "⚠ 空帧占位 · " if all_blank else ""
        self._title.setText(f"A · {total} 帧 · {blank_seg}{self._mode_text()}")

    def _mode_text(self) -> str:
        """标题里的对齐方式段（M34：画布对齐 / 内容裁剪）。"""
        # M44.1：模式（原图/自适应）已经由两段式按钮显示，标题里只写对齐方式，
        # 避免标题太长被按钮压住（实测截图「A · 序列帧网格（8 帧 · 自适…」）
        # M44.1：自适应模式下即使开了画布对齐，A 区也按内容裁剪（见 show_sequence），
        # 标题写「内容裁剪」，避免和顶栏「画布对齐」按钮的状态看起来矛盾
        align = "画布对齐" if self._canvas_align else "内容裁剪"
        return align

    def _build_cells(self) -> None:
        """根据当前模式（原图/自适应/胶片）构建所有 cell。"""
        self._clear_cells()
        if self.mode() != "strip":
            self._viewport.setMinimumWidth(0)
        if not self._loaded:
            return
        if self.mode() == "strip":
            self._apply_strip_layout()
        elif self._mode_btn.isChecked():
            # 自适应模式：按视口宽度算 4 列的格子尺寸，图片缩放适应
            self._apply_fit_layout()
        else:
            # 原图模式：100% 原尺寸
            cell_w = self._max_w + 2 * _FrameCell._PAD
            cell_h = self._max_h + 2 * _FrameCell._PAD + _FrameCell._LABEL_H
            cell_size = QSize(cell_w, cell_h)
            for pix, label, idx, img in self._loaded:
                cell = _FrameCell(idx)
                cell.set_image(img)
                cell.set_pixmap(pix)
                cell.set_label(label)
                cell.set_cell_size(cell_size)
                cell.clicked.connect(lambda i=idx: self.frame_clicked.emit(i))
                cell.copied.connect(self.frame_copied.emit)
                self._flow.addWidget(cell)
                self._cells.append(cell)
        self._restore_current()

    def _restore_current(self) -> None:
        """格子重建后（换资源、切模式、改大小），把当前帧的金框画回去。"""
        for c in self._cells:
            c.set_current(c._idx == self._current)

    def _apply_strip_layout(self) -> None:
        """M44.2b 胶片模式：所有帧排成一行，高度填满面板，宽度按原图比例，横向滚动。"""
        margin, PAD, LABEL_H = 8, _FrameCell._PAD, _FrameCell._LABEL_H
        # 格子高度 = 滚动区高度 - 边框 - 上下边距 - 预留给横向滚动条的 8px
        #（按滚动区本身的高度算，不按 viewport：滚动条出现/消失会改变 viewport 高度，
        #  用 viewport 算会导致「滚动条出现 → 格子变矮 → 滚动条消失 → 格子变高」来回跳）
        cell_h = self._scroll.height() - 2 - 2 * margin - 8
        if cell_h < 40:
            cell_h = STRIP_FALLBACK_H       # 面板还没显示出来：先按默认高度建，显示后 resize 会重建
        img_h = max(16, cell_h - 2 * PAD - LABEL_H)
        ratio = (self._max_w / self._max_h) if self._max_h > 0 else 1.0
        img_w = max(16, int(img_h * ratio))
        cell_w = max(img_w + 2 * PAD, 44)   # 最窄 44px：帧号标签（如 0017）要放得下
        cell_size = QSize(cell_w, cell_h)
        for pix, label, idx, img in self._loaded:
            cell = _FrameCell(idx)
            cell.set_image(img)
            cell.set_pixmap(pix)            # 存原图（右键复制用的是原图，不是缩略图）
            cell.set_label(label)
            cell.set_cell_size(cell_size)
            cell.rescale_pixmap(img_w, img_h)
            cell.clicked.connect(lambda i=idx: self.frame_clicked.emit(i))
            cell.copied.connect(self.frame_copied.emit)
            self._flow.addWidget(cell)
            self._cells.append(cell)
        # 让内容区至少有「一整排」那么宽：流式布局就不会换行，滚动区出现横向滚动条。
        # 格子间距 = 布局自己的间距 + 系统样式额外加的间距（和 FlowLayout._do_layout 的算法一致），再留点余量
        sp = self._flow._h_spacing + self._viewport.style().layoutSpacing(
            QSizePolicy.ControlType.PushButton, QSizePolicy.ControlType.PushButton,
            Qt.Orientation.Horizontal)
        n = len(self._loaded)
        self._viewport.setMinimumWidth(2 * margin + n * cell_w + max(0, n - 1) * sp + 8)

    def _apply_fit_layout(self) -> None:
        """自适应模式：根据帧数和 A 区宽高动态算行列，所有帧一屏全显，格子最大化。"""
        if not self._loaded:
            return
        N = len(self._loaded)
        margin = 8
        h_spacing = 6
        v_spacing = 6
        # 可用宽高（预留滚动条宽度，避免算出滚动后溢出导致再加滚动条的抖动）
        avail_w = self._scroll.viewport().width() - 2 * margin
        avail_h = self._scroll.viewport().height() - 2 * margin
        if avail_w < 100 or avail_h < 100:
            return

        # 原图宽高比（所有帧并集 bbox 后尺寸应一致，取 max 兜底）
        ratio = (self._max_w / self._max_h) if self._max_h > 0 else 1.0

        # 遍历可行列数，找让格子图片显示最大化的方案
        # 约束：rows = ceil(N/cols)，总高 <= avail_h，保持原图比例不变形
        best = None  # (img_w, cols, rows, img_area_w, img_area_h, cell_w, cell_h)
        for cols in range(1, N + 1):
            rows = math.ceil(N / cols)
            cell_w = (avail_w - (cols - 1) * h_spacing) / cols
            cell_h = (avail_h - (rows - 1) * v_spacing) / rows
            img_area_w = cell_w - 2 * _FrameCell._PAD
            img_area_h = cell_h - 2 * _FrameCell._PAD - _FrameCell._LABEL_H
            if img_area_w <= 0 or img_area_h <= 0:
                continue
            # 保持原图比例：取宽高约束的较小缩放
            img_w = min(img_area_w, img_area_h * ratio)
            img_h = img_w / ratio
            if best is None or img_w > best[0]:
                best = (img_w, cols, rows, img_area_w, img_area_h, cell_w, cell_h)
        if best is None:
            return
        _, cols, rows, img_area_w, img_area_h, cell_w, cell_h = best
        # 实际图片显示尺寸（保持比例，居中于格子）
        img_w = min(img_area_w, img_area_h * ratio)
        img_h = img_w / ratio
        cell_size = QSize(int(cell_w), int(cell_h))
        img_area_pw = int(img_w)
        img_area_ph = int(img_h)
        for pix, label, idx, img in self._loaded:
            cell = _FrameCell(idx)
            cell.set_image(img)
            cell.set_pixmap(pix)  # 存原图
            cell.set_label(label)
            cell.set_cell_size(cell_size)
            cell.rescale_pixmap(img_area_pw, img_area_ph)  # 按比例缩放显示
            cell.clicked.connect(lambda i=idx: self.frame_clicked.emit(i))
            cell.copied.connect(self.frame_copied.emit)
            self._flow.addWidget(cell)
            self._cells.append(cell)
        self._restore_current()

    def _on_mode_button_toggled(self, btn, checked: bool) -> None:
        """切换原图 / 自适应 / 胶片。

        互斥按钮组切换时会发两次：先「旧按钮弹起」(checked=False)，再「新按钮按下」(True)，只处理后一次。
        """
        if not checked:
            return
        self._apply_mode_ui()
        mode = self.mode()
        self.mode_changed.emit(mode)        # 主窗口据此调整胶片条/网格占多高
        # 画布对齐开着时：原图用画布对齐，自适应/胶片用内容裁剪。
        # 对齐方式变了（原图 ↔ 自适应/胶片）只重排格子不够，必须重新解码一遍；
        # 自适应 ↔ 胶片对齐方式相同，只重排格子（更快）
        if self._requested_align and self._last_args is not None:
            want_align = mode == "orig"
            if want_align != self._canvas_align:
                layers, flat_mask, fx_offsets, layer_scales = self._last_args
                self.show_sequence(layers, flat_mask, fx_offsets, canvas_align=True,
                                   layer_scales=layer_scales)
                return
        if self._loaded:
            self._build_cells()
            self._title.setText(f"A · {len(self._loaded)} 帧 · {self._mode_text()}")

    def resizeEvent(self, event) -> None:
        """面板大小变化时，自适应 / 胶片模式重算布局（胶片模式跟着高度变，自适应跟着宽高变）。"""
        super().resizeEvent(event)
        if self.mode() in ("fit", "strip") and self._loaded:
            # 用 _build_cells 而非直接排版：前者会先 _clear_cells，
            # 避免 resize 反复触发导致 cell 无限累积。
            self._build_cells()
