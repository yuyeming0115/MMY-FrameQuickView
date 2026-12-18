# -*- coding: utf-8 -*-
"""M52：导出骑乘动作自动叠默认坐骑 + 同一角色所有动作共用裁剪框（尺寸统一）。

验证：
  1. compose.build_stack：主角 ride_idle/ride_run 自动叠默认坐骑（开明兽类第一个坐骑组），
     普通动作不叠；坐骑自己不会再叠坐骑；层序 ride_back 在下、ride_front 在上。
  2. 批量导出（run_batch）：同一角色多个动作按同一个内容并集裁剪框导出，
     所有 GIF 尺寸一致、角色位置不跳；裁剪框包含坐骑范围。

运行：python tests/test_m52_export_mount_uniform.py
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw

from src.core import compose
from src.core.export import ExportOptions
from src.core.export.batch import run_batch
from src.core.scanner import scan_root
from src.core.template import load_templates


CANVAS = (220, 160)


def mk_frames(folder: Path, box, color, n: int = 2) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for k in range(n):
        img = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
        ImageDraw.Draw(img).rectangle(box, fill=color)
        img.save(folder / f"{k + 1:04d}.png")


def main():
    tpl = load_templates()[0]
    tmp = Path(tempfile.mkdtemp(prefix="m52_"))
    out = Path(tempfile.mkdtemp(prefix="m52_out_"))
    try:
        # 主角：身体（idle / ride_idle / ride_run）；不同动作内容位置不同
        mk_frames(tmp / "501001_body" / "SE" / "idle", [10, 40, 30, 70], (200, 80, 60, 255))
        mk_frames(tmp / "501001_body" / "SE" / "ride_idle", [80, 40, 100, 70], (200, 80, 60, 255))
        mk_frames(tmp / "501001_body" / "SE" / "ride_run", [80, 40, 100, 70], (200, 80, 60, 255))
        # 坐骑：ride_back 在角色后面、ride_front 在角色前面
        mk_frames(tmp / "503099_ride_back" / "SE" / "ride_idle", [150, 40, 170, 70], (80, 160, 200, 255))
        mk_frames(tmp / "503099_ride_back" / "SE" / "ride_run", [150, 40, 170, 70], (80, 160, 200, 255))
        mk_frames(tmp / "503099_ride_front" / "SE" / "ride_idle", [155, 50, 165, 60], (220, 200, 90, 255))
        mk_frames(tmp / "503099_ride_front" / "SE" / "ride_run", [155, 50, 165, 60], (220, 200, 90, 255))

        r = scan_root(tmp, tpl)
        hero = next(g for g in r.groups if g.res_id == "501001")
        mount = next(g for g in r.groups if g.res_id == "503099")
        ctx = compose.ComposeContext(groups=r.groups, tpl=tpl)
        look = compose.LookConfig()

        # ---------------- 1. 骑乘动作自动叠坐骑 ----------------
        print("== 1. 骑乘动作自动叠坐骑 ==")
        st_idle = compose.build_stack(hero, "SE", "idle", look, ctx)
        assert st_idle.part_keys == ["body"], st_idle.part_keys
        st_ride = compose.build_stack(hero, "SE", "ride_idle", look, ctx)
        keys = st_ride.part_keys
        assert "503099_ride_back" in keys and "503099_ride_front" in keys and "body" in keys, keys
        assert keys.index("503099_ride_back") < keys.index("body") < keys.index("503099_ride_front"), keys
        st_mount = compose.build_stack(mount, "SE", "ride_idle", look, ctx)
        assert st_mount.part_keys == ["ride_back", "ride_front"], st_mount.part_keys
        print(f"  ✓ 普通动作 {st_idle.part_keys}；骑乘动作 {keys}；坐骑自己不再叠")

        # ---------------- 2. 同一角色尺寸统一 ----------------
        print("== 2. 统一裁剪尺寸 ==")
        items = [("SE", "idle"), ("SE", "ride_idle")]
        rep = run_batch(hero, items, look, ctx, ExportOptions(fmt="gif", crop_padding=2), out, "英雄-501001")
        assert (len(rep.ok), len(rep.skipped), len(rep.failed)) == (2, 0, 0), rep.summary()
        files = sorted(p.name for p in (out / "英雄-501001").iterdir())
        assert files == ["英雄-501001-待机.gif", "英雄-501001-骑乘待机.gif"], files
        sizes = {p.name: Image.open(p).size for p in (out / "英雄-501001").glob("*.gif")}
        # 内容并集：x 10..170（宽 161，含坐骑 x150..170）、y 40..70（高 31），四周留白 2px
        assert set(sizes.values()) == {(165, 35)}, sizes
        print(f"  ✓ 两个动作尺寸一致：{sizes}，裁剪框包含坐骑")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(out, ignore_errors=True)

    print("\nALL M52 EXPORT MOUNT + UNIFORM PASS")


if __name__ == "__main__":
    main()
