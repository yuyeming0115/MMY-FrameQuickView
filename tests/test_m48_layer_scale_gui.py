# -*- coding: utf-8 -*-
"""M48：层缩放的界面接线（app.py + PartToggles + 左栏右键）验证。

核心算法在 tests/test_m48_layer_scale.py；这里验证「从右键菜单到 QSettings 再到渲染」
整条线接通了：

1. 显示层列表里只有非特效层挂右键菜单
2. 菜单改比例 → 写进 QSettings → _layers_for_current 产出的 layer_scales 带上它
3. A区 / B区都拿到同一份 layer_scales
4. **组视图和单部件视图共用同一份缩放记忆**（缩放 key 一律用资源名）
5. 特效层不参与缩放
6. 左栏右键菜单里有「缩放该部件」入口，且只给非特效部件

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

# 隔离到临时 ini（并重定向 MainWindow），不改真实注册表
from tests._settings_isolation import isolate_settings  # noqa: E402
_REAL = isolate_settings("m48gui")()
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

        # ---- [1] 只有非特效层可缩放（缩放 key = 资源名）----
        scalable = {p.name for p in display if not p.is_flat}
        assert "501001_shadow" in scalable, f"[1] shadow 应可缩放，实际 {scalable}"
        assert "501001_body" in scalable, "[1] body 应可缩放"
        print(f"[1] OK 可缩放集合（资源名）：{sorted(scalable)}")

        # ---- [2] 菜单改比例 → QSettings → build_stack 带上 ----
        win._on_layer_scale_changed("501001_shadow", 0.5)
        assert abs(win._get_layer_scale("501001_shadow") - 0.5) < 1e-6, "[2] 比例应写进 QSettings"
        layers, flat, off, part_keys = win._layers_for_current()
        idx = part_keys.index("shadow")                    # 组视图里行 key 是 toggle_key
        assert win._layer_scales.get(idx) == 0.5,             f"[2] _layer_scales 应带上 shadow 的 0.5，实际 {win._layer_scales}"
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

        # ---- [4] 组视图设的比例，单部件视图同样生效（缩放 key = 资源名）----
        shadow_part = next(p for p in grp.parts if p.part == "shadow")
        win._part = shadow_part
        win._group = None
        win._update_matrix("E", "idle")
        _l, _f, _o, sp_keys = win._layers_for_current()
        assert sp_keys == ["501001_shadow"], f"[4] 单部件视图层 key 应是资源名，实际 {sp_keys}"
        assert win._layer_scales.get(0) == 0.5,             f"[4] 组视图设的 50% 在单部件视图里也应生效，实际 {win._layer_scales}"
        win._group = grp
        win._part = None
        win._update_matrix("E", "idle")
        print("[4] OK 组视图 / 单部件视图共用同一份缩放记忆")

        # ---- [5] 比例被记住（整组预读）----
        assert abs(win._all_layer_scales().get("501001_shadow", 1.0) - 0.5) < 1e-6,             "[5] 整组预读应能读到 501001_shadow=0.5"
        print("[5] OK 比例被 QSettings 记住")

        # ---- [6] 重置回 100% → 配方里不再有缩放 ----
        win._on_layer_scale_changed("501001_shadow", 1.0)
        win._layers_for_current()
        assert not win._layer_scales, f"[6] 100% 时不应有缩放，实际 {win._layer_scales}"
        print("[6] OK 重置为 100% 后配方无缩放")

        # ---- [7] PartToggles：可缩放行有右键菜单，文字带比例后缀，缩放 key 是资源名 ----
        from PySide6.QtCore import Qt
        win._on_group_selected(grp.key)
        items = dict(win.anim_view._toggles._items)
        assert "shadow" in items, "[7] 显示层里应有 shadow 行"
        assert items["shadow"].contextMenuPolicy() == Qt.CustomContextMenu,             "[7] shadow 行应挂右键菜单"
        assert "50%" not in items["shadow"].text(), "[7] 已重置为 100%，文字不该带后缀"
        win._on_layer_scale_changed("501001_shadow", 0.7)
        win._on_group_selected(grp.key)          # 重新灌一遍，文字应带上 70%
        items = dict(win.anim_view._toggles._items)
        assert "70%" in items["shadow"].text(),             f"[7] 文字应带 70% 后缀，实际 {items['shadow'].text()!r}"
        assert win.anim_view._toggles._scale_info["shadow"][0] == "501001_shadow",             f"[7] 缩放 key 应是资源名，实际 {win.anim_view._toggles._scale_info['shadow']}"
        print(f"[7] OK 显示层文字：{items['shadow'].text()!r}，右键菜单已挂，缩放 key 是资源名")

        # ---- [8] 左栏右键入口：app 注入 scale_of，能读到当前比例 ----
        assert callable(win.part_list.scale_of), "[8] app 应给左栏注入 scale_of"
        assert abs(win.part_list._scale_of(shadow_part) - 0.7) < 1e-6,             f"[8] 左栏应读到当前 70%，实际 {win.part_list._scale_of(shadow_part)}"
        print("[8] OK 左栏右键「缩放该部件」入口可用，能读到当前比例")

        # ---- [9] 左栏右键菜单里真的有这一项（部件有、组头没有）----
        import src.ui.part_list as PL
        from PySide6.QtCore import QPoint
        pl = win.part_list
        pl.load_result(win._result)
        made: list = []

        class FakeMenu:
            def __init__(self, parent=None):
                self.items: list[str] = []
                self._acts: list = []
                made.append(self)

            def setStyleSheet(self, _s):
                pass

            def addAction(self, text, cb=None):
                self.items.append(text)
                a = type("A", (), {"text": lambda s, t=text: t})()
                self._acts.append(a)
                return a

            def addSeparator(self):
                self.items.append("---")

            def actions(self):
                return list(self._acts)

            def exec(self, *a, **k):
                return None

        real_menu = PL.QMenu
        PL.QMenu = FakeMenu
        try:
            shadow_key = str(shadow_part.folder)
            target = None
            for i in range(pl.tree.topLevelItemCount()):
                top = pl.tree.topLevelItem(i)
                for j in range(top.childCount()):
                    c = top.child(j)
                    if c.data(0, Qt.UserRole) == shadow_key:
                        target = c
            assert target is not None, "[9] 左栏树里应能找到 shadow 项"
            pl.tree.itemAt = lambda pos: target
            pl._on_context_menu(QPoint(0, 0))
            part_items = made[0].items
            assert any("缩放该部件" in t for t in part_items), \
                f"[9] 部件右键菜单应含「缩放该部件」，实际 {part_items}"
            assert any("70%" in t for t in part_items), \
                f"[9] 菜单项应显示当前 70%，实际 {part_items}"

            made.clear()
            grp_key = "GRP:" + grp.key
            pl.tree.itemAt = lambda pos: type(
                "I", (), {"data": lambda s, c, r: grp_key})()
            pl._on_context_menu(QPoint(0, 0))
            assert not any("缩放该部件" in t for t in made[0].items), \
                f"[9] 组头菜单不应有「缩放该部件」（一个组有多个部件），实际 {made[0].items}"
        finally:
            PL.QMenu = real_menu
        print(f"[9] OK 左栏菜单：{[t for t in part_items if '缩放' in t]}（组头无此项）")

        print("ALL M48 GUI PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        # 清掉本测试写进注册表的比例，别污染真实配置
        _REAL.beginGroup("layering/layer_scale")
        for k in set(_DIRTY) | {"501001_shadow", "501001_body"}:
            _REAL.remove(k)
        _REAL.endGroup()
        _REAL.sync()


main()
