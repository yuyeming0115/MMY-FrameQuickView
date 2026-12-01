# -*- coding: utf-8 -*-
"""M44 阶段 3：右栏「帧数账目」（方向 × 动作 帧数表格）取代悬浮 HUD。

验证：
1. 悬浮 HUD 已下线（B 区没有 _hud / HUD 按钮，hud_panel 模块已删除）；帧数账目在右栏，
   顺序 = 方向 × 动作 → 帧数账目 → 显示层 / 穿戴；没选中资源时只显示一行提示
2. 选中套装组：表格列 = 模板方向、行 = 数据里有的动作；格子里是帧数；
   与主件帧数不一致的格子带红色 ⚠；没有数据的格子是空（点了没反应）；合计 / 问题清单 / 悬停详情都对
3. 当前（方向, 动作）和按钮矩阵保持一致
4. 点格子 = 同时切方向 + 动作；点方向名 = 只切方向；点动作名 = 只切动作
5. 副标题的部件数按「实际显示」算（含形象组合），和状态栏同口径（修复「1部件 vs 5层叠合」）
6. 空帧：格子红色「空」、问题清单多一条、合计的问题数 +1
7. 折叠状态记在 hud/visible（沿用老设置名），重开后恢复
8. 表格不抢键盘焦点（方向键留给主窗口）

运行：python tests/test_m44_stats_card.py
（设置隔离到临时 ini，不碰注册表里的真实配置）
"""
import importlib.util
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication


def mk_seq(folder: Path, n: int = 8) -> None:
    """生成 n 帧 4×4 的红色小图（只要能扫描、能叠层即可）。"""
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(1, n + 1):
        Image.new("RGBA", (4, 4), (255, 0, 0, 255)).save(folder / f"{i:04d}.png")


def settle(app, win) -> None:
    """处理事件，并等 A/B 区后台解码线程结束。"""
    for _ in range(100):
        app.processEvents()
        busy = [w for w in (win.grid_view._worker, win.anim_view._worker)
                if w is not None and w.isRunning()]
        if not busy:
            break
        time.sleep(0.02)
    for _ in range(5):
        app.processEvents()


def new_window(appmod, app):
    win = appmod.MainWindow()
    win.resize(1400, 860)
    win.show()
    app.processEvents()
    return win


def click_cell(card, d: str, a: str) -> None:
    """用真实的鼠标点击（而不是直接调函数）点表格里的某个格子。"""
    r = card.grid.cell_rect(d, a)
    assert r is not None, f"表格里没有 {d}·{a} 这一格"
    QTest.mouseClick(card.grid, Qt.LeftButton, Qt.NoModifier, r.center().toPoint())


def main():
    tmp = Path(tempfile.mkdtemp(prefix="m44_stats_"))
    ini_dir = Path(tempfile.mkdtemp(prefix="m44_stats_ini_"))
    ini = ini_dir / "settings.ini"
    try:
        # 套装：body = E(idle 8, run 8) + S(idle 8)；weapon = E(idle 8, run 7)  → E·run 帧数不一致
        outfit = tmp / "501521005_女侠客_部件"
        for part, d, act, n in (("501521005_body", "E", "idle", 8), ("501521005_body", "E", "run", 8),
                                ("501521005_body", "S", "idle", 8), ("501031005_weapon", "E", "idle", 8),
                                ("501031005_weapon", "E", "run", 7)):
            mk_seq(outfit / part / d / act, n)
        app = QApplication.instance() or QApplication([])
        import src.app as appmod
        appmod.QSettings = lambda *a, **k: QSettings(str(ini), QSettings.IniFormat)

        win = new_window(appmod, app)
        try:
            av, card = win.anim_view, win.stats_card
            tpl = win._tpl

            print("== 1. HUD 下线，帧数账目在右栏 ==")
            assert not hasattr(av, "_hud") and not hasattr(av, "_hud_btn"), "B 区不应再有悬浮 HUD / HUD 按钮"
            assert importlib.util.find_spec("src.ui.hud_panel") is None, "hud_panel 模块应已删除"
            assert win.inspector.isAncestorOf(card)
            ys = [s.mapTo(win.inspector.widget(), s.rect().topLeft()).y()
                  for s in (win._matrix_section, win._stats_section, win._layer_section)]
            assert ys == sorted(ys) and len(set(ys)) == 3, f"右栏顺序应为 方向×动作 → 帧数账目 → 显示层: {ys}"
            assert card._empty_lbl.isVisibleTo(card) and not card.grid.isVisibleTo(card), "没选中资源时只有提示"
            print("  ✓ 没有悬浮 HUD；右栏顺序 方向×动作 → 帧数账目 → 显示层；未选中时只显示提示")

            win._on_folder_dropped(outfit)
            settle(app, win)
            win._on_group_selected(str(outfit))
            settle(app, win)
            grid = card.grid

            print("== 2. 表格内容 ==")
            assert not card._empty_lbl.isVisibleTo(card) and grid.isVisibleTo(card)
            assert grid.dirs()[:len(tpl.directions)] == list(tpl.directions), "列 = 模板的全部方向（含这个资源没有的）"
            want_acts = [a for a in tpl.actions if a in ("idle", "run")]
            assert grid.acts() == want_acts and set(want_acts) == {"idle", "run"}, grid.acts()
            assert grid.cell_text("E", "idle") == "8" and grid.cell_text("S", "idle") == "8"
            assert grid.cell_text("E", "run") == "8⚠", "weapon 7帧 ≠ 主件 8帧 → 带 ⚠"
            assert grid.cell_issue("E", "run") and not grid.cell_issue("E", "idle")
            assert grid.cell_text("S", "run") is None and not grid.has_cell("S", "run"), "S 方向没有 run"
            total = re.sub(r"<[^>]+>", "", card._total_lbl.text())
            assert "合计 24 帧" in total and "2方向 × 2动作" in total and "⚠ 1 处" in total, total
            assert card.issue_lines() == ["⚠ E·run：weapon 7帧"], card.issue_lines()
            assert "weapon 7帧" in grid._tip(grid._cells[("E", "run")]), "悬停应说明哪个部件不一致"
            assert "套装 · 2件" in card._sub_lbl.text(), card._sub_lbl.text()
            print(f"  ✓ 行={grid.acts()}，E·run=8⚠，合计/问题清单/悬停详情正确")

            print("== 3. 当前格和按钮矩阵一致 ==")
            assert grid._current == win.matrix.current(), (grid._current, win.matrix.current())
            print(f"  ✓ 当前 {grid._current}")

            print("== 4. 点击跳转 ==")
            click_cell(card, "E", "run")
            settle(app, win)
            assert win.matrix.current() == ("E", "run") and grid._current == ("E", "run"), win.matrix.current()
            click_cell(card, "S", "idle")
            settle(app, win)
            assert win.matrix.current() == ("S", "idle") and grid._current == ("S", "idle")
            before = win.matrix.current()
            r = grid.cell_rect("S", "run")                            # 没有数据的格子：点了没反应
            QTest.mouseClick(grid, Qt.LeftButton, Qt.NoModifier, r.center().toPoint())
            settle(app, win)
            assert win.matrix.current() == before, "没数据的格子点了不应跳转"
            # 点方向名：只换方向，动作不变
            from src.ui.ad_matrix import HEAD_H, ROW_H
            label_w, col_w = grid._geom()
            x = int(label_w + grid.dirs().index("E") * col_w + col_w / 2)
            QTest.mouseClick(grid, Qt.LeftButton, Qt.NoModifier, QPoint(x, HEAD_H // 2))
            settle(app, win)
            assert win.matrix.current() == ("E", "idle"), f"点方向名只切方向: {win.matrix.current()}"
            # 点动作名：只换动作，方向不变
            j = grid.acts().index("run")
            QTest.mouseClick(grid, Qt.LeftButton, Qt.NoModifier,
                             QPoint(5, HEAD_H + j * ROW_H + ROW_H // 2))
            settle(app, win)
            assert win.matrix.current() == ("E", "run"), f"点动作名只切动作: {win.matrix.current()}"
            print("  ✓ 点格子 / 点方向名 / 点动作名；没数据的格子无反应")

            print("== 5. 副标题部件数按实际显示算 ==")
            parts = list(win._group.parts)
            win._display_parts = lambda grp: list(grp.parts) * 3        # 模拟形象组合额外带出部件
            try:
                win._update_stats_card()
                n_core = len(win._render_parts(win._group))
                assert f"（含形象组合 +{len(parts) * 3 - n_core}）" in card._sub_lbl.text(), card._sub_lbl.text()
                assert f"套装 · {len(parts) * 3}件" in card._sub_lbl.text(), card._sub_lbl.text()
            finally:
                del win._display_parts
            win._update_stats_card()
            assert "含形象组合" not in card._sub_lbl.text(), "没有额外部件时不显示"
            print("  ✓ 部件数含形象组合带出的部件（和状态栏同口径）")

            print("== 6. 空帧 ==")
            card.set_blank({("E", "idle")})
            assert grid.cell_text("E", "idle") == "空" and grid.cell_issue("E", "idle")
            assert any("E·idle" in s and "空帧占位" in s for s in card.issue_lines()), card.issue_lines()
            assert "⚠ 2 处" in re.sub(r"<[^>]+>", "", card._total_lbl.text())
            card.set_blank(set())
            assert grid.cell_text("E", "idle") == "8" and "⚠ 1 处" in re.sub(r"<[^>]+>", "", card._total_lbl.text())
            print("  ✓ 红色「空」+ 问题清单 + 合计问题数")

            print("== 9. 重建按钮后没有旧按钮残影 ==")
            from PySide6.QtWidgets import QPushButton
            for _ in range(3):                                         # 连续重建几次（切资源 / 切方向都会重建）
                win._update_matrix(*win.matrix.current())
            # 新建的按钮要等事件循环转一圈才会真正显示（Qt 对「加进已显示窗口的控件」是排队显示的），
            # 所以这里要先处理事件再数；旧按钮已 hide，不会被算进去
            app.processEvents()
            shown = [b for b in win.matrix.act_stack.findChildren(QPushButton) if b.isVisibleTo(win.matrix.act_stack)]
            assert len(shown) == len(win.matrix.act_stack._buttons), \
                f"动作列屏幕上应只有当前 {len(win.matrix.act_stack._buttons)} 个按钮，实际 {len(shown)}（旧按钮没隐藏会叠影）"
            print(f"  ✓ 动作列只有当前的 {len(shown)} 个按钮")

            print("== 8. 不抢键盘焦点 ==")
            assert grid.focusPolicy() == Qt.NoFocus
            print("  ✓ 方向键留给主窗口")

            print("== 7. 折叠记忆 ==")
            assert win._stats_section.is_expanded()
            win._stats_section.header.click()
            app.processEvents()
            assert not card.isVisible() and win._settings.value("hud/visible", True, type=bool) is False
            print("  ✓ 折叠后记入 hud/visible")
        finally:
            win.close()

        win2 = new_window(appmod, app)
        try:
            assert not win2._stats_section.is_expanded(), "重开后「帧数账目」应保持折叠"
            assert not win2.stats_card.isVisible()
            win2._stats_section.header.click()                        # 展开，恢复给后面的人
            print("  ✓ 重开后仍折叠")
        finally:
            win2.close()

        print("\nALL M44 STATS CARD PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(ini_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
