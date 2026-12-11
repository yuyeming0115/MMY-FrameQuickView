"""预览帧缓存（M47）：按「叠层配方 + 对齐方式」缓存已合成好的帧序列。

解决什么问题
------------
两处重复解码：

1. **A/B 两区各解一遍**。`_after_matrix_change` 顺序调 `_show_grid()` 和 `_show_anim()`，
   两者各自 new 一个 DecodeWorker，同一批帧文件被完整解码两遍。
2. **来回切同一动作要重跑整条序列**。切走再切回、或者只改特效偏移（`Ctrl+方向键`
   微调后 `_on_fx_offset_changed` 会重新 `show_sequence`），都要把整条序列重新
   解码 + 合成一遍。

缓存键 = (各层帧文件路径, flat_mask, fx_offsets, canvas_align, layer_scales) —— 这五项
唯一决定渲染结果（见 core/render.py 的 SequenceRender），所以键相同即可安全复用。

只服务于预览，**导出路径不经过这里**（导出要渲染几十个组合上千帧，全缓存会撑爆内存）。

失效时机
--------
文件内容变了要失效。缓存在这几处清空：
- 拖入/重扫目录（`clear_frame_cache()`，app 在 `_on_folder_dropped` 里调）
- 移入回收站（`_execute_trash_items` 里调）
- 外部文件变更触发自动重扫（走 `_on_folder_dropped`，同上）

内存上限
--------
875×875 的 RGBA 一帧约 3 MB，20 帧一条序列就 60 MB。默认上限 512 MB（约 8 条
这样的序列），超出按 LRU 淘汰整条序列（不做单帧淘汰：一条序列要么整条有用要么没用）。
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

# 一条序列的缓存项：[(帧下标, PIL.Image, 帧号标签), ...] + 是否整条全透明
CacheEntry = tuple[list, bool]

_MAX_BYTES = 512 * 1024 * 1024     # 512 MB

_lock = threading.Lock()
_cache: "OrderedDict[tuple, CacheEntry]" = OrderedDict()
_bytes: dict[tuple, int] = {}
_total_bytes = 0


def _path_key(p) -> tuple:
    """一帧的标识。Path 与 AtlasFrame（图集帧，M40）都要能当键。"""
    if hasattr(p, "plist_path") and hasattr(p, "frame_key"):
        # 图集帧：同一张图集里的不同帧要区分开
        return ("atlas", str(p.plist_path), p.frame_key)
    return ("file", str(p))


def make_key(layers, flat_mask, fx_offsets, canvas_align: bool,
             layer_scales: dict | None = None) -> tuple:
    """按「决定渲染结果的五项」生成缓存键。

    layers 的顺序即层序（layers[0] 最底），不能排序；fx_offsets / layer_scales
    按层下标取，所以也要保序。
    """
    return (
        tuple(tuple(_path_key(p) for p in layer) for layer in layers),
        tuple(bool(f) for f in (flat_mask or [])),
        tuple(sorted((int(k), tuple(v)) for k, v in (fx_offsets or {}).items())),
        bool(canvas_align),
        tuple(sorted((int(k), float(v)) for k, v in (layer_scales or {}).items())),
    )


def _entry_bytes(frames: list) -> int:
    """一条序列占多少内存（RGBA 每像素 4 字节）。"""
    return sum(img.width * img.height * 4 for _i, img, _lab in frames)


def get(key: tuple) -> CacheEntry | None:
    """取缓存；命中则移到 LRU 末尾（最近用过）。"""
    with _lock:
        entry = _cache.get(key)
        if entry is None:
            return None
        _cache.move_to_end(key)
        return entry


def put(key: tuple, frames: list, all_blank: bool) -> None:
    """存一条序列；超上限按 LRU 淘汰最久没用的整条序列。"""
    global _total_bytes
    if not frames:
        return
    size = _entry_bytes(frames)
    with _lock:
        if key in _cache:                       # 重复存：先减掉旧的
            _total_bytes -= _bytes.pop(key, 0)
            del _cache[key]
        _cache[key] = (frames, all_blank)
        _bytes[key] = size
        _total_bytes += size
        # 淘汰：整条序列为单位，最久没用的先走
        while _total_bytes > _MAX_BYTES and len(_cache) > 1:
            old_key, _ = _cache.popitem(last=False)
            _total_bytes -= _bytes.pop(old_key, 0)


def clear() -> None:
    """清空全部缓存（文件内容可能已变：重扫目录、移入回收站时调）。"""
    global _total_bytes
    with _lock:
        _cache.clear()
        _bytes.clear()
        _total_bytes = 0


def stats() -> tuple[int, int]:
    """(缓存了几条序列, 占了多少字节) —— 调试/测试用。"""
    with _lock:
        return len(_cache), _total_bytes
