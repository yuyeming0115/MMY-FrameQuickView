# -*- coding: utf-8 -*-
"""M50：舞台场景背景 + 阵图（B 区画布装饰层）。

验证：
1. 三个内置资源（山谷 / 云台 / 战斗底纹）存在、可解码
2. StageDecorPanel：state()/set_state() 往返；用户改动发 changed、程序设置不发；越界回退
3. 画布渲染（grab 抓图）：
   - 关场景 = 什么都不画（与默认画面逐像素一致）
   - 开场景后画面变了；遮罩 vignette=100 让角角落变暗、中心不变
   - 遮罩在角色帧**下面**：角色像素不受遮罩影响
   - 阵图开启后画面变化；opacity=0 等于没开；缩放 200% ≠ 100%
   - 混合模式：滤色 vs 正常，结果不同
4. MainWindow 集成（隔离 QSettings）：
   - 右栏有「场景 / 阵图」区块；面板挂到 Inspector 里
   - 改控件 → 写入 stage/* 且画布同步
   - 重开窗口 → 从 QSettings 恢复

运行：python tests/test_m50_stage_decor.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from src.ui import stage_decor
from src.ui.anim_view import AnimView
from src.ui.stage_decor import StageDecorPanel

app = QApplication.instance() or QApplication([])

_APP = None


def _appmod():
    global _APP
    if _APP is None:
        import src.app as _m
        _APP = _m
    return _APP


def solid_frame(w=120, h=160, color=(120, 120, 120, 255)) -> QPixmap:
    """一块不透明的角色帧（用来检查「遮罩在角色下面」）。"""
    pm = QPixmap(w, h)
    pm.fill(QColor(*color))
    return pm


def grab_canvas(av: AnimView):
    av._canvas.update()
    app.processEvents()
    return av._canvas.grab().toImage()


def brightness(img, x: int, y: int) -> float:
    c = img.pixelColor(x, y)
    return (c.red() + c.green() + c.blue()) / 3


def diff_count(a, b) -> int:
    """两张同尺寸 QImage 中不同的像素数。"""
    n = 0
    for y in range(0, a.height(), 2):
        for x in range(0, a.width(), 2):
            if a.pixel(x, y) != b.pixel(x, y):
                n += 1
    return n


class _Env:
    """一个带（可能为空的）帧的 AnimView，外加方便的抓图。"""

    def __init__(self, frame=None):
        self.av = AnimView()
        self.av.resize(420, 340)
        self.av.set_stage_decor({})
        if frame is not None:
            self.av._canvas.set_frame(frame)
        self.av.show()
        app.processEvents()

    def grab(self):
        return grab_canvas(self.av)

    def set(self, **kw):
        self.av.set_stage_decor(kw)
        return self.grab()

    def close(self):
        self.av.close()


def main():
    tmp = Path(tempfile.mkdtemp(prefix="m50_"))
    try:
        # ---------------- 1. 内置资源 ----------------
        print("== 1. 内置资源 ==")
        for token in ("builtin:scene_valley.png", "builtin:scene_arena.png",
                      "builtin:array_battle.png"):
            p = stage_decor.resolve_asset(token)
            assert p is not None and p.is_file(), f"缺少内置资源: {token} → {p}"
            assert stage_decor.load_pixmap(token) is not None, f"解码失败: {token}"
        assert len(stage_decor.SCENE_BUILTINS) == 2, "应为 2 个内置场景"
        vp = stage_decor.resolve_asset("builtin:scene_valley.png")
        assert stage_decor.load_pixmap("builtin:scene_valley.png").width() > 0
        print(f"  ✓ 内置资源 3 个；山谷 {vp.name}")

        # ---------------- 2. StageDecorPanel ----------------
        print("== 2. StageDecorPanel 状态往返 ==")
        panel = StageDecorPanel()
        seen = []
        panel.changed.connect(lambda: seen.append(1))
        want = {
            "scene_on": True, "scene": "builtin:scene_arena.png", "vignette": 40,
            "array_on": True, "array": "C:/no/such/custom_array.png",
            "array_scale": 150, "array_opacity": 60, "array_blend": "multiply",
        }
        panel.set_state(want)
        assert not seen, "程序 set_state 不应发 changed"
        got = panel.state()
        assert got == want, f"state 往返不一致: {got} != {want}"
        print(f"  ✓ state 往返一致: {got['scene']} / {got['array_blend']}")

        # 用户改控件 → 发 changed
        panel._vignette.setValue(30)
        assert seen, "用户改滑块应发 changed"
        assert panel.state()["vignette"] == 30
        n = len(seen)
        panel.set_state(want)
        assert len(seen) == n, "再次 set_state 不应发 changed"

        # 越界 / 未知值回退
        panel.set_state({"vignette": 9999, "array_scale": 5, "array_opacity": -3,
                         "array_blend": "not-a-blend"})
        s2 = panel.state()
        assert s2["vignette"] == 100, f"vignette 应夹到 100，实际 {s2['vignette']}"
        assert s2["array_scale"] == 20, f"array_scale 应夹到 20，实际 {s2['array_scale']}"
        assert s2["array_opacity"] == 0, f"array_opacity 应夹到 0，实际 {s2['array_opacity']}"
        assert s2["array_blend"] == "normal", f"未知混合应回退 normal，实际 {s2['array_blend']}"
        print("  ✓ 用户改动发 changed；越界/未知值回退")

        # ---------------- 3. 画布渲染 ----------------
        print("== 3. 画布渲染 ==")
        env = _Env(frame=None)
        try:
            c = env.av._canvas
            w, h = c.width(), c.height()

            base = env.grab()                                     # 默认：scene_on=False、array_on=False

            # 3.1 关场景（即使 vignette=100，也不能画遮罩）→ 与默认逐像素一致
            off = env.set(scene_on=False, vignette=100, array_on=False)
            assert diff_count(base, off) == 0, "场景关掉时不应画遮罩（应和默认一样）"

            # 3.2 开场景（vignette=0）→ 画面变了
            on0 = env.set(scene_on=True, vignette=0)
            assert diff_count(base, on0) > 2000, "开场景后画面应明显变化"

            # 3.3 遮罩：vignette=100 比 0 的角落更暗；中心不变
            on100 = env.set(scene_on=True, vignette=100)
            corner = (4, 4)
            b0, b100 = brightness(on0, *corner), brightness(on100, *corner)
            assert b100 < b0 * 0.5, f"vignette=100 角落应明显变暗: {b0:.0f} → {b100:.0f}"
            ctr = (w // 2 + 2, h // 2 + 2)                        # 中心在 0.45 半径内 → 不压暗
            assert abs(brightness(on0, *ctr) - brightness(on100, *ctr)) <= 2, \
                "遮罩中心不应变暗"
            print(f"  ✓ 场景开关生效；遮罩 0→100 角落 {b0:.0f}→{b100:.0f}，中心不变")

            # 3.4 遮罩在角色帧下面：角色像素不受遮罩影响
            env2 = _Env(frame=solid_frame())
            try:
                a = env2.set(scene_on=True, vignette=0)
                b = env2.set(scene_on=True, vignette=100)
                # 角色帧不透明实心：中心必在帧内
                cx, cy = env2.av._canvas.width() // 2, env2.av._canvas.height() // 2
                assert brightness(a, cx, cy) == brightness(b, cx, cy), \
                    "遮罩不应压到角色帧（遮罩应在角色下面）"
                print(f"  ✓ 遮罩在角色下面：角色像素不变 ({brightness(a, cx, cy):.0f})")
            finally:
                env2.close()

            # 3.5 阵图：开启后变化；opacity=0 = 没开；缩放 200% ≠ 100%
            env3 = _Env(frame=None)
            try:
                off3 = env3.set(scene_on=True, vignette=0, array_on=False)
                arr = env3.set(scene_on=True, vignette=0, array_on=True,
                               array_scale=100, array_opacity=100, array_blend="normal")
                assert diff_count(off3, arr) > 300, "阵图开启后画面应变化"
                zero = env3.set(scene_on=True, vignette=0, array_on=True,
                                array_scale=100, array_opacity=0, array_blend="normal")
                assert diff_count(off3, zero) == 0, "阵图透明度 0 应等于没开"
                big = env3.set(scene_on=True, vignette=0, array_on=True,
                               array_scale=200, array_opacity=100, array_blend="normal")
                assert diff_count(arr, big) > 300, "阵图缩放 200% 应和 100% 不同"
                scr = env3.set(scene_on=True, vignette=0, array_on=True,
                               array_scale=100, array_opacity=100, array_blend="screen")
                assert diff_count(arr, scr) > 100, "滤色应和正常模式不同"
                print("  ✓ 阵图：开关/透明度 0/缩放 200%/混合模式 均生效")
            finally:
                env3.close()
        finally:
            env.close()

        # ---------------- 4. MainWindow 集成 ----------------
        print("== 4. MainWindow 集成 + QSettings 持久化 ==")
        ini = tmp / "settings.ini"
        appmod = _appmod()
        origin_qs = appmod.QSettings
        appmod.QSettings = lambda *a, **k: QSettings(str(ini), QSettings.IniFormat)
        try:
            win = appmod.MainWindow()
            assert win.inspector.isAncestorOf(win.stage_panel), \
                "舞台装饰面板应挂在右栏 Inspector 里"
            assert "场景 / 阵图" in win._stage_section.header.text(), \
                f"区块标题不对: {win._stage_section.header.text()}"
            st0 = win.stage_panel.state()
            assert st0 == stage_decor.DEFAULT_STATE, f"首次启动应是默认状态: {st0}"
            assert win.anim_view._canvas._stage["scene_on"] is False

            # 用户改控件 → QSettings + 画布同步
            win.stage_panel._scene_on.setChecked(True)
            win.stage_panel._vignette.setValue(60)
            win.stage_panel._array_on.setChecked(True)
            win.stage_panel._array_blend.setCurrentIndex(
                win.stage_panel._array_blend.findData("screen"))
            app.processEvents()
            assert win._settings.value("stage/scene_on", False, type=bool) is True, \
                "scene_on 应写进 QSettings"
            assert int(win._settings.value("stage/vignette", -1, type=int)) == 60
            assert win._settings.value("stage/array_on", False, type=bool) is True
            assert str(win._settings.value("stage/array_blend", "", type=str)) == "screen"
            cs = win.anim_view._canvas._stage
            assert cs["scene_on"] is True and cs["vignette"] == 60 \
                and cs["array_blend"] == "screen", f"画布状态没同步: {cs}"
            print("  ✓ 改控件 → stage/* 写入 + 画布同步")

            # 重开窗口 → 从 QSettings 恢复
            win2 = appmod.MainWindow()
            st2 = win2.stage_panel.state()
            assert st2["scene_on"] is True and st2["vignette"] == 60 \
                and st2["array_on"] is True and st2["array_blend"] == "screen", \
                f"重开未恢复: {st2}"
            assert win2.anim_view._canvas._stage["scene_on"] is True, \
                "重开恢复后画布应同步到恢复后的状态"
            print("  ✓ 重开窗口：从 QSettings 恢复（面板 + 画布都同步）")
        finally:
            appmod.QSettings = origin_qs

        print("ALL M50 PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


main()
