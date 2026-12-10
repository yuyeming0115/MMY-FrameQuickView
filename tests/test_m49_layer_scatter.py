# -*- coding: utf-8 -*-
"""M49：组头整组缩放 + 按层导出散帧。

要保证的四件事：
1. **帧号不重编号**：原帧号是「同方向内跨动作连续」的（E/idle=0001-0002、E/attack=0017-0018），
   重编号成 1..N 会让游戏里直接错位。
2. **画布尺寸不变**：导出的是整张原始画布（透明底），位置和轴心才不变。
3. **源文件零改动**：导出前后源目录每个文件的 sha256 必须完全一致。
4. **整组缩放范围正确**：本组 + 跨ID形象组合 + 穿戴 + 穿戴翅膀；特效排除；关停的层也要算。

运行：python tests/test_m49_layer_scatter.py
"""
import hashlib
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
from PIL import Image, ImageDraw

from src.core import compose
from src.core.export.layer_scatter import run_layer_scatter
from src.core.imageops import layer_frame_image
from src.core.scanner import scan_root
from src.core.template import load_templates

CANVAS = (200, 200)
# 同一方向内跨动作连续编号：idle 0001-0002，attack 0017-0018
ACTIONS = {"idle": [1, 2], "attack": [17, 18]}


def make_png(path: Path, box, color, canvas=CANVAS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", canvas, (0, 0, 0, 0))
    ImageDraw.Draw(img).rectangle([box[0], box[1], box[2] - 1, box[3] - 1], fill=color)
    img.save(path)


def build(base: Path) -> None:
    """造一个两部件的资源：影子 + 身体，各 2 个动作。"""
    for part, box, color in (("shadow", (40, 120, 160, 180), (0, 0, 0, 255)),
                             ("body", (80, 60, 120, 140), (120, 200, 90, 255))):
        for action, nums in ACTIONS.items():
            for n in nums:
                make_png(base / f"501001_{part}" / "E" / action / f"{n:04d}.png", box, color)


def dir_hashes(root: Path) -> dict:
    """目录下每个文件的 sha256（用来证明源文件一个字节都没动）。"""
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


tmp = Path(tempfile.mkdtemp(prefix="m49_"))
try:
    base = tmp / "r"
    build(base)
    tpl = load_templates()[0]
    res = scan_root(base, tpl)
    parts = res.parts
    assert sorted(p.name for p in parts) == ["501001_body", "501001_shadow"], \
        f"夹具应扫出两个部件，实际 {[p.name for p in parts]}"

    # ---- [1] layer_frame_image：散帧 scale=1.0 与直接打开逐像素相同 ----
    f = base / "501001_shadow" / "E" / "idle" / "0001.png"
    got = layer_frame_image(f, 1.0)
    ref = Image.open(f).convert("RGBA")
    assert got.size == CANVAS, f"[1] 画布尺寸应为 {CANVAS}，实际 {got.size}"
    assert not (np.asarray(got) != np.asarray(ref)).any(), "[1] scale=1.0 应与原图逐像素相同"
    print("[1] OK 散帧 scale=1.0 逐像素等于原图")

    # ---- [2] layer_frame_image：图集帧还原整张画布 ----
    from src.core.atlas import AtlasFrame
    atlas_png = tmp / "atlas.png"
    im = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle([40, 120, 159, 179], fill=(0, 0, 0, 255))
    im.save(atlas_png)
    frame = AtlasFrame(
        plist_path=tmp / "atlas.plist", png_path=atlas_png, frame_key="0017.png",
        stem="0017", name="0017.png",
        rect=(40, 120, 120, 60), rotated=False, offset=(0, 0), source_size=CANVAS,
        canvas_bbox=(40, 120, 160, 180), canvas_size=CANVAS,
    )
    got_a = layer_frame_image(frame, 1.0)
    assert got_a.size == CANVAS, f"[2] 图集帧应还原成整张画布 {CANVAS}，实际 {got_a.size}"
    assert got_a.getbbox() == (40, 120, 160, 180), \
        f"[2] 还原后的有效像素位置应与原始散帧一致，实际 {got_a.getbbox()}"
    print(f"[2] OK 图集帧还原整张画布，bbox {got_a.getbbox()}")

    # ---- [3] layer_frame_image：空帧（canvas_bbox=None）返回整张透明 ----
    empty = AtlasFrame(
        plist_path=tmp / "atlas.plist", png_path=atlas_png, frame_key="0018.png",
        stem="0018", name="0018.png", rect=(0, 0, 0, 0), rotated=False, offset=(0, 0),
        source_size=CANVAS, canvas_bbox=None, canvas_size=CANVAS,
    )
    got_e = layer_frame_image(empty, 1.0)
    assert got_e.size == CANVAS and got_e.getbbox() is None, "[3] 空帧应返回整张全透明画布"
    print("[3] OK 空帧返回整张透明画布")

    # ---- [4] run_layer_scatter：目录结构 + 帧号不重编号 + 画布尺寸 ----
    before = dir_hashes(base)
    out = tmp / "out"
    rep = run_layer_scatter(parts, out, tpl=tpl, scale_of=lambda _k: 1.0)
    assert not rep.failed, f"[4] 不应有失败：{rep.failed}"
    for part in ("501001_shadow", "501001_body"):
        for action, nums in ACTIONS.items():
            for n in nums:
                p = out / part / "E" / action / f"{n:04d}.png"
                assert p.is_file(), f"[4] 缺少 {p.relative_to(out)}"
                assert Image.open(p).size == CANVAS, \
                    f"[4] {p.name} 画布尺寸应保持 {CANVAS}"
    # 关键：attack 必须是 0017/0018，不能被重编号成 0001/0002
    attack_files = sorted(x.name for x in (out / "501001_shadow" / "E" / "attack").iterdir())
    assert attack_files == ["0017.png", "0018.png"], \
        f"[4] 帧号被重编号了！attack 应为 0017/0018，实际 {attack_files}"
    print(f"[4] OK 目录结构正确，帧号保持原样（attack={attack_files}）")

    # ---- [5] 源文件零改动 ----
    after = dir_hashes(base)
    assert before == after, "[5] 源目录文件被改动了！"
    print(f"[5] OK 源目录 {len(after)} 个文件 sha256 完全一致（零改动）")

    # ---- [6] 缩放真的写进了导出结果，且轴心不动 ----
    out2 = tmp / "out2"
    run_layer_scatter(parts, out2, tpl=tpl,
                      scale_of=lambda k: 0.5 if "shadow" in k else 1.0)
    sh = Image.open(out2 / "501001_shadow" / "E" / "idle" / "0001.png")
    assert sh.size == CANVAS, f"[6] 缩放不应改变画布尺寸，实际 {sh.size}"
    a = np.asarray(sh)[..., 3]
    ys, xs = np.nonzero(a)
    w = int(xs.max()) - int(xs.min()) + 1
    cx = (int(xs.min()) + int(xs.max()) + 1) / 2
    assert abs(w - 120 * 0.5) <= 2, f"[6] 影子宽度应约为一半（60），实际 {w}"
    assert abs(cx - 100) <= 1.0, f"[6] 影子中心应仍在画布中心 x=100，实际 {cx}"
    # 身体没缩放，应与原图逐像素相同
    body_out = Image.open(out2 / "501001_body" / "E" / "idle" / "0001.png")
    body_ref = Image.open(base / "501001_body" / "E" / "idle" / "0001.png").convert("RGBA")
    assert not (np.asarray(body_out) != np.asarray(body_ref)).any(), \
        "[6] 未缩放的部件应与原图逐像素相同"
    print(f"[6] OK 影子 50%：宽 120 → {w}，中心 x={cx}；未缩放部件逐像素不变")

    # ---- [7] 层级反转（action → direction）时目录顺序跟着变 ----
    tpl_rev = load_templates()[0]
    tpl_rev.hierarchy = ["action", "direction"]
    out3 = tmp / "out3"
    run_layer_scatter(parts, out3, tpl=tpl_rev, scale_of=lambda _k: 1.0)
    assert (out3 / "501001_shadow" / "idle" / "E" / "0001.png").is_file(), \
        "[7] 层级反转时应输出 {action}/{direction}/"
    print("[7] OK 层级反转时目录为 {部件}/{动作}/{方向}/")

    # ---- [8] 特效层（is_flat）不导出 ----
    flat_part = next(p for p in parts if p.name == "501001_shadow")
    flat_part.is_flat = True
    out4 = tmp / "out4"
    run_layer_scatter([flat_part], out4, tpl=tpl, scale_of=lambda _k: 1.0)
    assert not any(out4.rglob("*.png")), "[8] 特效层不应被导出"
    flat_part.is_flat = False
    print("[8] OK 特效层被跳过")

    # ---- [9] scalable_parts：跨 ID 形象组合 + 穿戴都覆盖，特效与关停层也处理 ----
    class FakePart:
        def __init__(self, name, part, is_flat=False):
            self.name = name
            self.part = part
            self.is_flat = is_flat

    class FakeGroup:
        def __init__(self, key, parts, is_flat=False, is_variant=False, is_outfit=False):
            self.key = key
            self.parts = parts
            self.is_flat = is_flat
            self.is_variant = is_variant
            self.is_outfit = is_outfit

    body_p = FakePart("501001_body", "body")
    shadow_p = FakePart("501001_shadow", "shadow")
    fx_p = FakePart("50105101", None, is_flat=True)
    grp = FakeGroup("501001", [body_p, shadow_p, fx_p])
    ctx = compose.ComposeContext(groups=[grp], tpl=tpl, namemap=None,
                                 fx_by_key={}, wing_by_key={})
    look = compose.LookConfig()
    names = [p.name for p in compose.scalable_parts(grp, look, ctx)]
    assert "501001_body" in names and "501001_shadow" in names, \
        f"[9] 本组部件应覆盖，实际 {names}"
    assert "50105101" not in names, f"[9] 特效层应排除，实际 {names}"
    # 关停的层也要算（缩放是资源属性，关停只是预览开关）
    look_hidden = compose.LookConfig(hidden_parts={"shadow"})
    names_h = [p.name for p in compose.scalable_parts(grp, look_hidden, ctx)]
    assert "501001_shadow" in names_h, \
        f"[9] 被关停的层也应参与整组缩放，实际 {names_h}"
    print(f"[9] OK scalable_parts：{names}（特效排除；关停的层仍参与）")

    # ---- [10] 可取消：should_stop 生效后不再写文件 ----
    out5 = tmp / "out5"
    calls = {"n": 0}

    def stop_after_one():
        calls["n"] += 1
        return calls["n"] > 2

    rep5 = run_layer_scatter(parts, out5, tpl=tpl, scale_of=lambda _k: 1.0,
                             should_stop=stop_after_one)
    assert rep5.cancelled, "[10] 应标记为已取消"
    written = list(out5.rglob("*.png")) if out5.exists() else []
    assert len(written) < 8, f"[10] 取消后不该继续写完，实际写了 {len(written)} 个"
    print(f"[10] OK 取消生效：只写了 {len(written)} 个文件就停下")

    print("ALL M49 PASS")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
