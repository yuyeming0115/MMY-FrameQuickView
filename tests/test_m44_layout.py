# -*- coding: utf-8 -*-
"""M44 阶段 2a + 2b：右栏检查器 + A 区胶片条。

验证：
1. 中间区域变成「中间 | 右栏」两列；中间是上下两块：上 = B 区舞台，下 = A 区（默认胶片条）
2. 按钮矩阵、显示层面板都在右栏里；B 区左边的按钮列、底栏「☰ 显示层」按钮已隐藏
3. 右栏里方向列和动作列左右并排、顶部对齐
4. 选中组：显示层面板可见、占位提示隐藏、面板高度 = 内容高度（最下面的按钮不被截）
5. 选中单个部件：显示层面板隐藏、占位提示出现
6. 点右栏「显示层 / 穿戴」标题折叠 ↔ 原「显示层」开关同步，设置照旧记在 display/layer_panel
7. 「方向 × 动作」区块折叠状态记在 inspector/matrix_open，下次打开恢复
8. 旧版本存的 layout/panes（A|B|右栏）→ 新版本不用它，回到默认宽度，不报错
9. 在右栏按方向键：右栏不处理（交给主窗口切方向/动作），不会去滚动右栏
10. 胶片条（2b）：默认胶片模式、所有帧排一行；B 区换帧 → 金框跟着走；点胶片 → B 区跳帧并暂停；
    切到自适应 → A 区自动变高，切回胶片 → 恢复一条的高度

运行：python tests/test_m44_layout.py
（设置隔离到临时 ini，不碰注册表里的真实配置）
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image
from PySide6.QtCore import QEvent, QPoint, QSettings, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication


def mk_seq(folder: Path, n: int = 8) -> None:
    """生成 n 帧 4×4 的红色小图（只要能扫描、能叠层即可）。"""
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(1, n + 1):
        Image.new("RGBA", (4, 4), (255, 0, 0, 255)).save(folder / f"{i:04d}.png")


def settle(app, win) -> None:
    """处理事件，并等 A/B 区后台解码线程结束（同其他 GUI 测试）。"""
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


def main():
    tmp = Path(tempfile.mkdtemp(prefix="m44_layout_"))       # 资源目录
    ini_dir = Path(tempfile.mkdtemp(prefix="m44_layout_ini_"))  # 设置文件放资源目录外面
    ini = ini_dir / "settings.ini"
    try:
        for folder in ("50103101_body", "50103101_shadow", "503122"):
            mk_seq(tmp / folder / "SE" / "idle")
        app = QApplication.instance() or QApplication([])
        import src.app as appmod
        appmod.QSettings = lambda *a, **k: QSettings(str(ini), QSettings.IniFormat)
        from src.ui.inspector import Inspector

        win = new_window(appmod, app)
        try:
            av = win.anim_view

            # ---------------- 1/2. 三段 + 搬家 ----------------
            print("== 1/2. 布局：中间（舞台 / 胶片条） | 右栏，按钮和显示层在右栏 ==")
            assert win._panes.count() == 2, f"应为 中间 | 右栏 两列: {win._panes.count()}"
            assert isinstance(win._panes.widget(1), Inspector) and win._panes.widget(1) is win.inspector
            c = win._center
            assert win._panes.widget(0) is c and c.orientation() == Qt.Vertical
            assert c.widget(0) is av and c.widget(1) is win.grid_view, "上 = B 区舞台，下 = A 区"
            assert win.grid_view.mode() == "strip", "第一次打开 A 区默认是胶片模式"
            assert win.inspector.isAncestorOf(win.matrix), "按钮矩阵应在右栏里"
            assert win.inspector.isAncestorOf(av._toggles), "显示层面板应在右栏里"
            assert not av.isAncestorOf(av._toggles), "显示层面板不应再浮在 B 区画布上"
            assert av._matrix_container.isHidden(), "B 区左边的按钮列应隐藏"
            assert av._layer_btn.isHidden(), "底栏「☰ 显示层」按钮应隐藏（右栏区块标题代替）"
            assert av._hud.parent() is av._stack_host, "HUD 本阶段仍留在 B 区画布右下角"
            print(f"  ✓ 两列宽度 {win._panes.sizes()}，中间上下 {c.sizes()}")
            # B 区变窄后：底栏每个控件都要放得下自己的文字（不被截断）；棋盘格、HUD 已挪到标题行。
            # 播放/上一帧/下一帧是固定 44px 的图标按钮（M44.1 起），不能用 sizeHint 比：
            # sizeHint 包含全局样式里的左右内边距（各 12px），比文字本身宽得多。改为直接量文字宽度。
            for btn in (av._play_btn, av._prev_btn, av._next_btn):
                need = btn.fontMetrics().horizontalAdvance(btn.text()) + 8    # 文字宽 + 边框/少量留白
                assert btn.width() >= need, \
                    f"图标按钮放不下文字: {btn.text()!r} 宽 {btn.width()} < 需要 {need}"
            chk = av._loop_chk                                              # 「循环」不是固定宽度，按 sizeHint 比
            assert chk.width() >= chk.sizeHint().width(), \
                f"「循环」被挤窄: 宽 {chk.width()} < 需要 {chk.sizeHint().width()}"
            assert av.isAncestorOf(av._checker_chk) and av.isAncestorOf(av._hud_btn)
            assert av._checker_chk.y() < av._canvas.mapTo(av, QPoint(0, 0)).y(), "棋盘格应在标题行（画布上方）"
            print("  ✓ 底栏控件不被截断；棋盘格、HUD 在标题行")

            # ---------------- 3. 方向/动作并排 ----------------
            print("== 3. 方向列和动作列左右并排 ==")
            d, a = win.matrix.dir_stack, win.matrix.act_stack
            assert a.x() > d.x() + d.width() // 2, f"动作列应在方向列右边: dir x={d.x()} act x={a.x()}"
            assert abs(a.y() - d.y()) <= 2, f"两列应顶部对齐: dir y={d.y()} act y={a.y()}"
            print(f"  ✓ 方向列 x={d.x()} 宽 {d.width()}，动作列 x={a.x()} 宽 {a.width()}")

            # ---------------- 4. 选中组 ----------------
            win._tpl.outfit_merge_max = 2          # 小型测试树：不合并成套装（同 test_m37）
            win._on_folder_dropped(tmp)
            settle(app, win)
            win.part_list._select_by_key("GRP:50103101")
            settle(app, win)
            print("== 4. 选中组：显示层可见 ==")
            tog, ph = av._toggles, av._dock_placeholder
            assert tog.isVisible() and not ph.isVisible(), "组视图：显示层可见、占位提示隐藏"
            assert len(tog._items) == 2, f"body + shadow 两个开关: {len(tog._items)}"
            assert tog.height() == tog.content_height(), \
                f"面板高度应等于内容高度（不截掉按钮）: {tog.height()} != {tog.content_height()}"
            last = tog._items[-1][1]
            bottom = last.mapTo(tog, QPoint(0, last.height())).y()
            assert bottom <= tog.height(), "最后一个开关按钮应完整显示"
            print(f"  ✓ {len(tog._items)} 个开关，面板高 {tog.height()}px")

            # ---------------- 5. 选中单个部件 ----------------
            print("== 5. 选中单个部件：占位提示 ==")
            part = next(p for p in win._result.parts if p.name == "50103101_body")
            win._on_part_selected(part)
            settle(app, win)
            assert not tog.isVisible() and ph.isVisible(), "单部件：显示层隐藏、占位提示出现"
            print(f"  ✓ 占位提示：{ph.text().splitlines()[0]}")

            # ---------------- 6. 区块折叠 ↔ 显示层开关 ----------------
            print("== 6. 「显示层 / 穿戴」折叠 ↔ 显示层开关 ==")
            # 注意：第 5 步是直接调用 _on_part_selected 切到单部件的，左栏的选中项其实没变
            #（还是这个组）。这时再用 _select_by_key 选同一个组，左栏「选中项没变」不会发出信号，
            # 组视图不会被重新打开。所以这里直接调用 _on_group_selected 回到组视图。
            win._on_group_selected("50103101")
            settle(app, win)
            assert tog.isVisible(), "回到组视图后显示层应可见"
            sec = win._layer_section
            assert sec.is_expanded() and av._layer_btn.isChecked()
            sec.header.click()                                   # 用户点标题折叠
            app.processEvents()
            assert not av._layer_btn.isChecked(), "折叠区块应关掉显示层开关"
            assert not tog.isVisible() and not sec.body.isVisible()
            assert win._settings.value("display/layer_panel", True, type=bool) is False
            av._layer_btn.setChecked(True)                       # 反过来：开关打开 → 区块展开
            app.processEvents()
            assert sec.is_expanded() and tog.isVisible(), "打开开关应展开区块"
            print("  ✓ 双向同步，设置记在 display/layer_panel")

            # ---------------- 7. 矩阵区块折叠记忆 ----------------
            print("== 7. 「方向 × 动作」折叠记忆 ==")
            win._matrix_section.header.click()
            app.processEvents()
            assert not win._matrix_section.body.isVisible()
            assert win._settings.value("inspector/matrix_open", True, type=bool) is False

            # ---------------- 9. 方向键不被右栏吃掉 ----------------
            print("== 9. 右栏不处理方向键 ==")
            for key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
                ev = QKeyEvent(QEvent.Type.KeyPress, key, Qt.NoModifier)
                win.inspector.keyPressEvent(ev)
                assert not ev.isAccepted(), f"右栏应放行方向键 {key}"
            print("  ✓ ←→↑↓ 都交给主窗口")

            # ---------------- 10. 胶片条 ----------------
            print("== 10. 胶片条（2b）==")
            gv = win.grid_view
            settle(app, win)
            cells = gv._cells
            assert len(cells) == 8, f"8 帧应有 8 个格子: {len(cells)}"
            assert len({cell.y() for cell in cells}) == 1, \
                f"胶片模式所有帧应在同一行: y={sorted({cell.y() for cell in cells})}"
            assert gv._scroll.verticalScrollBarPolicy() == Qt.ScrollBarAlwaysOff, "胶片模式只横向滚动"
            av.goto_frame(3)                                   # B 区跳到第 4 帧（从 0 数）
            app.processEvents()
            on = [cell._idx for cell in cells if cell._current]
            assert on == [3], f"金框应只在第 3 帧: {on}"
            cells[5].clicked.emit(5)                           # 点胶片条第 6 格
            app.processEvents()
            assert av.current_index() == 5 and not av.is_playing(), "点胶片 → B 区跳到该帧并暂停"
            assert [cell._idx for cell in gv._cells if cell._current] == [5]
            print(f"  ✓ 8 格一行；金框跟着 B 区；点击跳帧并暂停")

            total = sum(c.sizes())
            strip_h = c.sizes()[1]
            gv._mode_btn.click()                               # 切到「自适应」
            app.processEvents()
            assert gv.mode() == "fit" and c.sizes()[1] >= total * 0.5, \
                f"切到自适应 A 区应变高: {c.sizes()}"
            # 换模式会连着重建几次格子：旧格子必须立刻藏起来，不能和新格子叠在一起
            #（findChildren 能找到还没销毁的旧格子；isVisible 为真的只能是当前这一批）
            from src.ui.grid_view import _FrameCell
            shown = [cell for cell in gv._viewport.findChildren(_FrameCell) if cell.isVisible()]
            assert len(shown) == 8 and set(shown) == set(gv._cells), \
                f"屏幕上应只看到当前这 8 个格子，实际 {len(shown)} 个（旧格子没藏起来会重影）"
            gv._strip_btn.click()                              # 切回「胶片」
            app.processEvents()
            assert abs(c.sizes()[1] - strip_h) <= 6, f"切回胶片应恢复一条的高度: {c.sizes()} vs {strip_h}"
            assert [cell._idx for cell in gv._cells if cell._current] == [5], "重建格子后金框还在"
            print(f"  ✓ 自适应 ↔ 胶片 自动调整高度（胶片条 {strip_h}px）")
        finally:
            win.close()

        # 重开：折叠状态恢复
        win2 = new_window(appmod, app)
        try:
            assert not win2._matrix_section.is_expanded(), "「方向 × 动作」折叠状态应恢复"
            print("  ✓ 重开后「方向 × 动作」仍是折叠的")
        finally:
            win2.close()

        # ---------------- 8. 旧版本两段宽度 ----------------
        print("== 8. 旧版本的 layout/panes（A|B|右栏 三列）==")
        s = QSettings(str(ini), QSettings.IniFormat)
        s.remove("layout/panes2")                    # 模拟从旧版本升级：只有旧的设置项
        s.remove("layout/center")
        s.setValue("layout/panes", [500, 420, 280])
        s.setValue("inspector/matrix_open", True)
        s.sync()
        win3 = new_window(appmod, app)
        try:
            sizes = win3._panes.sizes()
            assert len(sizes) == 2 and all(x > 0 for x in sizes), f"应为两列: {sizes}"
            assert sizes[1] >= 240, f"右栏不应窄于最小宽度: {sizes}"
            assert all(x > 0 for x in win3._center.sizes()), win3._center.sizes()
            print(f"  ✓ {sizes}")
        finally:
            win3.close()

        print("\nALL M44 LAYOUT (2a+2b) PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(ini_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
