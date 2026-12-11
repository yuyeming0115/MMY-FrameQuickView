# -*- coding: utf-8 -*-
"""M48：层缩放——绕「原始画布中心」缩小某一层，轴心原地不动。

背景：影子层渲染出来偏大，但重新回 Blender 渲染成本高。希望直接在工具里缩小，
并且位置仍然对齐原本的轴心点。缩放只改预览 / 导出，不写回磁盘。

要保证的三件事：
1. **轴心不动**：绕该层自己的原始画布中心缩放，中心点在画面上的位置不变。
2. **默认无操作**：scale = 1.0（或不传）时输出与改动前**逐像素相同**。
3. **缓存键区分缩放**：不同缩放不能共用同一份缓存帧。

运行：python tests/test_m48_layer_scale.py
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
from PIL import Image, ImageDraw

from src.core import framecache
from src.core.imageops import composite_layers, scale_about
from src.ui.worker import DecodeWorker

CANVAS = (200, 200)                       # 渲染画布尺寸
PIVOT = (CANVAS[0] // 2, CANVAS[1] // 2)  # 轴心 = 画布中心 (100, 100)
SHADOW_BOX = (40, 120, 160, 180)          # 影子：居中、偏下（贴地）
BODY_BOX = (80, 60, 120, 140)             # 身体：画布中部
SHADOW_COLOR = (0, 0, 0, 255)
BODY_COLOR = (120, 200, 90, 255)


def make_png(path: Path, box: tuple, color: tuple, canvas: tuple = CANVAS) -> None:
    """在画布 range box 内画不透明矩形（帧内容 bbox = box，画布 = canvas）。"""
    img = Image.new("RGBA", canvas, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle([box[0], box[1], box[2] - 1, box[3] - 1], fill=color)
    img.save(path)


def decode(layers, canvas_align: bool = False, flat_mask=None, layer_scales=None) -> list:
    """同步执行 DecodeWorker.run()（不起事件循环），收集 frame_ready 返回 PIL 帧列表。"""
    out: list = []
    w = DecodeWorker(layers, flat_mask=flat_mask, canvas_align=canvas_align,
                     layer_scales=layer_scales)
    w.frame_ready.connect(lambda i, img, label: out.append(img))
    w.run()
    return out


def alpha_bbox(img) -> tuple:
    a = np.asarray(img)[..., 3]
    ys, xs = np.nonzero(a)
    assert len(xs) > 0, "输出帧不应为全透明"
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


tmp = Path(tempfile.mkdtemp())
try:
    shadow = tmp / "shadow.png"
    body = tmp / "body.png"
    make_png(shadow, SHADOW_BOX, SHADOW_COLOR)
    make_png(body, BODY_BOX, BODY_COLOR)

    # ---- [1] scale_about：绕轴心缩放，轴心像素位置不动 ----
    full = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
    ImageDraw.Draw(full).rectangle(
        [SHADOW_BOX[0], SHADOW_BOX[1], SHADOW_BOX[2] - 1, SHADOW_BOX[3] - 1], fill=SHADOW_COLOR)
    small, new_tl = scale_about(full, PIVOT, 0.5)
    assert small.size == (CANVAS[0] // 2, CANVAS[1] // 2), \
        f"[1] 50% 后尺寸应为 {CANVAS[0] // 2}x{CANVAS[1] // 2}，实际 {small.size}"
    # 轴心不动 ⇒ 新左上角 = 轴心 - 轴心*s
    want_tl = (round(PIVOT[0] * 0.5), round(PIVOT[1] * 0.5))
    assert new_tl == want_tl, f"[1] 新左上角应为 {want_tl}（轴心不动），实际 {new_tl}"
    print(f"[1] OK scale_about：50% 后 {small.size}，左上角 {new_tl}（轴心原地不动）")

    # ---- [2] scale_about：s >= 1.0 原样返回（默认必须完全无操作）----
    same, same_tl = scale_about(full, PIVOT, 1.0)
    assert same is full and same_tl == (0, 0), "[2] s=1.0 应原样返回，不做任何处理"
    print("[2] OK s=1.0 原样返回")

    # ---- [3] 默认无操作：逐像素与不传 layer_scales 完全一致 ----
    for align in (True, False):
        ref = decode([[shadow], [body]], canvas_align=align)[0]
        got = decode([[shadow], [body]], canvas_align=align, layer_scales={0: 1.0})[0]
        assert ref.size == got.size, f"[3] align={align} 尺寸应一致：{ref.size} vs {got.size}"
        assert not (np.asarray(ref) != np.asarray(got)).any(), \
            f"[3] align={align} scale=1.0 应逐像素相同"
    print("[3] OK 默认无操作：scale=1.0 与不传逐像素相同（画布对齐 + 内容裁剪两种模式）")

    # ---- [4] 核心断言：影子缩小后，影子中心仍在画布中心那条竖线上 ----
    out = decode([[shadow], [body]], canvas_align=True, layer_scales={0: 0.5})[0]
    assert out.size == CANVAS, f"[4] 输出窗口应仍是整块画布 {CANVAS}，实际 {out.size}"
    a = np.asarray(out)[..., 3]
    # 影子是纯黑、身体是绿色：只看黑且不透明的像素
    rgb = np.asarray(out)
    ys, xs = np.nonzero((rgb[..., 3] > 0) & (rgb[..., 0] == 0) & (rgb[..., 1] == 0))
    assert len(xs) > 0, "[4] 缩小后的影子应该还在"
    cx = (int(xs.min()) + int(xs.max()) + 1) / 2
    # 影子原中心 x = (40+160)/2 = 100 = 画布中心；缩放后中心仍应是 100（±1px 取整误差）
    assert abs(cx - PIVOT[0]) <= 1.0, \
        f"[4] 影子水平中心应仍在轴心 x={PIVOT[0]} 附近，实际 {cx}"
    w_small = int(xs.max()) - int(xs.min()) + 1
    w_full = SHADOW_BOX[2] - SHADOW_BOX[0]
    assert abs(w_small - w_full * 0.5) <= 2, \
        f"[4] 影子宽度应约为原来的一半（{w_full * 0.5}），实际 {w_small}"
    print(f"[4] OK 影子 50%：宽 {w_full} → {w_small}，中心 x={cx}（轴心未动）")

    # ---- [5] 身体不受影响（只有被缩放的那一层变）----
    body_px = np.asarray(out.crop(BODY_BOX))
    ref_out = decode([[shadow], [body]], canvas_align=True)[0]
    ref_body_px = np.asarray(ref_out.crop(BODY_BOX))
    # 影子在身体下方、不重叠，所以身体区域应与未缩放时逐像素相同
    assert not (body_px != ref_body_px).any(), "[5] 未缩放的层（身体）像素不应有任何变化"
    print("[5] OK 只缩放指定层，其它层逐像素不变")

    # ---- [6] 特效层忽略缩放（按层并集居中，没有画布语义）----
    fx = tmp / "fx.png"
    make_png(fx, (10, 10, 50, 50), (90, 140, 240, 255))
    fx_ref = decode([[fx]], canvas_align=True, flat_mask=[True])[0]
    fx_got = decode([[fx]], canvas_align=True, flat_mask=[True], layer_scales={0: 0.5})[0]
    assert fx_ref.size == fx_got.size and not (np.asarray(fx_ref) != np.asarray(fx_got)).any(), \
        "[6] 特效层不应受 layer_scales 影响"
    print("[6] OK 特效层忽略缩放")

    # ---- [7] 缓存键必须区分缩放（否则改缩放会拿到旧帧）----
    k1 = framecache.make_key([[shadow]], [False], {}, True, None)
    k2 = framecache.make_key([[shadow]], [False], {}, True, {0: 0.5})
    k3 = framecache.make_key([[shadow]], [False], {}, True, {0: 0.7})
    assert k1 != k2 and k2 != k3 and k1 != k3, "[7] 不同缩放必须产生不同缓存键"
    assert framecache.make_key([[shadow]], [False], {}, True, {0: 1.0}) != k1, \
        "[7] 显式 1.0 也应与不传区分开（保守：宁可少命中，不可拿错帧）"
    print("[7] OK 缓存键区分缩放")

    # ---- [8] composite_layers 直接调用：普通散帧缩放后仍在原画布内 ----
    img = composite_layers([shadow], (0, 0, CANVAS[0], CANVAS[1]),
                           full_canvas=True, layer_scales={0: 0.5})
    assert img.size == CANVAS, f"[8] 缩放不应改变输出窗口，实际 {img.size}"
    bb = alpha_bbox(img)
    assert bb[0] >= 0 and bb[1] >= 0 and bb[2] <= CANVAS[0] and bb[3] <= CANVAS[1], \
        f"[8] 缩小后的内容必须落在原画布内，实际 bbox {bb}"
    print(f"[8] OK 缩小后内容仍在画布内：bbox {bb}")

    # ---- [9] 图集帧走另一条分支（lb / canvas_bbox），轴心同样不动 ----
    from src.core.atlas import AtlasFrame
    # 造一张「图集」：把影子画在图集的某个位置，rect 指向它
    atlas_png = tmp / "atlas.png"
    atlas_im = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    ImageDraw.Draw(atlas_im).rectangle(
        [SHADOW_BOX[0], SHADOW_BOX[1], SHADOW_BOX[2] - 1, SHADOW_BOX[3] - 1], fill=SHADOW_COLOR)
    atlas_im.save(atlas_png)
    frame = AtlasFrame(
        plist_path=tmp / "atlas.plist", png_path=atlas_png, frame_key="0001.png",
        stem="0001", name="0001.png",
        rect=(SHADOW_BOX[0], SHADOW_BOX[1], SHADOW_BOX[2] - SHADOW_BOX[0], SHADOW_BOX[3] - SHADOW_BOX[1]),
        rotated=False, offset=(0, 0), source_size=CANVAS,
        canvas_bbox=SHADOW_BOX, canvas_size=CANVAS,
    )
    out_a = decode([[frame], [body]], canvas_align=True, layer_scales={0: 0.5})[0]
    assert out_a.size == CANVAS, f"[9] 图集帧缩放后输出窗口应仍是画布，实际 {out_a.size}"
    ra = np.asarray(out_a)
    ys, xs = np.nonzero((ra[..., 3] > 0) & (ra[..., 0] == 0) & (ra[..., 1] == 0))
    assert len(xs) > 0, "[9] 缩小后的图集影子应该还在"
    cx_a = (int(xs.min()) + int(xs.max()) + 1) / 2
    w_a = int(xs.max()) - int(xs.min()) + 1
    assert abs(cx_a - PIVOT[0]) <= 1.0, f"[9] 图集影子中心应仍在轴心 x={PIVOT[0]}，实际 {cx_a}"
    assert abs(w_a - (SHADOW_BOX[2] - SHADOW_BOX[0]) * 0.5) <= 2, \
        f"[9] 图集影子宽度应约为一半，实际 {w_a}"
    print(f"[9] OK 图集帧 50%：宽 {w_a}，中心 x={cx_a}（轴心未动）")

    # ---- [10] 内容裁剪模式下轴心在窗口外：不能崩，也不能把缩小后的层切掉 ----
    # 影子画在画布右下角，内容并集窗口只包住右下角；画布中心 (100,100) 在窗口之外。
    far = tmp / "far.png"
    make_png(far, (150, 150, 190, 190), SHADOW_COLOR)
    out_far = decode([[far]], canvas_align=False, layer_scales={0: 0.5})[0]
    assert out_far.size[0] > 0 and out_far.size[1] > 0, "[10] 输出不应为空"
    # 缩小后影子朝画布中心收缩，窗口必须跟着扩到把轴心包进去，否则内容被裁
    a_far = np.asarray(out_far)[..., 3]
    ys, xs = np.nonzero(a_far)
    assert len(xs) > 0, "[10] 缩小后的影子不应被完全切掉"
    w_far = int(xs.max()) - int(xs.min()) + 1
    assert abs(w_far - 40 * 0.5) <= 2, f"[10] 影子宽度应约为一半（20），实际 {w_far}"
    print(f"[10] OK 轴心在窗口外也不崩：窗口 {out_far.size}，影子宽 {w_far}")

    print("ALL M48 PASS")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
