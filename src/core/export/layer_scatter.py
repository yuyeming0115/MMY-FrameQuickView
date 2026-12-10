"""按层导出散帧（M49）：每个部件一套 `{资源名}/{方向}/{动作}/{原帧号}.png`。

为什么要有这个
--------------
现有导出（`export_frames` / `run_batch`）拿到的都是 `SequenceRender` **合成之后**的帧，
也就是影子和本体已经叠成一张图。游戏要的是**分层**文件：每个部件一套散帧，
由美术自己的工具打成图集后覆盖更新。

与 PNG 序列（`png_seq.py`）的区别，三条都是硬要求：

1. **不重编号**。原帧号是「同方向内跨动作连续」的（E/idle=0001-0008、E/attack=0017-0024），
   重编号成 1..N 会让 attack 变成 0001-0008，游戏里直接错位。这里原样保留 `{stem}.png`。
2. **不裁剪、不铺背景、不加标签**。原样输出整张原始画布（透明底），位置和轴心才不变。
3. **不删文件**。`png_seq` 会 `unlink()` 匹配 `^{prefix}_(\\d+)\\.png$` 的「多余帧」，
   对原帧号是破坏性的；这里只写不删。

目录结构与源目录一致（层级顺序按模板 `hierarchy`，可能反转），规则同
`core/cleanup.py` 的 `action_disk_paths`。

本文件不依赖 Qt；进度和取消通过回调传进来，和 `batch.py` 一样。
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from PIL import Image

from ..imageops import layer_frame_image
from .batch import BatchReport


def _action_dir(base: Path, direction: str, action: str, tpl) -> Path:
    """某 (方向, 动作) 的输出目录。层级顺序按模板，规则同 cleanup.action_disk_paths。"""
    if tpl is not None and tpl.hierarchy and tpl.hierarchy[0] == "action":
        return base / action / direction
    return base / direction / action


def _frame_stem(item) -> str:
    """一帧的原始文件名主干（不含扩展名）。

    散帧是 `Path.stem`（如 "0017"）；图集帧是 `AtlasFrame.stem`（plist 里的 frame_key
    去掉扩展名，同样是 "0017"）。两者都有 stem 属性，取不到时兜底用文件名。
    """
    stem = getattr(item, "stem", None)
    if stem:
        return str(stem)
    return Path(str(item)).stem


def run_layer_scatter(parts: list, out_dir: Path, *, tpl=None,
                      scale_of: Callable[[str], float] = lambda _k: 1.0,
                      progress: Callable[[int, int, str], None] | None = None,
                      should_stop: Callable[[], bool] | None = None) -> BatchReport:
    """把每个部件的每一帧按原目录结构写成散帧 PNG。

    parts：      要导出的 PartData 列表（is_flat 的会被跳过——特效没有方向/动作层级）
    out_dir：    输出根目录（调用方保证它在扫描根之外，本函数不再校验）
    tpl：        规则模板，只用它的 hierarchy 决定目录层级顺序
    scale_of：   (资源名) → 缩放系数；1.0 = 不缩放
    progress：   (已完成, 总数, 正在做什么)
    should_stop：() → True 时在下一个动作开始前停下，已写好的文件保留

    返回 BatchReport（和批量导出同一份结构，界面可以原样复用）。
    """
    out_dir = Path(out_dir)
    rep = BatchReport(folder=out_dir)
    parts = [p for p in parts if not p.is_flat]

    # 先数一遍总数，进度条才有意义
    units: list[tuple] = []
    for p in parts:
        for d, col in p.matrix.items():
            for a in col:
                units.append((p, d, a))
    total = len(units)

    def stopped() -> bool:
        return should_stop is not None and should_stop()

    for k, (p, d, a) in enumerate(units):
        if stopped():
            rep.cancelled = True
            return rep
        label = f"{p.name} · {d} · {a}"
        if progress is not None:
            progress(k, total, label)

        ad = p.action_data(d, a)
        if ad is None or not ad.frames:
            rep.skipped.append((label, "没有帧"))
            continue

        scale = scale_of(p.name)
        target = _action_dir(out_dir / p.name, d, a, tpl)
        try:
            target.mkdir(parents=True, exist_ok=True)
            n = 0
            for item in ad.frames:
                if stopped():
                    rep.cancelled = True
                    return rep
                img = layer_frame_image(item, scale)
                # 强制 .png：源帧可能是 .webp，但下游打图集按 .png 认
                img.save(target / f"{_frame_stem(item)}.png", format="PNG")
                n += 1
            rep.ok.append((label, target, {"frames": n}))
        except Exception as e:                       # 单个动作失败不影响其它动作
            rep.failed.append((label, f"{type(e).__name__}: {e}"))

    if progress is not None:
        progress(total, total, "完成")
    return rep
