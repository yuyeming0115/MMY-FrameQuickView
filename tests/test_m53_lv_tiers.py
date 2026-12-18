# -*- coding: utf-8 -*-
"""M53：主角基础装 + 3 阶进阶（`_lv1` / `_lv2` / `_lv3`）命名识别。

目录约定（角色输出图）：
    501121001_body / _shadow / _lv1/_lv2/_lv3
    501031001_weapon / _shadow / _lv1/_lv2/_lv3
    501111001_hair / _lv1/_lv2/_lv3
    501121001_lv1 / _lv2 / _lv3（整装渲染，和同阶分件逐像素一致）

验证：
  1. 文件夹解析：`{id}_{part}_lvN` → (id, part, lvN)；`{id}_lvN` → (id, None, lvN)
  2. 分组：基础装（level=""）与 lv1/lv2/lv3 各自独立成组；同等级存在分件时
     丢弃整装层（part=None，避免重复叠加）；只有整装层时保留作兜底
  3. 显示/叠层：基础组装不含 lv 件；lv1 组自动组合同形象同等级的 body/hair/weapon
     + 借用基础装影子，不串到 lv2/基础 body；查漏不把 lv 组当主角标红

运行：python tests/test_m53_lv_tiers.py
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw

from src.core import compose
from src.core.namemap import NameMap
from src.core.scanner import level_label, scan_root
from src.core.template import load_templates


CANVAS = (120, 120)


def mk(folder: Path, box=(20, 20, 50, 50), color=(200, 80, 60, 255)) -> None:
    for d in ("SE",):
        for a in ("idle", "run"):
            p = folder / d / a
            p.mkdir(parents=True, exist_ok=True)
            for k in range(2):
                img = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
                ImageDraw.Draw(img).rectangle(box, fill=color)
                img.save(p / f"{k + 1:04d}.png")


def main():
    tpl = load_templates()[0]
    tmp = Path(tempfile.mkdtemp(prefix="m53_"))
    try:
        nm_path = tmp / "匹配表.txt"
        nm = NameMap()
        nm_path.write_text(
            "501121001\t昆仑剑侠「剑」职业\n"
            "501031001\t昆仑剑侠「剑」武器\n"
            "501111001\t昆仑剑侠「剑」发\n",
            encoding="utf-8",
        )
        nm.load(nm_path)

        # ---------------- 1. 文件夹解析 ----------------
        print("== 1. 命名解析 ==")
        assert tpl.parse_folder_name("501121001_body_lv1") == ("501121001", "body")
        assert tpl.parse_folder_name("501121001_lv2") == ("501121001", None)
        assert tpl.parse_folder_name_ex("501031001_weapon_lv3") == ("501031001", "weapon", "lv3")
        assert tpl.parse_folder_name_ex("501111001_hair") == ("501111001", "hair", "")
        assert level_label("lv1") == "1阶" and level_label("lv3") == "3阶"
        print("  ✓ body_lv1 → (id, body, lv1)；lv2 整装 → (id, None, lv2)")

        # ---------------- 2. 分组 ----------------
        print("== 2. 分组 ==")
        # 基础装
        mk(tmp / "501121001_body")
        mk(tmp / "501121001_shadow", (30, 80, 60, 90), (0, 0, 0, 100))
        mk(tmp / "501031001_weapon", (60, 30, 70, 70), (200, 200, 80, 255))
        mk(tmp / "501031001_shadow", (60, 60, 72, 80), (0, 0, 0, 100))
        mk(tmp / "501111001_hair", (25, 10, 45, 25), (60, 40, 20, 255))
        for lv in ("lv1", "lv2", "lv3"):
            mk(tmp / f"501121001_body_{lv}", (20, 20, 50, 50), (180, 40, 40, 255))
            mk(tmp / f"501031001_weapon_{lv}", (60, 30, 70, 70), (220, 200, 80, 255))
            mk(tmp / f"501111001_hair_{lv}", (25, 10, 45, 25), (80, 60, 20, 255))
            # 整装渲染（和分件叠加一致）：同等级有分件时应被丢弃
            mk(tmp / f"501121001_{lv}", (20, 10, 70, 70), (120, 40, 40, 255))
        # 只有整装、没有分件的等级：保留整装兜底
        mk(tmp / "501999001_lv1", (20, 20, 60, 60), (80, 120, 200, 255))

        r = scan_root(tmp, tpl)
        groups = {g.key: g for g in r.groups}
        assert "501121001" in groups and groups["501121001"].level == ""
        for lv in ("lv1", "lv2", "lv3"):
            for rid in ("501121001", "501031001", "501111001"):
                g = groups[f"{rid}_{lv}"]
                assert g.level == lv and g.res_id == rid
                assert g.effective_type == "level" and not g.missing_actions
        assert [p.name for p in groups["501121001_lv1"].parts] == ["501121001_body_lv1"]
        assert not any(p.folder.name == "501121001_lv1" for p in r.parts), "整装层应被丢弃"
        assert [p.name for p in groups["501999001_lv1"].parts] == ["501999001_lv1"], "只有整装时保留兜底"
        print("  ✓ 基础/lv1/lv2/lv3 独立成组；整装层有分件时丢弃；lv 组不标红")

        # ---------------- 3. 跨 ID 组合 + 叠层 ----------------
        print("== 3. 组合与叠层 ==")
        ctx = compose.ComposeContext(groups=r.groups, tpl=tpl, namemap=nm)
        look = compose.LookConfig()
        base = compose.display_parts(groups["501121001"], ctx)
        base_names = [p.name for p in base]
        assert "501121001_body" in base_names and "501031001_weapon" in base_names
        assert not any("_lv" in n for n in base_names), base_names

        lv1 = compose.display_parts(groups["501121001_lv1"], ctx)
        lv1_names = [p.name for p in lv1]
        for want in ("501121001_body_lv1", "501111001_hair_lv1", "501031001_weapon_lv1",
                     "501121001_shadow", "501031001_shadow"):
            assert want in lv1_names, (want, lv1_names)
        assert not any(n.endswith("_lv2") for n in lv1_names)
        assert "501121001_body" not in lv1_names and "501031001_weapon" not in lv1_names, lv1_names
        lv1_names_sorted = sorted(lv1_names)
        lv3 = [p.name for p in compose.display_parts(groups["501031001_lv3"], ctx)]
        assert sorted(lv3) == sorted(
            ["501121001_body_lv3", "501111001_hair_lv3", "501031001_weapon_lv3",
             "501121001_shadow", "501031001_shadow"]), lv3

        st = compose.build_stack(groups["501121001_lv1"], "SE", "idle", look, ctx)
        assert len(st.layers) == 5, st.part_keys
        assert any("501121001_body_lv1" in str(x) for x in st.layers[2])
        # 只有整装的等级组：直接显示整装，不跨 ID 叠
        only = compose.display_parts(groups["501999001_lv1"], ctx)
        assert [p.name for p in only] == ["501999001_lv1"], [p.name for p in only]
        print(f"  ✓ 基础 {base_names}；lv1 {sorted(lv1_names_sorted)}；lv3 {sorted(lv3)}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\nALL M53 LV TIERS PASS")


if __name__ == "__main__":
    main()
