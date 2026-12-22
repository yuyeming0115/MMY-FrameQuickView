# -*- coding: utf-8 -*-
"""M54：主角穿戴坐骑开关与切换（右栏「穿戴坐骑」下拉）。

覆盖：
1. compose.mount_library：列出所有坐骑组（含 ride_front/ride_back 的常规组），排除套装/变体/特效
2. 默认（未记忆）保持旧行为：ride_idle / ride_run 自动叠默认坐骑（第一个坐骑组）
3. LookConfig(mount="") 关闭坐骑：骑乘动作只剩主角层
4. LookConfig(mount=key) 切换坐骑：只叠所选坐骑（不含默认坐骑）；失效 key 回退默认
5. 非骑乘动作不叠坐骑；坐骑组自身不叠坐骑
6. GUI：模块化角色显示「穿戴坐骑」下拉（无 + 坐骑列表，默认回显默认坐骑）；
   切换下拉 → 预览层切换 + QSettings layering/dressed_mount/<组key> 记忆；
   选「无」→ 关闭；不同主角组各自记忆；坐骑等非模块化组不显示该下拉
7. 坐骑整组偏移：build_stack 给坐骑 3 层写 mount_offset + 标记层下标；
   composite_layers 普通层偏移渲染生效；GUI Ctrl+Shift+方向键 / 无特效时 Ctrl+方向键
   微调并持久化 layering/mount_offset/<主角key>|<坐骑key>
8. 穿戴下拉屏蔽鼠标滚轮：滚轮事件 ignore（不改选项、让父滚动区接手）

运行：python tests/test_m54_mount_wear.py
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QKeyEvent, QWheelEvent
from PySide6.QtWidgets import QApplication

from src.core import compose
from src.core.imageops import composite_layers
from src.core.namemap import NameMap
from src.core.scanner import scan_root
from src.core.template import load_templates

TPL = load_templates()[0]

MAP_TEXT = "\n".join([
    "501001\t主角甲",
    "501002\t主角乙",
    "503099\t开明兽",
    "503198\t朱雀",
]) + "\n"


def _mk_seq(base: Path, n: int = 2):
    for i in range(1, n + 1):
        p = base / f"{i:04d}.png"
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (4, 4), (200, 80, 60, 255)).save(p)


def build_tree(root: Path):
    for part in ("501001_body", "501001_shadow"):
        for act in ("idle", "ride_idle", "ride_run"):
            _mk_seq(root / part / "SE" / act)
    for act in ("idle", "ride_idle"):
        _mk_seq(root / "501002_body" / "SE" / act)
    for mid in ("503099", "503198"):
        for part in ("ride_back", "ride_front", "shadow"):
            for act in ("ride_idle", "ride_run"):
                _mk_seq(root / f"{mid}_{part}" / "SE" / act)
    (root / "匹配表.txt").write_text(MAP_TEXT, encoding="utf-8")


def _settle(app, win):
    import time
    for _ in range(60):
        app.processEvents()
        wg, wa = win.grid_view._worker, win.anim_view._worker
        wb = [w for w in win._blank_workers if w.isRunning()]
        if (wg is None or not wg.isRunning()) and (wa is None or not wa.isRunning()) and not wb:
            break
        time.sleep(0.02)
    for _ in range(5):
        app.processEvents()


def main():
    tmp = Path(tempfile.mkdtemp(prefix="m54_"))
    qs_dir = Path(tempfile.mkdtemp(prefix="m54_qs_"))
    try:
        build_tree(tmp)
        r = scan_root(tmp, TPL)
        nm = NameMap()
        nm.load(tmp / "匹配表.txt")
        ctx = compose.ComposeContext(groups=r.groups, tpl=TPL, namemap=nm)
        hero = next(g for g in r.groups if g.res_id == "501001")
        ma = next(g for g in r.groups if g.res_id == "503099")
        mb = next(g for g in r.groups if g.res_id == "503198")

        print("== 1. compose：坐骑库 / 默认 / 关闭 / 切换 ==")
        lib = compose.mount_library(ctx)
        assert dict(lib) == {"503099": "开明兽", "503198": "朱雀"}, f"坐骑库: {lib}"
        assert [k for k, _ in lib][0] == "503099", f"扫描顺序应默认 503099 在前: {lib}"

        def keys(look, action="ride_idle"):
            return compose.build_stack(hero, "SE", action, look, ctx).part_keys

        default_keys = keys(compose.LookConfig())
        assert "503099_ride_back" in default_keys and "503099_ride_front" in default_keys, default_keys
        assert not any(k.startswith("503198_") for k in default_keys), default_keys
        assert default_keys.index("503099_ride_back") < default_keys.index("body") \
            < default_keys.index("503099_ride_front"), f"坐骑层序错误: {default_keys}"
        print(f"  ✓ 默认（未记忆）自动叠默认坐骑 503099：{default_keys}")

        off_keys = keys(compose.LookConfig(mount=""))
        assert off_keys == ["shadow", "body"], f"关闭后应只剩主角层: {off_keys}"
        print(f"  ✓ LookConfig(mount='') 关闭坐骑：{off_keys}")

        sel_keys = keys(compose.LookConfig(mount="503198"))
        assert "503198_ride_back" in sel_keys and "503198_ride_front" in sel_keys, sel_keys
        assert not any(k.startswith("503099_") for k in sel_keys), f"切换后不应留默认坐骑: {sel_keys}"
        print(f"  ✓ 切换 503198（朱雀）：{sel_keys}")

        bad_keys = keys(compose.LookConfig(mount="999999"))
        assert "503099_ride_front" in bad_keys, f"失效坐骑 key 应回退默认: {bad_keys}"
        print("  ✓ 失效坐骑 key 回退默认")

        idle_keys = keys(compose.LookConfig(mount="503198"), "idle")
        assert idle_keys == ["shadow", "body"], f"非骑乘动作不叠坐骑: {idle_keys}"
        own = compose.build_stack(mb, "SE", "ride_idle",
                                  compose.LookConfig(mount="503198"), ctx).part_keys
        assert own == ["shadow", "ride_back", "ride_front"], f"坐骑自身不应再叠坐骑: {own}"
        print("  ✓ 非骑乘动作不叠坐骑；坐骑自身不叠坐骑")

        assert compose.effective_mount_key(hero, compose.LookConfig(), ctx) == "503099"
        assert compose.effective_mount_key(hero, compose.LookConfig(mount=""), ctx) == ""
        assert compose.effective_mount_key(hero, compose.LookConfig(mount="503198"), ctx) == "503198"
        assert compose.effective_mount_key(mb, compose.LookConfig(), ctx) == ""
        print("  ✓ effective_mount_key（默认 / 关闭 / 指定 / 坐骑自身）")

        print("== 1b. compose / 渲染：坐骑整组偏移（影子 + 前后层同移） ==")
        look_off = compose.LookConfig(mount="503198", mount_offset=(7, -3))
        st_off = compose.build_stack(hero, "SE", "ride_idle", look_off, ctx)
        mi = st_off.mount_layer_indices
        assert len(mi) == 3, f"坐骑 3 层（shadow/ride_back/ride_front）都应可偏移: {mi}"
        assert set(st_off.fx_offsets) == mi, f"只坐骑层带偏移: {st_off.fx_offsets}"
        assert all(st_off.fx_offsets[i] == (7, -3) for i in mi)
        assert st_off.mount_offset_token == "501001|503198", st_off.mount_offset_token
        assert not any(st_off.flat_mask[i] for i in mi), "坐骑层是普通层（画布对齐）"
        st_zero = compose.build_stack(hero, "SE", "ride_idle",
                                      compose.LookConfig(mount="503198"), ctx)
        assert st_zero.mount_layer_indices and st_zero.fx_offsets == {}, \
            f"偏移 0 时不写 fx_offsets: {st_zero.fx_offsets}"
        st_none = compose.build_stack(hero, "SE", "ride_idle",
                                      compose.LookConfig(mount=""), ctx)
        assert st_none.mount_layer_indices == set() and st_none.mount_offset_token == ""
        print(f"  ✓ build_stack 坐骑层偏移 {mi} = (7,-3)，offset token={st_off.mount_offset_token}")

        # 渲染验证：普通层 offset 生效（第二层蓝块从 (8,8) 平移到 (13,11)）
        rbase = tmp / "render_base.png"
        rmount = tmp / "render_mount.png"
        im = Image.new("RGBA", (20, 20), (0, 0, 0, 0))
        for y in range(8, 12):
            for x in range(8, 12):
                im.putpixel((x, y), (255, 0, 0, 255))
        im.save(rbase)
        im2 = Image.new("RGBA", (20, 20), (0, 0, 0, 0))
        for y in range(8, 12):
            for x in range(8, 12):
                im2.putpixel((x, y), (0, 0, 255, 255))
        im2.save(rmount)
        img0 = composite_layers([rbase, rmount], (0, 0, 20, 20), [False, False],
                                None, full_canvas=True)
        assert img0.getpixel((9, 9)) == (0, 0, 255, 255), "无偏移时坐骑盖住角色"
        img1 = composite_layers([rbase, rmount], (0, 0, 20, 20), [False, False],
                                {1: (5, 3)}, full_canvas=True)
        assert img1.getpixel((9, 9)) == (255, 0, 0, 255), "偏移后露出角色"
        assert img1.getpixel((14, 12)) == (0, 0, 255, 255), "坐骑平移到 (13,11) 起"
        assert img1.getpixel((10, 10)) == (255, 0, 0, 255), "原位蓝块移走，露出红块"
        print("  ✓ composite_layers 普通层偏移生效：蓝块 +5,+3，原位露出红块")

        print("== 2. GUI：穿戴坐骑下拉、切换、关闭、分组记忆 ==")
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(qs_dir))
        QSettings.setDefaultFormat(QSettings.IniFormat)
        app = QApplication.instance() or QApplication([])
        settings = QSettings("MMY", "FrameQuickView")
        settings.clear()
        settings.sync()
        from src.app import MainWindow
        win = MainWindow()
        win.show()
        win._tpl.outfit_merge_max = 2
        try:
            win._on_folder_dropped(tmp)
            app.processEvents()
            win.part_list._select_by_key("GRP:501001")
            _settle(app, win)
            tog = win.anim_view._toggles
            assert tog._mount_combo.isVisible(), "主角组应显示「穿戴坐骑」下拉"
            opts = [tog._mount_combo.itemText(i) for i in range(tog._mount_combo.count())]
            assert opts == ["无", "开明兽", "朱雀"], f"坐骑下拉选项: {opts}"
            assert tog._mount_combo.currentText() == "开明兽", \
                f"未记忆时应回显当前默认坐骑: {tog._mount_combo.currentText()}"
            print("  ✓ 下拉可见，选项 = ['无', '开明兽', '朱雀']，默认回显开明兽")

            # 切到 ride_idle → 切换坐骑到 朱雀
            win._on_action_selected("ride_idle")
            _settle(app, win)
            layers, _fm, _off, keys0 = win._layers_for_current()
            assert any(k.startswith("503099_") for k in keys0), f"默认骑乘应带开明兽: {keys0}"
            idx = tog._mount_combo.findData("503198")
            assert idx > 0, "下拉应有朱雀项"
            tog._mount_combo.setCurrentIndex(idx)
            _settle(app, win)
            layers, _fm, _off, keys1 = win._layers_for_current()
            assert any(k.startswith("503198_") for k in keys1), f"切换后应叠朱雀: {keys1}"
            assert not any(k.startswith("503099_") for k in keys1), f"不应残留开明兽: {keys1}"
            assert settings.value("layering/dressed_mount/501001", "", type=str) == "503198"
            print(f"  ✓ 下拉切换 → 预览叠朱雀，QSettings 记忆 503198: {keys1}")

            # M54b：穿戴下拉屏蔽滚轮（滚轮不应改选项、让右栏滚动）
            from src.ui.anim_view import _NoWheelCombo
            for combo in (tog._fx_combo, tog._wing_combo, tog._mount_combo,
                          tog._body_combo, tog._hair_combo, tog._weapon_combo):
                assert isinstance(combo, _NoWheelCombo), "穿戴下拉应屏蔽滚轮"
            mi_before = tog._mount_combo.currentIndex()
            assert mi_before == idx, f"当前应为朱雀: {mi_before}"
            wev = QWheelEvent(
                QPointF(tog._mount_combo.rect().center()),
                QPointF(tog._mount_combo.mapToGlobal(tog._mount_combo.rect().center())),
                QPoint(0, 0), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                Qt.NoScrollPhase, False)
            tog._mount_combo.wheelEvent(wev)
            assert tog._mount_combo.currentIndex() == mi_before, "滚轮不应改变穿戴选项"
            assert not wev.isAccepted(), "滚轮事件应 ignore，让父滚动区接管"
            print("  ✓ 穿戴下拉屏蔽滚轮：选项不变、事件 ignore 冒泡滚动")

            # M54b：Ctrl+Shift+方向键微调坐骑整组；无特效时 Ctrl+方向键也调坐骑
            win.anim_view.keyPressEvent(QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key_Right,
                Qt.ControlModifier | Qt.ShiftModifier))
            win.anim_view._flush_fx_offset()
            _settle(app, win)
            assert settings.value("layering/mount_offset/501001|503198", "", type=str) == "5,0", \
                settings.value("layering/mount_offset/501001|503198", "", type=str)
            _layers, _fmo, offs, keys_off = win._layers_for_current()
            m_idx = [i for i, k in enumerate(keys_off) if k.startswith("503198_")]
            assert m_idx and all(offs.get(i) == (5, 0) for i in m_idx), \
                f"坐骑层应统一偏移 (5,0): {m_idx} {offs}"
            win.anim_view.keyPressEvent(QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key_Up, Qt.ControlModifier))
            win.anim_view._flush_fx_offset()
            _settle(app, win)
            assert settings.value("layering/mount_offset/501001|503198", "", type=str) == "5,-5"
            _layers, _fmo, offs, keys_off = win._layers_for_current()
            m_idx = [i for i, k in enumerate(keys_off) if k.startswith("503198_")]
            assert m_idx and all(offs.get(i) == (5, -5) for i in m_idx), offs
            print(f"  ✓ Ctrl+Shift+→ / Ctrl+↑ 调坐骑偏移 → (5,-5)，{len(m_idx)} 层同步")

            # 选「无」→ 关闭
            tog._mount_combo.setCurrentIndex(0)
            _settle(app, win)
            layers, _fm, _off, keys2 = win._layers_for_current()
            assert not any("_ride_" in k for k in keys2), f"选无后不应有坐骑层: {keys2}"
            assert settings.value("layering/dressed_mount/501001", "", type=str) == ""
            print(f"  ✓ 选「无」→ 坐骑关闭，QSettings 记忆空串: {keys2}")

            # 另一主角组各自记忆：501002 默认开明兽；切回 501001 恢复「无」
            win.part_list._select_by_key("GRP:501002")
            _settle(app, win)
            assert tog._mount_combo.currentText() == "开明兽", \
                f"另一主角组未记忆应回显默认: {tog._mount_combo.currentText()}"
            idx = tog._mount_combo.findData("503198")
            tog._mount_combo.setCurrentIndex(idx)
            _settle(app, win)
            assert settings.value("layering/dressed_mount/501002", "", type=str) == "503198"

            win.part_list._select_by_key("GRP:501001")
            _settle(app, win)
            assert tog._mount_combo.currentText() == "无", \
                f"切回应恢复关闭: {tog._mount_combo.currentText()}"
            print("  ✓ 不同主角组各自记忆，切回恢复「无」")

            # 坐骑组自身不显示穿戴坐骑下拉
            win.part_list._select_by_key(f"GRP:{ma.key}")
            _settle(app, win)
            assert not tog._mount_combo.isVisible(), "坐骑/非模块化组不应显示穿戴坐骑下拉"
            print("  ✓ 坐骑组自身不显示穿戴坐骑下拉")
        finally:
            win.close()
            settings.clear()
            settings.sync()
        print("\nALL M54 PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(qs_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
