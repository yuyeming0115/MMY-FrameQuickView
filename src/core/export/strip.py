"""横条图写入（M45）：把一个动画的所有帧从左到右排成一张长图（一个 PNG 文件）。

用途：发给策划 / 外包一眼看完每一帧；或者当成「精灵条」交给别的软件、引擎使用。
例如 SE 方向的 idle 8 帧 → 一张 8 帧宽的长条；展示合集 → 所有动作首尾相接的一张超长条。

排列方式：
    ┌─────┐┌─────┐┌─────┐
    │ 帧1 ││ 帧2 ││ 帧3 │ …      （每格一样大，帧间距可调，默认 0 = 紧挨着）
    └─────┘└─────┘└─────┘
完整保留半透明；选了纯色背景就整张铺上（包括格子之间的空隙）。
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

from . import ExportOptions, flatten, hex_to_rgb

# PNG 理论上能存很大，但太大的图很多软件打不开：超过这个像素数就拒绝并提示
_MAX_PIXELS = 400_000_000


def write_strip(frames: list[Image.Image], out_path: Path, opts: ExportOptions) -> None:
    """frames 是 prepare_frames 处理过的 RGBA 帧（尺寸都一样）。"""
    imgs = [f.convert("RGBA") for f in (flatten(frames, opts.background) if opts.background else frames)]
    n = len(imgs)
    w, h = imgs[0].size
    gap = max(0, int(opts.gap))
    total_w = n * w + (n - 1) * gap
    if total_w * h > _MAX_PIXELS:
        raise ValueError(f"横条图太大了（{total_w}×{h} 像素）：请减少帧数、减小放大倍数，或改用 PNG 序列")
    fill = hex_to_rgb(opts.background) + (255,) if opts.background else (0, 0, 0, 0)
    sheet = Image.new("RGBA", (total_w, h), fill)
    for i, im in enumerate(imgs):
        sheet.paste(im, (i * (w + gap), 0))        # 不带蒙版的 paste = 整格原样覆盖（包括透明度）
    sheet.save(out_path, format="PNG")
