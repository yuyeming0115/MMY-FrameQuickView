# -*- coding: utf-8 -*-
"""M48：层缩放的界面接线（app.py + PartToggles）验证。

核心算法在 tests/test_m48_layer_scale.py；这里验证「从右键菜单到 QSettings 再到渲染」
整条线接通了：

1. 显示层列表里只有非特效层挂右键菜单
2. 菜单改比例 → 写进 QSettings → _layers_for_current 产出的 layer_scales 带上它
3. A区 / B区都拿到同一份 layer_scales
4. 比例被 QSettings 记住（重新读回来一致）
5. 特效层不参与缩放

运行：python tests/test_m48_layer_scale_gui.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from PIL import Image  # noqa: E402

from src.app import MainWindow  # noqa: E402
from src.core.scanner import scan_root  # noqa: E402
from src.core.template import load_templates  # noqa: E402

_APP = QApplication.instance() or QApplication([])

# ⚠ 这个测试会通过 _on_layer_scale_changed 写真实注册表，跑完把自己写的清掉
_REAL = QSettings("MMY", "FrameQuickView")
_REAL.beginGroup("layering/layer_scale")
_DIRTY = list(_REAL.childKeys())
_REAL.endGroup()


def _mk_part(base: Path, pid: str, part: str, dirs, actions, canvas=(200, 200),
             box=(40, 120, 160, 180), color=(0, 0, 0, 255)):
    for d in dirs:
        for a in actions:
            p = base / f"{pid}_{part}" / d / a / "0001.png"
            p.parent.mkdir(parents=True, exist_ok=True)
            img = Image.new("RGBA", canvas, (0, 0, 0, 0))
            from PIL import ImageDraw
            ImageDraw.Draw(img).rectangle(
                [box[0], box[1], box[2] - 1, box[3] - 1], fill=color)
            img.save(p)


def _build(tmp: Path):
    base = tmp / "r"
    pid = "501001"
    _mk_part(base, pid, "body", ["E"], ["idle"], box=(80, 60, 120, 140), color=(120, 200, 90, 255))
    _mk_part(base, pid, "shadow", ["E"], ["idle"])
    return base


def main():
    tmp = Path(tempfile.mkdtemp(prefix="m48gui_"))
    try:
        base = _build(tmp)
        tpl = load_templates()[0]
        win = MainWindow()
        win._tpl = tpl
        win._result = scan_root(base, tpl)
        grp = win._result.groups[0]
        win._group = grp
        win._part = None
        win._update_matrix("E", "idle")

        display = win._display_parts(grp)
        keys = {win._toggle_key(p, display): p for p in display}
        print(f"显示层 key：{sorted(keys)}")

        # ---- [1] 只有非特效层可缩放 ----
        scalable = {win._toggle_key(p, display) for p in display if not p.is_flat}
        assert "shadow" in scalable, f"[1] shadow 应可缩放，实际可缩放集合 {scalable}"
        assert "body" in scalable, f"[1] body 应可缩放"
        print(f"[1] OK 可缩放集合：{sorted(scalable)}")

        # ---- [2] 菜单改比例 → QSettings → build_stack 带上 ----
        win._on_layer_scale_changed("shadow", 0.5)
        assert abs(win._get_layer_scale("shadow") - 0.5) < 1e-6, "[2] 比例应写进 QSettings"
        layers, flat, off, part_keys = win._layers_for_current()
        idx = part_keys.index("shadow")
        assert win._layer_scales.get(idx) == 0.5, \
            f"[2] _layer_scales 应带上 shadow 的 0.5，实际 {win._layer_scales}"
        assert idx not in win._fx_layer_indices, "[2] shadow 不是特效层"
        print(f"[2] OK 比例经 QSettings 传进配方：layer_scales={win._layer_scales}")

        # ---- [3] A区 / B区 拿到同一份 layer_scales ----
        captured: dict[str, object] = {}
        win.grid_view.show_sequence = lambda *a, **k: captured.update(grid=k.get("layer_scales"))
        win.anim_view.show_sequence = lambda *a, **k: captured.update(anim=k.get("layer_scales"))
        win._show_grid()
        win._show_anim()
        assert captured.get("grid") == win._layer_scales, "[3] A区应拿到 layer_scales"
        assert captured.get("anim") == win._layer_scales, "[3] B区应拿到 layer_scales"
        print("[3] OK A区 / B区 拿到同一份 layer_scales")

        # ---- [4] 比例被记住（重新读回来一致）----
        assert abs(win._all_layer_scales().get("shadow", 1.0) - 0.5) < 1e-6, \
            "[4] 整组预读应能读到 shadow=0.5"
        print("[4] OK 比例被 QSettings 记住")

        # ---- [5] 重置回 100% → 配方里不再有缩放 ----
        win._on_layer_scale_changed("shadow", 1.0)
        win._layers_for_current()
        assert not win._layer_scales, f"[5] 100% 时不应有缩放，实际 {win._layer_scales}"
        print("[5] OK 重置为 100% 后配方无缩放")

        # ---- [6] PartToggles：可缩放行有右键菜单，文字带比例后缀 ----
        win._on_group_selected(grp.key)
        items = dict(win.anim_view._toggles._items)
        assert "shadow" in items, "[6] 显示层里应有 shadow 行"
        from PySide6.QtCore import Qt
        assert items["shadow"].contextMenuPolicy() == Qt.CustomContextMenu, \
            "[6] shadow 行应挂右键菜单"
        assert "50%" not in items["shadow"].text(), "[6] 已重置为 100%，文字不该带后缀"
        win._on_layer_scale_changed("shadow", 0.7)
        win._on_group_selected(grp.key)          # 重新灌一遍，文字应带上 70%
        items = dict(win.anim_view._toggles._items)
        assert "70%" in items["shadow"].text(), \
            f"[6] 文字应带 70% 后缀，实际 {items['shadow'].text()!r}"
        print(f"[6] OK 显示层文字：{items['shadow'].text()!r}，右键菜单已挂")

        print("ALL M48 GUI PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        # 清掉本测试写进注册表的比例，别污染真实配置
        _REAL.beginGroup("layering/layer_scale")
        for k in set(_DIRTY) | {"shadow", "body"}:
            _REAL.remove(k)
        _REAL.endGroup()
        _REAL.sync()


main()
