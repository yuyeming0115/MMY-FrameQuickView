# -*- coding: utf-8 -*-
"""M55：坐骑相对主角的层序随方向变化。

美术分层按视角遮挡绘制，固定一套层序会出错；正确规则：
- S / SE（及默认方向）：ride_back → body/hair/weapon → ride_front（模板默认）
- N / NW：ride_front → body/hair/weapon → ride_back（前后对调，背影时坐骑后层盖人物）
- E：ride_back → ride_front → body/hair/weapon（坐骑两层都在人物之下）
只影响「主角 + 坐骑」叠加；坐骑自己单独查看仍按模板层序（ride_back < ride_front）。

运行：python tests/test_m55_mount_direction_layers.py
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image

from src.core import compose
from src.core.scanner import scan_root
from src.core.template import load_templates

TPL = load_templates()[0]
DIRS = ("E", "N", "NW", "S", "SE")


def _mk_seq(base: Path, n: int = 2):
    for i in range(1, n + 1):
        p = base / f"{i:04d}.png"
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (4, 4), (200, 80, 60, 255)).save(p)


def build_tree(root: Path):
    for d in DIRS:
        for part in ("601001_body", "601001_hair", "601001_weapon", "601001_shadow"):
            _mk_seq(root / part / d / "ride_idle")
        for part in ("603001_ride_back", "603001_ride_front", "603001_shadow"):
            _mk_seq(root / part / d / "ride_idle")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="m55_"))
    try:
        build_tree(tmp)
        r = scan_root(tmp, TPL)
        hero = next(g for g in r.groups if g.res_id == "601001")
        mount = next(g for g in r.groups if g.res_id == "603001")
        ctx = compose.ComposeContext(groups=r.groups, tpl=TPL)
        look = compose.LookConfig()

        for d in DIRS:
            keys = compose.build_stack(hero, d, "ride_idle", look, ctx).part_keys
            pos = {k: i for i, k in enumerate(keys)}
            assert pos["shadow"] < pos["603001_shadow"], f"[{d}] 影子层应最底: {keys}"
            if d in ("S", "SE"):
                assert pos["603001_ride_back"] < pos["body"] < pos["hair"] < pos["weapon"] \
                    < pos["603001_ride_front"], f"[{d}] S/SE 应 back < 人物 < front: {keys}"
            elif d in ("N", "NW"):
                assert pos["603001_ride_front"] < pos["body"] < pos["hair"] < pos["weapon"] \
                    < pos["603001_ride_back"], f"[{d}] N/NW 应 front < 人物 < back: {keys}"
            else:
                assert pos["603001_ride_back"] < pos["603001_ride_front"] < pos["body"] \
                    < pos["hair"] < pos["weapon"], f"[{d}] E 应 back < front < 人物: {keys}"
            print(f"  ✓ {d}: {keys}")

        # 坐骑组单独查看不受方向规则影响（仍按模板层序 shadow < ride_back < ride_front）
        for d in DIRS:
            mk = compose.build_stack(mount, d, "ride_idle", look, ctx).part_keys
            assert mk == ["shadow", "ride_back", "ride_front"], f"[{d}] 单坐骑层序变了: {mk}"
        print("  ✓ 坐骑单独查看仍按模板层序（shadow < ride_back < ride_front）")

        # 切换坐骑后同规则
        keys = compose.build_stack(hero, "NW", "ride_idle",
                                   compose.LookConfig(mount="603001"), ctx).part_keys
        pos = {k: i for i, k in enumerate(keys)}
        assert pos["603001_ride_front"] < pos["body"] < pos["603001_ride_back"], keys
        print("  ✓ 显式选坐骑同样按方向排序")

        print("\nALL M55 PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
