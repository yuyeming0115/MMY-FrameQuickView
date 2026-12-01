"""PNG 序列写入（M45 阶段 C 补充）：每一帧一张 PNG，放进一个文件夹。

用途：给后期软件 / 游戏引擎二次加工——等于把「叠好的层」拍平成一张张图，
完整保留半透明（影子、发光边缘），任何软件都能打开。

输出结构（out_dir 就是「方向_动作」这个文件夹本身，不带扩展名）：
    SE_idle/
        SE_idle_0001.png
        SE_idle_0002.png
        ...
文件名带文件夹名当前缀：把图拖进别的软件时一眼看得出是哪个动画。
"""
from __future__ import annotations

import re
from pathlib import Path

from PIL import Image

from . import ExportOptions, flatten


def write_png_seq(frames: list[Image.Image], out_dir: Path, opts: ExportOptions) -> None:
    """frames 是 prepare_frames 处理过的 RGBA 帧（尺寸都一样）。

    背景：选了纯色就铺上去（输出不透明）；选「透明」就保留原样的半透明。
    重复导出到同一个文件夹时：先把新的写好，再删掉「上一次比这次多出来的帧」，
    只删本模块命名规则（前缀_数字.png）的文件，文件夹里别的东西不动。
    """
    imgs = [f.convert("RGBA") for f in flatten(frames, opts.background)] if opts.background else frames
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = out_dir.name
    width = max(4, len(str(len(imgs))))                  # 至少 4 位（0001），帧数特别多时自动加宽
    for i, im in enumerate(imgs, 1):
        im.save(out_dir / f"{prefix}_{i:0{width}d}.png", format="PNG")
    stale = re.compile(rf"^{re.escape(prefix)}_(\d+)\.png$")
    for f in out_dir.iterdir():
        m = stale.match(f.name)
        if m and f.is_file() and int(m.group(1)) > len(imgs):
            f.unlink()
