"""批量导出（M45 阶段 C）：整个角色 / 当前方向全部动作 / 展示合集。

和阶段 B 的「导出当前动画」用的是同一条流水线，只是外面套了一层循环：
    plan_combos()   列出这个角色有哪些「方向×动作」
    run_batch()     逐个：叠层(compose) → 渲染(render) → 写文件(export_frames)，并汇总成报告

本文件不依赖 Qt。进度通过回调函数 progress 汇报、「要不要中途停止」通过 should_stop 传进来，
界面线程（ExportWorker）把 Qt 的信号和这两个函数接上即可。
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PIL import Image

from .. import compose
from ..render import SequenceRender
from . import FORMATS, ExportOptions, content_bbox, export_frames, safe_name, with_ext
from .label import action_label, direction_label
from .naming import dirs_stem, item_stem, showcase_stem


# =====================================================================
# 导出计划：这个角色有哪些方向×动作
# =====================================================================
def _ordered(values: set, order: list) -> list:
    """按模板里的顺序排；模板里没有的排在后面（按字母序）。"""
    known = [v for v in order if v in values]
    rest = sorted(v for v in values if v not in order)
    return known + rest


def target_parts(target, look: "compose.LookConfig", ctx: "compose.ComposeContext") -> list:
    """这个对象预览时实际会用到的部件：显示部件（含形象组合 M37）+ 穿戴的时装/头发/武器（M38/M42）。

    和预览用的是同一批（见 compose.display_parts / dressed_look_parts），所以导出的组合
    和界面上方向/动作按钮里能点的组合一致。
    """
    if not hasattr(target, "parts"):                 # 单个部件
        return [target]
    display = compose.display_parts(target, ctx)
    return display + compose.dressed_look_parts(target, display, look, ctx)


def plan_combos(target, look: "compose.LookConfig", ctx: "compose.ComposeContext",
                direction: str | None = None) -> list[tuple[str, str]]:
    """列出要导出的 (方向, 动作)，按模板顺序排列（先方向后动作）。

    direction 不为空时只列这个方向（「当前方向全部动作」「展示合集」用）。
    """
    parts = target_parts(target, look, ctx)
    # 扁平特效没有真正的方向/动作（用的是虚拟方向「特效」）。角色带普通部件时，
    # 特效跟着角色叠在每个方向动作上，不单独算一个组合；纯特效资源才用它自己的。
    normal = [p for p in parts if not p.is_flat]
    combos: set[tuple[str, str]] = set()
    for p in (normal or parts):
        for d, col in p.matrix.items():
            for a in col:
                combos.add((d, a))
    if direction:
        combos = {c for c in combos if c[0] == direction}
    tpl = ctx.tpl
    dirs = _ordered({d for d, _ in combos}, tpl.directions if tpl else [])
    acts = _ordered({a for _, a in combos}, tpl.actions if tpl else [])
    return [(d, a) for d in dirs for a in acts if (d, a) in combos]


# =====================================================================
# 输出路径
# =====================================================================
def item_path(out_dir: Path, name: str, direction: str, action: str, ext: str, tag: str = "",
              flat: bool = False, multi_dir: bool = False) -> Path:
    """单个动画的输出路径（旧版规范：中文名-ID-中文动作[-方向]）。

    name 是资源名（中文名-ID，见 naming.py）。多方向并存时文件名追加方向，单方向不写方向。
    flat=True（批量导出多个角色用）：所有文件放在输出目录里；flat=False：放进「资源名」文件夹。
    """
    stem = item_stem(name, action, direction, multi_dir, tag)
    if flat:
        return with_ext(Path(out_dir) / safe_name(stem), ext)
    return with_ext(Path(out_dir) / safe_name(name) / safe_name(stem), ext)


def showcase_path(out_dir: Path, name: str, direction: str, ext: str, tag: str = "",
                  flat: bool = False, multi_dir: bool = False) -> Path:
    """展示合集的输出路径：资源名-展示[-方向]"""
    stem = showcase_stem(name, direction, multi_dir, tag)
    if flat:
        return with_ext(Path(out_dir) / safe_name(stem), ext)
    return with_ext(Path(out_dir) / safe_name(name) / safe_name(stem), ext)


def planned_paths(items: list[tuple[str, str]], out_dir: Path, name: str, ext: str,
                  showcase: bool, tag: str = "", flat: bool = False,
                  multi_dir: bool | None = None) -> list[Path]:
    """这次会写出哪些文件（导出前检查「已存在」用）。"""
    if multi_dir is None:
        multi_dir = len({d for d, _ in items}) > 1
    if showcase:
        return [showcase_path(out_dir, name, items[0][0], ext, tag, flat, multi_dir)] if items else []
    return [item_path(out_dir, name, d, a, ext, tag, flat, multi_dir) for d, a in items]


# =====================================================================
# 导出报告
# =====================================================================
@dataclass
class BatchReport:
    ok: list = field(default_factory=list)          # [(名称, 文件路径, 导出信息)]
    skipped: list = field(default_factory=list)     # [(名称, 原因)]  例：("SE · dead", "空帧（图片全透明，是占位图）")
    failed: list = field(default_factory=list)      # [(名称, 错误说明)]
    notes: list = field(default_factory=list)      # [(名称, 说明)]  不是错误，只是提醒（如「这个动作只有 NW、SE 两个方向」）
    cancelled: bool = False                         # 用户中途点了取消
    folder: Path | None = None                      # 输出到哪个文件夹（完成后「打开文件夹」用）

    def summary(self) -> str:
        """一句话汇总，如「成功 4 个，跳过 1 个，失败 0 个」。"""
        s = f"成功 {len(self.ok)} 个，跳过 {len(self.skipped)} 个，失败 {len(self.failed)} 个"
        return s + "（已取消）" if self.cancelled else s

    def details(self) -> str:
        """跳过和失败的明细，一行一条。"""
        lines = [f"跳过 {name}：{why}" for name, why in self.skipped]
        lines += [f"失败 {name}：{why}" for name, why in self.failed]
        lines += [f"提示 {name}：{why}" for name, why in self.notes]
        return "\n".join(lines)


# =====================================================================
# 逐个导出
# =====================================================================
def _render(stack: "compose.LayerStack", canvas_align: bool,
            should_stop: Callable[[], bool] | None) -> list[Image.Image]:
    """把一个叠层配方渲染成一串帧（和预览同一份代码：core/render.py）。"""
    job = SequenceRender(stack.layers, flat_mask=stack.flat_mask, fx_offsets=stack.fx_offsets,
                         layer_scales=stack.layer_scales, canvas_align=canvas_align)
    return [img for _i, img, _label in job.frames(should_stop)]


def _unify_size(frames: list[Image.Image]) -> list[Image.Image]:
    """各帧尺寸不一致时，贴到同一张最大的透明画布上（左上角对齐）。

    画布对齐模式下，各帧内容本来就在原始画布坐标里，左上角对齐 = 位置不变。
    展示合集把不同动作的帧串在一起时可能用到（同一角色各动作画布通常一样，这是保险）。
    """
    w = max(f.width for f in frames)
    h = max(f.height for f in frames)
    if all(f.size == (w, h) for f in frames):
        return frames
    out = []
    for f in frames:
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        canvas.alpha_composite(f.convert("RGBA"))
        out.append(canvas)
    return out


def _frames_for(target, direction: str, action: str, look, ctx, canvas_align: bool,
                should_stop) -> tuple[list[Image.Image] | None, str]:
    """渲染一个方向×动作。返回 (帧列表, 跳过原因)；能导出时原因为空，不能导出时帧列表为 None。"""
    stack = compose.build_stack(target, direction, action, look, ctx)
    if max((len(layer) for layer in stack.layers), default=0) == 0:
        return None, "没有帧"
    frames = _render(stack, canvas_align, should_stop)
    if not frames:
        return None, "没有帧"
    if content_bbox(frames) is None:
        return None, "空帧（图片全透明，是占位图）"
    return frames, ""


def run_batch(target, items: list[tuple[str, str]], look: "compose.LookConfig",
              ctx: "compose.ComposeContext", opts: ExportOptions, out_dir: Path, name: str,
              canvas_align: bool = True, showcase: bool = False, showcase_labels: bool = False,
              labels: bool = False, flat: bool = False, skip_existing: bool = False,
              multi_dir: bool | None = None,
              progress: Callable[[int, int, str], None] | None = None,
              should_stop: Callable[[], bool] | None = None) -> BatchReport:
    """按 items 逐个导出。

    items：要导出的 [(方向, 动作)]（来自 plan_combos）
    showcase：True = 把 items 的所有动作首尾相接合成**一个**文件（items 必须同一个方向）
    labels：给每个动画标出动作名（位置、语言看 opts.label_pos / label_lang）。
        动画格式（GIF 等）整段每一帧都标；横条图只标每一段的第一格。
    showcase_labels：旧参数，和 labels 效果一样（保留是为了兼容老调用）
    flat：文件平铺在输出目录里、文件名带资源名（批量导出多个角色用），而不是放进「资源名」文件夹
    skip_existing：目标文件已经存在就跳过（记进报告「已存在，已跳过」），不重新渲染——用于中断后接着做
    progress(已完成数, 总数, 正在处理的名称)：每开始处理一项调用一次
    should_stop()：返回 True 就在下一项开始前停下（已写好的文件保留）
    单项失败不影响后面的：错误记进报告，继续导下一个。
    """
    rep = BatchReport(folder=Path(out_dir) if flat else Path(out_dir) / safe_name(name))
    total = len(items)
    if multi_dir is None:
        multi_dir = len({d for d, _ in items}) > 1
    want_labels = labels or showcase_labels

    def report_progress(done: int, label: str) -> None:
        if progress is not None:
            progress(done, total, label)

    # 批量：同一角色所有动作（含叠层后的坐骑）共用同一个裁剪框 → 导出的 GIF 尺寸统一、
    # 角色在各动作之间位置不跳（旧版导出规范）。只裁剪模式需要；只渲染一遍求并集，再导出。
    if opts.crop_padding is not None and not showcase and len(items) > 1:
        boxes: list[tuple[int, int, int, int]] = []
        for d, a in items:
            if should_stop is not None and should_stop():
                rep.cancelled = True
                return rep
            try:
                frames, _why = _frames_for(target, d, a, look, ctx, canvas_align, should_stop)
            except Exception:
                continue
            if frames is None:
                continue
            b = content_bbox(frames)
            if b is not None:
                boxes.append(b)
        if boxes:
            opts = dataclasses.replace(opts, shared_bbox=(
                min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes)))

    # ---------------- 展示合集：所有动作串成一个文件 ----------------
    if showcase:
        sc_path = showcase_path(out_dir, name, items[0][0], opts.ext, opts.tag, flat, multi_dir) if items else None
        if skip_existing and sc_path is not None and sc_path.exists():
            rep.skipped.append((f"{items[0][0]} · 展示合集", "已存在，已跳过"))
            report_progress(total, "已跳过")
            return rep
        all_frames: list[Image.Image] = []
        all_labels: list[str] = []                       # 和 all_frames 一一对应：这一帧属于哪个动作
        for k, (d, a) in enumerate(items):
            if should_stop is not None and should_stop():
                rep.cancelled = True
                return rep
            label = f"{d} · {a}"
            report_progress(k, label)
            try:
                frames, why = _frames_for(target, d, a, look, ctx, canvas_align, should_stop)
            except Exception as e:                       # 某个动作出错：记下来，其余动作继续
                rep.failed.append((label, f"{type(e).__name__}: {e}"))
                continue
            if should_stop is not None and should_stop():
                rep.cancelled = True                     # 渲染到一半被取消：这一项的帧不完整，丢弃
                return rep
            if frames is None:
                rep.skipped.append((label, why))
            else:
                all_frames.extend(frames)
                text = action_label(a, opts.label_lang)
                # 横条图：只在每一段的第一格标；动画：整段每一帧都标（一直看得到是哪个动作）
                all_labels.extend(([text] + [""] * (len(frames) - 1)) if opts.fmt == "strip"
                                  else [text] * len(frames))
        if should_stop is not None and should_stop():
            rep.cancelled = True
            return rep
        if all_frames:
            path = sc_path
            label = f"{items[0][0]} · 展示合集"
            report_progress(total, label)
            try:
                # prepare_frames 对全部帧算一个内容并集 → 整个合集里角色位置不跳
                sc_opts = dataclasses.replace(opts, frame_labels=all_labels) if want_labels else opts
                info = export_frames(_unify_size(all_frames), path, sc_opts)
                rep.ok.append((label, path, info))
            except Exception as e:
                rep.failed.append((label, f"{type(e).__name__}: {e}"))
        return rep

    # ---------------- 一个动作一个文件 ----------------
    for k, (d, a) in enumerate(items):
        if should_stop is not None and should_stop():
            rep.cancelled = True
            return rep
        label = f"{d} · {a}"
        report_progress(k, label)
        path = item_path(out_dir, name, d, a, opts.ext, opts.tag, flat, multi_dir)
        if skip_existing and path.exists():              # 接着上次继续：已经导出过的不再重做
            rep.skipped.append((label, "已存在，已跳过"))
            continue
        try:
            frames, why = _frames_for(target, d, a, look, ctx, canvas_align, should_stop)
            if should_stop is not None and should_stop():
                rep.cancelled = True                     # 渲染到一半被取消：不写半截文件
                return rep
            if frames is None:
                rep.skipped.append((label, why))
                continue
            item_opts = (dataclasses.replace(opts, label_text=action_label(a, opts.label_lang))
                         if want_labels else opts)
            info = export_frames(frames, path, item_opts)
            rep.ok.append((label, path, info))
        except Exception as e:                           # 单项失败不拖累后面的
            rep.failed.append((label, f"{type(e).__name__}: {e}"))
    if should_stop is not None and should_stop():
        rep.cancelled = True
    report_progress(total, "完成")
    return rep


# =====================================================================
# 横条图的另一种排法：同一帧的各个方向拼成一张
# =====================================================================
def plan_dirs_groups(items: list[tuple[str, str]]) -> list[tuple[str, list[str]]]:
    """把 (方向, 动作) 列表按动作归组：[(动作, [方向…])…]，保持 items 里第一次出现的顺序。

    每一组导出成一张图（这个动作的各方向，同一帧，从左到右）。
    """
    order: list[str] = []
    by_action: dict[str, list[str]] = {}
    for d, a in items:
        if a not in by_action:
            by_action[a] = []
            order.append(a)
        if d not in by_action[a]:
            by_action[a].append(d)
    return [(a, by_action[a]) for a in order]


def dirs_path(out_dir: Path, name: str, action: str, frame_no: int, ext: str, flat: bool = False) -> Path:
    """「各方向拼一张」的输出路径（旧版规范：资源名-中文动作-全向-帧N）。"""
    stem = dirs_stem(name, action, frame_no)
    if flat:
        return with_ext(Path(out_dir) / safe_name(stem), ext)
    return with_ext(Path(out_dir) / safe_name(name) / safe_name(stem), ext)


def planned_dirs_paths(items: list[tuple[str, str]], out_dir: Path, name: str, ext: str,
                       frame_no: int, flat: bool = False) -> list[Path]:
    """这次会写出哪些文件（导出前检查「已存在」用）。"""
    return [dirs_path(out_dir, name, a, frame_no, ext, flat) for a, _ in plan_dirs_groups(items)]


def _frame_at(target, direction: str, action: str, frame_index: int, look, ctx, canvas_align: bool,
              should_stop) -> tuple[Image.Image | None, str]:
    """渲染一个方向×动作的第 frame_index 帧（从 0 开始）。返回 (图, 失败原因)；取到图时原因为空。

    只渲染到要的那一帧就停（frames() 是逐帧产出的），不会把整个动画都合成一遍。
    """
    stack = compose.build_stack(target, direction, action, look, ctx)
    if max((len(layer) for layer in stack.layers), default=0) == 0:
        return None, "没有帧"
    job = SequenceRender(stack.layers, flat_mask=stack.flat_mask, fx_offsets=stack.fx_offsets,
                         layer_scales=stack.layer_scales, canvas_align=canvas_align)
    if job.total <= 0:
        return None, "没有可用的帧文件"
    if frame_index >= job.total:
        return None, f"只有 {job.total} 帧，没有第 {frame_index + 1} 帧"
    for i, img, _label in job.frames(should_stop):
        if i == frame_index:
            return img, ""
    return None, "已取消"


def run_dirs_strips(target, items: list[tuple[str, str]], look: "compose.LookConfig",
                    ctx: "compose.ComposeContext", opts: ExportOptions, out_dir: Path, name: str,
                    canvas_align: bool = True, labels: bool = False, flat: bool = False,
                    skip_existing: bool = False,
                    progress: Callable[[int, int, str], None] | None = None,
                    should_stop: Callable[[], bool] | None = None) -> BatchReport:
    """「各方向拼一张」批量导出：每个动作一张图，里面是这个动作各方向的同一帧（第 opts.dirs_frame + 1 帧）。

    items：要导出的 [(方向, 动作)]（同 run_batch）；按动作归组，每组出一张图，方向按 items 里的顺序（模板顺序）。
    labels：每一格标出方向名（位置、字号、语言看 opts）。
    某个方向没有这一帧 / 没有这个动作：那一格不放，记进报告的「跳过」，其余方向照常拼。
    取消：已经写好的图保留，不留半截文件（和 run_batch 一样）。
    flat / skip_existing：同 run_batch。
    """
    rep = BatchReport(folder=Path(out_dir) if flat else Path(out_dir) / safe_name(name))
    groups = plan_dirs_groups(items)
    total = len(groups)
    frame_no = max(0, int(opts.dirs_frame)) + 1

    def stopped() -> bool:
        return should_stop is not None and should_stop()

    for k, (action, dirs) in enumerate(groups):
        if stopped():
            rep.cancelled = True
            return rep
        label = f"{action} · 全向 · 帧{frame_no}"
        if progress is not None:
            progress(k, total, label)
        path = dirs_path(out_dir, name, action, frame_no, FORMATS["strip"], flat)
        if skip_existing and path.exists():              # 接着上次继续
            rep.skipped.append((label, "已存在，已跳过"))
            continue
        try:
            cells: list[Image.Image] = []
            names: list[str] = []
            for d in dirs:
                img, why = _frame_at(target, d, action, frame_no - 1, look, ctx, canvas_align, should_stop)
                if stopped():
                    rep.cancelled = True                 # 渲染到一半被取消：这一张不写
                    return rep
                if img is None:
                    rep.skipped.append((f"{d} · {action}", why))
                    continue
                cells.append(img)
                names.append(d)
            if not cells:
                rep.skipped.append((label, "没有一个方向有这一帧"))
                continue
            if content_bbox(cells) is None:
                rep.skipped.append((label, "空帧（图片全透明，是占位图）"))
                continue
            o = dataclasses.replace(
                opts, fmt="strip", strip_mode="dirs",
                frame_labels=[direction_label(d, opts.label_lang) for d in names] if labels else None)
            info = export_frames(_unify_size(cells), path, o)
            rep.ok.append((label, path, info))
            # 这个动作只有部分方向有图（资源本身没做，比如 attack / skill 只有 NW、SE）：
            # 图是对的、只是比别的动作短，写进报告让人知道原因，不用对着图猜
            all_dirs = list(dict.fromkeys(d for d, _a in items))
            lost = [x for x in all_dirs if x not in names]
            if lost:
                rep.notes.append((label, f"只有 {'、'.join(names)} 方向有这个动作，没有 {'、'.join(lost)}（资源里就没有这些图）"))
        except Exception as e:                           # 单张失败不拖累后面的
            rep.failed.append((label, f"{type(e).__name__}: {e}"))
    if progress is not None:
        progress(total, total, "完成")
    return rep
