"""图像操作：包围盒裁剪（非破坏性）、帧加载。

M1 仅提供 bbox 计算基础；A/B 区显示在 M2/M3 接入。
规则（v0.3 定稿）：
- 动画显示用「全序列并集 bbox」，帧间不抖动
- 网格统一用「全序列并集 bbox」窗口对齐（每格尺寸一致，可观察帧间位移/抖动）
- 叠层各层共享同一并集 bbox 窗口对齐，shadow 等底层部件固定最底
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

BBox = tuple[int, int, int, int]  # (left, top, right, bottom)，PIL crop 语义


def frame_size(path: Path | object) -> tuple[int, int]:
    """只读画布尺寸，**不解码像素**（PNG 头里就有，24 帧实测约 1ms）。

    画布对齐模式（M34）只需要尺寸，用它替代 frame_info 可省掉整条序列的解码。
    """
    if hasattr(path, "canvas_size"):
        return path.canvas_size
    with Image.open(path) as im:
        return (im.width, im.height)


def frame_info(path: Path | object) -> tuple[BBox | None, tuple[int, int]]:
    """单帧 alpha 有效像素包围盒 + 原始画布尺寸（一次解码同时返回）。

    - 若为 AtlasFrame：直接返回预存的 (canvas_bbox, canvas_size)，零文件 IO。
    - 若为普通 Path：解码并计算 alpha bbox 与画布尺寸。
    """
    if hasattr(path, "canvas_bbox") and hasattr(path, "canvas_size"):
        return path.canvas_bbox, path.canvas_size
    with Image.open(path) as im:
        size = (im.width, im.height)
        # PIL 的 getbbox 走 C 实现，比 np.nonzero 全量扫描快约 6 倍（875×875 实测 2.43 → 0.39 ms）
        bbox = im.convert("RGBA").getchannel("A").getbbox()
    return bbox, size


def frame_bbox(path: Path) -> BBox | None:
    """单帧 alpha 有效像素包围盒；全透明返回 None。"""
    return frame_info(path)[0]


def union_bbox(boxes: list[BBox | None]) -> BBox | None:
    """并集 bbox：动画/叠层的统一裁剪窗口。"""
    valid = [b for b in boxes if b is not None]
    if not valid:
        return None
    return (
        min(b[0] for b in valid),
        min(b[1] for b in valid),
        max(b[2] for b in valid),
        max(b[3] for b in valid),
    )


def sequence_union_bbox(paths: list[Path]) -> BBox | None:
    """全序列并集 bbox（注意：逐帧解码，调用方应放工作线程）。

    任一帧文件在磁盘上不存在 / 损坏时跳过（返回 None），而非抛异常中断整个解码线程。
    """
    boxes: list[BBox | None] = []
    for p in paths:
        try:
            boxes.append(frame_bbox(p))
        except (FileNotFoundError, OSError, ValueError):
            boxes.append(None)
    return union_bbox(boxes)


def load_cropped(path: Path, bbox: BBox | None) -> Image.Image:
    """按 bbox 裁剪加载（仅内存操作，原文件不修改）。"""
    im = Image.open(path).convert("RGBA")
    if bbox is not None:
        im = im.crop(bbox)
    return im


def scale_about(im: Image.Image, pivot: tuple[int, int], s: float,
                top_left: tuple[int, int] = (0, 0)) -> tuple[Image.Image, tuple[int, int]]:
    """把 im 绕 pivot 缩放 s 倍，pivot 在画面上原地不动（M48 层缩放）。

    pivot / top_left 都用**原画布坐标**：pivot 是轴心（该层原始画布中心），
    top_left 是 im 左上角在原画布里的位置。返回 (缩放后的图, 新左上角在原画布里的位置)。

    - 预乘 alpha（RGBa）后再缩放：直接对 RGBA 逐通道插值会让半透明软边发黑，
      影子这类大面积半透明层尤其明显。
    - 滤波器用 BOX（面积平均）：实测 LANCZOS / BICUBIC / BILINEAR / HAMMING 在
      硬边上都有振铃，alpha 会溢出到边缘外 1~3px（200×200 画布缩 50% 实测宽度
      60 → 66），在角色轮廓外留一圈淡淡的光晕；BOX 没有这个问题，尺寸与中心
      都精确。只缩小不放大，BOX 正是为缩小设计的。
    - s >= 1.0 时原样返回，调用方据此走原有路径。
    """
    if s >= 1.0:
        return im, top_left
    w, h = im.size
    nw = max(1, round(w * s))
    nh = max(1, round(h * s))
    out = im.convert("RGBa").resize((nw, nh), Image.BOX).convert("RGBA")
    # 轴心不动：原来在 pivot 的像素，缩放后仍在 pivot
    nx = round(pivot[0] + (top_left[0] - pivot[0]) * s)
    ny = round(pivot[1] + (top_left[1] - pivot[1]) * s)
    return out, (nx, ny)


def _paste_clipped(canvas: Image.Image, im: Image.Image, off: tuple[int, int]) -> None:
    """把 im 贴到 canvas 的 off 处，越界部分裁掉（原地修改 canvas）。

    PIL 的 alpha_composite 不接受负坐标（直接抛 ValueError）。缩放后的层会朝轴心收缩，
    轴心可能落在输出窗口之外，这时 off 会是负数——裁掉超出部分即可，不能崩。
    """
    x, y = off
    w, h = im.size
    cw, ch = canvas.size
    sx0, sy0 = max(0, -x), max(0, -y)
    sx1, sy1 = min(w, cw - x), min(h, ch - y)
    if sx1 <= sx0 or sy1 <= sy0:
        return                                   # 完全在窗口外
    if (sx0, sy0, sx1, sy1) != (0, 0, w, h):
        im = im.crop((sx0, sy0, sx1, sy1))
    canvas.alpha_composite(im, (max(0, x), max(0, y)))


def layer_frame_image(p, scale: float = 1.0) -> Image.Image:
    """把一帧还原成它自己的**原始画布**（整张、透明底），需要时绕画布中心缩放（M49 按层导出）。

    预览（composite_layers）和按层导出共用这一份，保证「导出 = 预览」：
    缩放轴心、滤波器、裁剪规则都走 scale_about / _paste_clipped，不另写一套。

    p 可以是散帧 Path，也可以是图集帧 AtlasFrame（鸭子类型，靠 hasattr 区分）：
    - 散帧：图片本身就是整张画布，左上角在 (0, 0)
    - 图集帧：只有有效像素那一块，要按 canvas_bbox 贴回 canvas_size 的画布；
      canvas_bbox 为 None（空帧）时返回整张全透明画布

    scale >= 1.0 时不做任何缩放（与预览的「缺省 = 不缩放」一致）。
    """
    cw, ch = frame_size(p)
    canvas = Image.new("RGBA", (max(1, cw), max(1, ch)), (0, 0, 0, 0))
    if hasattr(p, "get_cropped_image"):
        lb = getattr(p, "canvas_bbox", None)
        if lb is None:
            return canvas                              # 空帧：整张透明
        im = p.get_cropped_image()
        top_left = (lb[0], lb[1])
    else:
        im = Image.open(p).convert("RGBA")
        top_left = (0, 0)
    if scale < 1.0:
        im, top_left = scale_about(im, (cw // 2, ch // 2), scale, top_left=top_left)
    _paste_clipped(canvas, im, top_left)
    return canvas


def composite_layers(
    frame_paths: list[Path | None],
    bbox: BBox,
    flat_mask: list[bool] | None = None,
    fx_offsets: dict[int, tuple[int, int]] | None = None,
    anchor: tuple[int, int] | None = None,
    bbox_cache: dict[Path, BBox | None] | None = None,
    layer_union: dict[int, BBox] | None = None,
    full_canvas: bool = False,
    layer_scales: dict[int, float] | None = None,
) -> Image.Image:
    """按层序合成到统一 bbox 窗口（v8：全链路固定锚点，彻底消除抖动）。

    - frame_paths 已按 layer_order 从下到上排序（如 shadow 在最前 = 最底层）
    - **bbox = 全部层并集** → 画布够大，特效不被裁切
    - **anchor**（普通层防抖）：跨所有帧算一次的「普通层组中心（画布坐标）」，
      所有帧共用同一 shift
    - **layer_union**（特效层防抖）：{层索引: 该层跨帧并集 bbox}。
      特效层用它做锚点整体居中，**帧间保持原始相对位置**。
      若逐帧用自己的 bbox 尺寸居中，特效动画会因各帧轮廓大小不同而抖动。
    - **bbox_cache**：预计算的 {path: bbox}，避免每帧重复打开图片文件
    - **特效层**最终偏移 = 层整体居中基准 + 帧内相对位置 + fx_offsets 用户微调
    - **fx_offsets 也作用于普通层**（M54b 坐骑整组偏移）：普通层在画布坐标基础上加 (dx, dy)，
      无偏移的层完全走原有路径、逐像素不变
    - **full_canvas**（画布对齐 M34）：普通层直接整张贴到 (0,0)，不查也不需要 bbox。
      该模式下 bbox=(0,0,w,h) 且 anchor=画布中心 → shift 恒为 0，于是
      「裁到 lb 再贴到 (lb[0], lb[1])」与「整张贴到 (0,0)」逐像素等价，
      省掉每帧一次的 alpha 包围盒扫描。图集帧（自带 get_cropped_image）仍走原路径。
    - **layer_scales**（层缩放 M48）：{层下标: 缩放系数}，只对非特效层生效。
      轴心 = 该层自己的原始画布中心，缩放后轴心在画面上原地不动。
      没有这个键或系数为 1.0 的层**完全走原有路径**，逐像素不变。
    """
    w = max(1, bbox[2] - bbox[0])
    h = max(1, bbox[3] - bbox[1])
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    cx, cy = w // 2, h // 2  # 画布中心（像素坐标）

    def _get_bbox(p: Path) -> BBox | None:
        """优先走缓存，避免重复打开图片文件。"""
        if bbox_cache is not None and p in bbox_cache:
            return bbox_cache[p]
        try:
            return frame_bbox(p)
        except (FileNotFoundError, OSError, ValueError):
            return None

    def _is_flat_layer(idx: int) -> bool:
        return bool(flat_mask and idx < len(flat_mask) and flat_mask[idx])

    # ---- 计算固定偏移（让普通层组中心对齐画布中心）----
    if anchor is not None:
        # 用调用方提供的跨帧统一锚点 → 所有帧偏移一致，不抖动
        shift_x = cx - anchor[0]
        shift_y = cy - anchor[1]
    elif full_canvas:
        shift_x, shift_y = 0, 0      # 画布对齐：本来就不平移
    else:
        # 退化路径：按本帧计算（会抖动，仅兼容用）
        normal_boxes: list[BBox] = []
        for idx, p in enumerate(frame_paths):
            if p is not None and not _is_flat_layer(idx):
                lb = _get_bbox(p)
                if lb is not None:
                    normal_boxes.append(lb)
        if normal_boxes:
            nu = union_bbox(normal_boxes)
            normal_cx_canvas = ((nu[0] + nu[2]) // 2) - bbox[0]
            normal_cy_canvas = ((nu[1] + nu[3]) // 2) - bbox[1]
            shift_x = cx - normal_cx_canvas
            shift_y = cy - normal_cy_canvas
        else:
            shift_x, shift_y = 0, 0

    # ---- 逐层合成 ----
    for idx, p in enumerate(frame_paths):
        if p is None:
            continue
        # 层偏移：特效层是「居中后微调」，普通层是「画布坐标平移」（M54b 坐骑）
        udx, udy = (fx_offsets or {}).get(idx, (0, 0))
        # M48：层缩放。必须在 full_canvas 快速路径之前拦截——画布对齐模式下普通层
        # 在下面直接贴 (0,0) 就 continue 了，根本到不了 bbox / 偏移逻辑。
        s = (layer_scales or {}).get(idx, 1.0)
        if s < 1.0 and not _is_flat_layer(idx):
            # 轴心 = 该层自己的原始画布中心（普通散帧读 PNG 头，图集帧读 canvas_size，均零解码）
            cw, ch = frame_size(p)
            pivot = (cw // 2, ch // 2)
            if not hasattr(p, "get_cropped_image") and full_canvas:
                # 画布对齐的普通散帧：整张图就是整张画布，左上角在画布 (0,0)
                im, new_tl = scale_about(Image.open(p).convert("RGBA"), pivot, s)
            else:
                # 图集帧 / 内容裁剪模式：只有有效像素那一块，左上角在 lb
                lb = _get_bbox(p)
                if lb is None:
                    continue
                if hasattr(p, "get_cropped_image"):
                    im = p.get_cropped_image()
                else:
                    im = Image.open(p).convert("RGBA").crop(lb)
                im, new_tl = scale_about(im, pivot, s, top_left=(lb[0], lb[1]))
            _paste_clipped(canvas, im,
                           (new_tl[0] - bbox[0] + shift_x + udx,
                            new_tl[1] - bbox[1] + shift_y + udy))
            continue
        if not _is_flat_layer(idx) and full_canvas and not hasattr(p, "get_cropped_image"):
            # 画布对齐的普通层：整张贴到 (0,0)，无需 bbox（见 full_canvas 说明）
            im = Image.open(p).convert("RGBA")
            if udx == 0 and udy == 0:
                canvas.alpha_composite(im, (0, 0))
            else:
                _paste_clipped(canvas, im, (udx, udy))
            continue
        lb = _get_bbox(p)
        if lb is None:
            continue
        if hasattr(p, "get_cropped_image"):
            im = p.get_cropped_image()
        else:
            im = Image.open(p).convert("RGBA").crop(lb)

        if _is_flat_layer(idx):
            # 特效层：以「该层跨帧并集 bbox」为锚点整体居中，帧间保持原始相对位置。
            # ⚠ 不能用每帧自己的 bbox 尺寸居中：特效动画各帧轮廓大小不同，
            #    逐帧居中会导致整体左右/上下抖动（与图片软件播放效果不一致）。
            lu = (layer_union or {}).get(idx)
            if lu is not None:
                lu_w, lu_h = lu[2] - lu[0], lu[3] - lu[1]
                # 该层整体居中基准 + 当前帧在层内相对位置 + 用户微调
                off = (
                    cx - lu_w // 2 + (lb[0] - lu[0]) + udx,
                    cy - lu_h // 2 + (lb[1] - lu[1]) + udy,
                )
            else:
                # 退化：无 layer_union 时按本帧居中（会抖动，兼容旧调用）
                fw, fh = im.size
                off = (cx - fw // 2 + udx, cy - fh // 2 + udy)
        else:
            # 普通层：原始 bbox 偏移 + 固定居中偏移 + 手动平移（M54b 坐骑）
            off = (lb[0] - bbox[0] + shift_x + udx, lb[1] - bbox[1] + shift_y + udy)
        canvas.alpha_composite(im, off)
    return canvas
