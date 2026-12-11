"""后台解码 worker（grid_view / anim_view 共用）。

QPixmap 不可跨线程创建，因此 worker 只返回 PIL.Image，由主线程转 QPixmap。

M45 阶段 A-1：渲染算法已搬到 core/render.py（不依赖 Qt，导出 GIF 等功能也能直接用）。
这里只剩「在后台线程里调用它，把每一帧通过信号发给界面」。
对外接口（构造参数、frame_ready / finished 信号、all_blank 属性）完全没变，
grid_view / anim_view / 测试都不用改。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Signal

from ..core import framecache
from ..core.render import SequenceRender


class DecodeWorker(QThread):
    """把多层帧序列解码为 PIL.Image 列表。"""

    frame_ready = Signal(int, object, str)  # idx, PIL.Image, label
    finished = Signal(int)                  # total
    # 线程真正结束（run() 已返回）。自定义的 finished 在 run() 末尾就发，早于线程退出，
    # 所以需要「线程确实停了」的场合（回收旧 worker）用这个，它转发 QThread.finished。
    thread_done = Signal()

    def __init__(
        self,
        layers: list[list[Path]],
        labels: list[str] | None = None,
        flat_mask: list[bool] | None = None,
        fx_offsets: dict[int, tuple[int, int]] | None = None,
        canvas_align: bool = False,
        layer_scales: dict[int, float] | None = None,
    ):
        super().__init__()
        self._layers = layers
        self._labels = labels
        self._flat_mask = flat_mask
        self._fx_offsets = fx_offsets
        self._canvas_align = canvas_align   # M34：固定画布对齐模式
        self._layer_scales = layer_scales or {}   # M48：层缩放
        # M36：全部帧均无有效像素（全透明占位图）时为 True，供视图层显示空帧提示
        self.all_blank = False
        # QThread.finished 被上面的同名自定义信号遮蔽了，实例属性上取不到；
        # 用描述符 __get__ 从类上绑定回实例，才能连到「线程真正结束」那个信号
        QThread.finished.__get__(self, type(self)).connect(self.thread_done)

    def run(self) -> None:
        # ---- M47：先查缓存 ----
        # A/B 两区加载同一条序列时，第二个 worker 直接命中，不必再解码一遍；
        # 来回切同一动作、反复微调特效偏移同理。
        # 自定义 labels 不进缓存键（没有调用方传，且它只影响帧号标签不影响画面）。
        use_cache = self._labels is None
        key = (framecache.make_key(self._layers, self._flat_mask,
                                   self._fx_offsets, self._canvas_align,
                                   self._layer_scales)
               if use_cache else None)
        if key is not None:
            hit = framecache.get(key)
            if hit is not None:
                frames, self.all_blank = hit
                for i, img, label in frames:
                    if self.isInterruptionRequested():
                        return
                    self.frame_ready.emit(i, img, label)
                self.finished.emit(len(frames))
                return

        # 第一步：预计算（打开所有帧文件、算对齐）——在后台线程里做，不卡界面
        # should_stop 也传给预计算：切换资源时旧任务能立刻收手，不必跑完整批解码
        job = SequenceRender(self._layers, self._labels, self._flat_mask,
                             self._fx_offsets, self._canvas_align,
                             self._layer_scales,
                             should_stop=self.isInterruptionRequested)
        # 第二步：逐帧合成，每合成一帧就发给界面
        # should_stop：别处调用 requestInterruption() 时可以提前结束
        collected: list = []
        n = 0
        for i, img, label in job.frames(should_stop=self.isInterruptionRequested):
            self.frame_ready.emit(i, img, label)
            collected.append((i, img, label))
            n += 1
        # all_blank 在逐帧合成时累计，必须等 frames() 跑完再取
        self.all_blank = job.all_blank
        # 只缓存完整跑完的序列：被中断的残缺序列不能给下一次用
        if key is not None and n == job.total and not self.isInterruptionRequested():
            framecache.put(key, collected, self.all_blank)
        self.finished.emit(n)
