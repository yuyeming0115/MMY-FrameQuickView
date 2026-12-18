"""导出后台线程（M45 阶段 B）。

导出要渲染几十帧大图再编码成 GIF，放在主线程会卡住界面，所以放到后台线程里做。
这里只负责「在后台调 core 的三步流水线，把结果用信号告诉界面」，算法都在 core 里。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Signal

from ..core.compose import ComposeContext, LayerStack, LookConfig
from ..core.export import ExportOptions, export_frames
from ..core.export.batch import run_batch, run_dirs_strips
from ..core.export.layer_scatter import run_layer_scatter
from ..core.export.multi import MultiTarget, run_multi
from ..core.render import SequenceRender


class ExportWorker(QThread):
    done = Signal(str, dict)     # (导出文件路径, 导出信息：帧数/尺寸/每帧毫秒/实际帧率)
    failed = Signal(str)         # 失败原因（给人看的一句话）

    def __init__(self, stack: LayerStack, opts: ExportOptions, out_path: Path,
                 canvas_align: bool, parent=None):
        super().__init__(parent)
        self._stack = stack
        self._opts = opts
        self._out_path = Path(out_path)
        self._canvas_align = canvas_align

    def run(self) -> None:
        try:
            # ② 渲染：和预览走同一份代码（core/render.py）
            job = SequenceRender(self._stack.layers, flat_mask=self._stack.flat_mask,
                                 fx_offsets=self._stack.fx_offsets,
                                 layer_scales=self._stack.layer_scales,
                                 canvas_align=self._canvas_align)
            frames = [img for _i, img, _label in
                      job.frames(should_stop=self.isInterruptionRequested)]
            if self.isInterruptionRequested():
                return                                   # 窗口关闭等原因中途取消：什么都不写
            # ③ 写文件：裁剪 / 放大 / 背景 / 编码
            info = export_frames(frames, self._out_path, self._opts)
            self.done.emit(str(self._out_path), info)
        except ValueError as e:                          # 已知情况（如全是空帧）：直接显示原因
            self.failed.emit(str(e))
        except OSError as e:                             # 磁盘相关：没权限、路径太长、被占用…
            self.failed.emit(f"写文件失败：{e}")
        except Exception as e:                           # 其他意外：带上类型名，方便排查
            self.failed.emit(f"{type(e).__name__}: {e}")


class BatchExportWorker(QThread):
    """批量导出（M45 阶段 C）：整个角色 / 当前方向全部动作 / 展示合集。

    真正的循环在 core/export/batch.py 的 run_batch 里（不依赖 Qt）；
    这里只把「进度」和「要不要停」两个回调接到 Qt 信号 / QThread 上。
    """
    progress = Signal(int, int, str)     # (已完成, 总数, 正在处理的名称) —— 给进度条用
    report_ready = Signal(object)        # 导出结束（含用户中途取消）：BatchReport
    failed = Signal(str)                 # 没跑起来就出错了（正常的单项失败记在报告里，不走这里）

    def __init__(self, target, items: list, look: LookConfig, ctx: ComposeContext,
                 opts: ExportOptions, out_dir: Path, name: str, canvas_align: bool,
                 showcase: bool, parent=None, showcase_labels: bool = False, labels: bool = False,
                 dirs_frame: int | None = None, multi_dir: bool | None = None):
        super().__init__(parent)
        self._args = dict(target=target, items=items, look=look, ctx=ctx, opts=opts,
                          out_dir=Path(out_dir), name=name, canvas_align=canvas_align,
                          showcase=showcase, showcase_labels=showcase_labels, labels=labels,
                          multi_dir=multi_dir)
        # 不是 None = 「各方向拼一张」模式（横条图的另一种排法），帧号放在 opts.dirs_frame 里
        self._dirs_frame = dirs_frame

    def run(self) -> None:
        try:
            report_progress = lambda done, total, label: self.progress.emit(done, total, label)
            if self._dirs_frame is not None:
                a = self._args
                report = run_dirs_strips(
                    a["target"], a["items"], a["look"], a["ctx"], a["opts"], a["out_dir"], a["name"],
                    canvas_align=a["canvas_align"], labels=a["labels"] or a["showcase_labels"],
                    progress=report_progress, should_stop=self.isInterruptionRequested)
            else:
                report = run_batch(
                    **self._args,
                    progress=report_progress,
                    should_stop=self.isInterruptionRequested,   # 点了「取消」或关窗时，在下一项开始前停下
                )
            self.report_ready.emit(report)
        except Exception as e:
            self.failed.emit(f"{type(e).__name__}: {e}")


class LayerScatterWorker(QThread):
    """按层导出散帧（M49）：每个部件一套 `{资源名}/{方向}/{动作}/{原帧号}.png`。

    循环在 core/export/layer_scatter.py 的 run_layer_scatter 里（不依赖 Qt）。
    信号和 BatchExportWorker 完全一样，所以主窗口的进度条 / 完成报告可以直接复用。
    """
    progress = Signal(int, int, str)     # (已完成, 总数, 正在处理的名称)
    report_ready = Signal(object)        # 导出结束（含用户中途取消）：BatchReport
    failed = Signal(str)                 # 没跑起来就出错了

    def __init__(self, parts: list, out_dir: Path, tpl, scales: dict, parent=None):
        super().__init__(parent)
        self._parts = parts
        self._out_dir = Path(out_dir)
        self._tpl = tpl
        # 缩放比例在主线程预读好：后台线程不能读 QSettings
        self._scales = dict(scales)

    def run(self) -> None:
        try:
            report = run_layer_scatter(
                self._parts, self._out_dir, tpl=self._tpl,
                scale_of=lambda k: self._scales.get(k, 1.0),
                progress=lambda done, total, label: self.progress.emit(done, total, label),
                should_stop=self.isInterruptionRequested)
            self.report_ready.emit(report)
        except Exception as e:
            self.failed.emit(f"{type(e).__name__}: {e}")


class MultiExportWorker(QThread):
    """批量导出多个角色（M46）：循环在 core/export/multi.py 的 run_multi 里（不依赖 Qt），
    这里只把「进度」和「要不要停」两个回调接到 Qt 信号 / QThread 上。信号和 BatchExportWorker 完全一样，
    所以主窗口的进度条 / 完成报告可以直接复用。
    """
    progress = Signal(int, int, str)     # (已完成, 总数, 正在处理的名称)
    report_ready = Signal(object)        # 导出结束（含用户中途取消）：BatchReport
    failed = Signal(str)                 # 没跑起来就出错了（单个角色 / 单个文件的失败记在报告里，不走这里）

    def __init__(self, targets: list[MultiTarget], ctx: ComposeContext, opts: ExportOptions,
                 out_dir: Path, parent=None, **kwargs):
        """kwargs 原样交给 run_multi：scope / dirs / actions / flat / short / skip_existing / canvas_align / labels"""
        super().__init__(parent)
        self._args = dict(targets=targets, ctx=ctx, opts=opts, out_dir=Path(out_dir), **kwargs)

    def run(self) -> None:
        try:
            report = run_multi(
                **self._args,
                progress=lambda done, total, label: self.progress.emit(done, total, label),
                should_stop=self.isInterruptionRequested,       # 点了「取消」或关窗时，在下一步开始前停下
            )
            self.report_ready.emit(report)
        except Exception as e:
            self.failed.emit(f"{type(e).__name__}: {e}")
