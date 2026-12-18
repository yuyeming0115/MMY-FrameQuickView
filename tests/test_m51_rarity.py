# -*- coding: utf-8 -*-
"""M51：角色卡面品质（橙卡 / 红卡）标识。

覆盖：
1. 默认名单（照搬 MMY Studio）：红卡 8 个 / 橙卡 21 个（含前缀匹配）
2. 覆写语义：红色/橙色覆写、显式「普通」哨兵 normal、与默认相同时删覆写
3. 左栏组头：红/橙卡有品质徽章 + 文字染品质色；普通卡无徽章、保持原色
4. 品质 chips：👑 红卡 (N) / ◆ 橙卡 (N)，与分类、搜索叠加（AND），再点取消
5. 组头右键菜单有「设为红卡 / 橙卡 / 普通」（部件项没有）
6. MainWindow 集成（隔离 QSettings）：右键改品质 → 写 rarity/overrides/<id>
   → 列表立即刷新 → 重开窗口仍然生效；改回默认则删覆写

运行：python tests/test_m51_rarity.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtWidgets import QApplication

from src.core import rarity
from src.core.scanner import scan_root
from src.core.template import load_templates
from src.ui.part_list import PartList, RARITY_PALETTE, RARITY_RED, RARITY_ORANGE

app = QApplication.instance() or QApplication([])


def mk(base: Path, rid: str) -> None:
    d = base / f"{rid}_body" / "E" / "idle"
    d.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (4, 4), (255, 0, 0, 255)).save(d / "0001.png")


def visible_keys(pl: PartList) -> list[str]:
    return pl.visible_group_keys()


def main():
    tmp = Path(tempfile.mkdtemp(prefix="m51_"))
    try:
        # ---------------- 1. 默认名单 ----------------
        print("== 1. 默认名单 ==")
        assert len(rarity.DEFAULT_RED_IDS) == 8, rarity.DEFAULT_RED_IDS
        assert len(rarity.DEFAULT_ORANGE_IDS) == 21, rarity.DEFAULT_ORANGE_IDS
        assert rarity.default_rarity("502030") == "red", "盘古应默认红卡"
        assert rarity.default_rarity("502042") == "red", "孙悟空应默认红卡"
        assert rarity.default_rarity("504014") == "red", "宇文拓·魔化版应默认红卡"
        assert rarity.default_rarity("502501") == "red", "神威五人应默认红卡"
        assert rarity.default_rarity("502005") == "orange", "陈靖仇应默认橙卡"
        assert rarity.default_rarity("502039") == "orange", "风伯应默认橙卡"
        assert rarity.default_rarity("502030_body") == "red", "带后缀也要命中"
        assert rarity.default_rarity("50112101") == "", "普通角色无品质"
        assert rarity.default_rarity("") == ""
        print("  ✓ 默认红卡 8 / 橙卡 21；前缀命中、普通为空")

        # ---------------- 2. 覆写语义 ----------------
        print("== 2. 覆写语义 ==")
        ov = {"502030": "normal"}
        assert rarity.resolve_rarity("502030", ov) == "", "显式普通应压过默认红卡"
        ov2 = {"502030": "orange"}
        assert rarity.resolve_rarity("502030", ov2) == "orange", "覆写优先"
        ov3 = {"50112101": "red"}
        assert rarity.resolve_rarity("50112101", ov3) == "red", "普通角色可标红卡"
        assert rarity.resolve_rarity("50112101", {}) == ""
        assert rarity.override_value("502030", "red") is None, "改回默认红卡 → 删覆写"
        assert rarity.override_value("502030", "") == "normal", "默认红卡设普通 → normal 哨兵"
        assert rarity.override_value("502005", "red") == "red", "默认橙卡设红卡 → red"
        assert rarity.override_value("50112101", "orange") == "orange"
        assert rarity.rarity_label("red") == "👑 红卡"
        assert rarity.rarity_label("orange") == "◆ 橙卡"
        print("  ✓ 覆写/哨兵/回退默认全部正确")

        # ---------------- 3. 左栏组头徽章 + 品质色 ----------------
        print("== 3. 左栏组头徽章 ==")
        base = tmp / "res"
        for rid in ("502030", "502005", "50112101"):
            mk(base, rid)
        tpl = load_templates()[0]
        res = scan_root(base, tpl)
        overrides: dict[str, str] = {}
        pl = PartList()
        pl.set_template(tpl)
        pl.set_namemap(None)
        pl.rarity_of = lambda rid: rarity.resolve_rarity(rid, overrides)
        pl.load_result(res)

        by_text = {}
        for i in range(pl.tree.topLevelItemCount()):
            it = pl.tree.topLevelItem(i)
            by_text[it.data(0, Qt.UserRole)] = it
        red_item = next(it for it in by_text.values() if it.text(0).startswith("502030"))
        orange_item = next(it for it in by_text.values() if it.text(0).startswith("502005"))
        plain_item = next(it for it in by_text.values() if it.text(0).startswith("50112101"))

        assert red_item.data(0, Qt.UserRole + 2) == "red"
        assert orange_item.data(0, Qt.UserRole + 2) == "orange"
        assert (plain_item.data(0, Qt.UserRole + 2) or "") == ""
        assert not red_item.icon(0).isNull(), "红卡组头应有品质徽章"
        assert not orange_item.icon(0).isNull(), "橙卡组头应有品质徽章"
        assert plain_item.icon(0).isNull(), "普通卡不应有徽章"
        assert red_item.foreground(0).color() == RARITY_PALETTE["red"]["name"], \
            f"红卡组头文字应染红: {red_item.foreground(0).color().name()}"
        assert orange_item.foreground(0).color() == RARITY_PALETTE["orange"]["name"], \
            f"橙卡组头文字应染橙: {orange_item.foreground(0).color().name()}"
        assert plain_item.foreground(0).color().name() == "#96a1ad", \
            f"普通卡文字应保持副色: {plain_item.foreground(0).color().name()}"
        print("  ✓ 红/橙卡有徽章 + 文字染品质色；普通卡不变")

        # ---------------- 4. 品质 chips + 过滤叠加 ----------------
        print("== 4. 品质 chips ==")
        assert "rarity:red" in pl._chips and "rarity:orange" in pl._chips, list(pl._chips)
        assert pl._chips["rarity:red"].text() == "👑 红卡 (1)", pl._chips["rarity:red"].text()
        assert pl._chips["rarity:orange"].text() == "◆ 橙卡 (1)", pl._chips["rarity:orange"].text()
        assert pl._chips_host.isVisibleTo(pl), "有品质 chip 时应显示 chips 行"

        pl._on_rarity_chip_clicked("red")
        vis = visible_keys(pl)
        assert len(vis) == 1 and "502030" in vis[0], f"只看红卡: {vis}"
        assert pl._chips["rarity:red"].isChecked()
        assert "红卡 · 1/3 组" in pl.count_label.text(), pl.count_label.text()
        # 和搜索叠加（AND）
        pl.filter_edit.setText("502005")
        assert visible_keys(pl) == [], "红卡 + 搜索 502005 应无结果"
        pl.filter_edit.setText("502030")
        assert len(visible_keys(pl)) == 1, "红卡 + 搜索 502030 应有 1 个"
        # 和分类叠加（AND）：红卡是伙伴，切「主角」→ 0 个
        pl.filter_edit.clear()
        pl._on_chip_clicked("主角")
        assert visible_keys(pl) == [], f"红卡 + 主角 应为空: {visible_keys(pl)}"
        pl._on_chip_clicked("主角")          # 再点取消分类
        assert len(visible_keys(pl)) == 1, "取消分类后应回到红卡 1 个"
        # 再点品质 chip 取消
        pl._on_rarity_chip_clicked("red")
        assert len(visible_keys(pl)) == 3, "取消品质筛选后应见全部 3 组"
        assert pl._active_rarity == ""
        print("  ✓ chips 过滤：单独 / 与搜索叠加 / 与分类叠加 / 再点取消")

        # ---------------- 5. 组头右键菜单 ----------------
        print("== 5. 组头右键菜单 ==")
        import src.ui.part_list as PL

        captured: list[list[str]] = []

        class FakeMenu:
            def __init__(self, parent=None):
                self.items: list[str] = []
                self._acts: list = []
                captured.append(self.items)

            def setStyleSheet(self, _s):
                pass

            def addAction(self, text, cb=None):
                self.items.append(text)
                a = type("A", (), {"text": lambda s, t=text: t})()
                self._acts.append(a)
                return a

            def addSeparator(self):
                self.items.append("───")

            def actions(self):
                return list(self._acts)

            def exec(self, *a, **k):
                return None

        real_menu = PL.QMenu
        PL.QMenu = FakeMenu
        try:
            # 组头（502030）
            grp_key = red_item.data(0, Qt.UserRole)
            pl.tree.itemAt = lambda pos: type(
                "I", (), {"data": lambda s, c, r: grp_key})()
            pl._on_context_menu(QPoint(0, 0))
            items = captured[-1]
            assert any("设为" in t and "红卡" in t for t in items), items
            assert any("设为" in t and "橙卡" in t for t in items), items
            assert any("设为" in t and "普通" in t for t in items), items
            checked = [t for t in items if t.startswith("✓ ")]
            assert len(checked) == 1 and "红卡" in checked[0], \
                f"当前品质应打 ✓ 且只有一项: {checked}"

            # 部件子项 → 不应有设为红卡
            child = red_item.child(0)
            child_key = child.data(0, Qt.UserRole)
            pl.tree.itemAt = lambda pos: type(
                "I", (), {"data": lambda s, c, r: child_key})()
            pl._on_context_menu(QPoint(0, 0))
            items2 = captured[-1]
            assert not any("设为" in t and "红卡" in t for t in items2), \
                "部件子项不应有品质菜单"
            print("  ✓ 组头菜单有 设为红卡/橙卡/普通（当前项打 ✓）；部件子项没有")
        finally:
            PL.QMenu = real_menu

        # ---------------- 6. MainWindow 集成 + QSettings ----------------
        print("== 6. MainWindow 集成 + 持久化 ==")
        ini = tmp / "settings.ini"
        import src.app as appmod
        from tests.smoke_gui import _wait_workers

        origin = appmod.QSettings
        appmod.QSettings = lambda *a, **k: QSettings(str(ini), QSettings.IniFormat)
        try:
            win = appmod.MainWindow()
            win._on_folder_dropped(base)
            _wait_workers(win)
            assert win._rarity_of("502030") == "red"
            assert win._rarity_of("502005") == "orange"
            assert win._rarity_of("50112101") == ""
            assert win._rarity_overrides == {}, "首次启动不应有覆写"

            # 把默认红卡 502030 设为「普通」
            win._on_rarity_change_requested("502030", "")
            assert win._rarity_of("502030") == "", "设普通后应无品质"
            assert str(win._settings.value("rarity/overrides/502030", "", type=str)) == "normal"
            # 刷新后组头不再有徽章
            it_red = next(
                win.part_list.tree.topLevelItem(i)
                for i in range(win.part_list.tree.topLevelItemCount())
                if win.part_list.tree.topLevelItem(i).text(0).startswith("502030"))
            assert it_red.icon(0).isNull(), "设普通后组头徽章应消失"
            assert (it_red.data(0, Qt.UserRole + 2) or "") == ""

            # 把普通角色 50112101 设为「橙卡」
            win._on_rarity_change_requested("50112101", "orange")
            assert win._rarity_of("50112101") == "orange"
            assert str(win._settings.value("rarity/overrides/50112101", "", type=str)) == "orange"

            # 重开窗口：覆写仍在
            win2 = appmod.MainWindow()
            win2._on_folder_dropped(base)
            _wait_workers(win2)
            assert win2._rarity_of("502030") == "", "重开后 502030 仍应是普通"
            assert win2._rarity_of("50112101") == "orange", "重开后 50112101 仍是橙卡"
            assert win2._rarity_of("502005") == "orange", "默认橙卡不受影响"
            assert win2._rarity_overrides.get("50112101") == "orange"

            # 把 50112101 设在默认以外 → 再设为自身默认（普通）→ 删覆写
            win2._on_rarity_change_requested("50112101", "")
            assert "50112101" not in win2._rarity_overrides, "设回默认应删覆写"
            assert str(win2._settings.value("rarity/overrides/50112101", "", type=str)) == "", \
                "删覆写后 QSettings 里不应再有该键"

            # 把默认红卡 502030 设回红卡 → 与默认相同 → 删覆写
            win2._on_rarity_change_requested("502030", "red")
            assert "502030" not in win2._rarity_overrides
            assert win2._rarity_of("502030") == "red"
            print("  ✓ 左栏刷新 / QSettings 覆写 / 重开恢复 / 改回默认删覆写")
        finally:
            appmod.QSettings = origin

        print("ALL M51 PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


main()
