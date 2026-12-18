# -*- coding: utf-8 -*-
"""M46 阶段 1：批量导出多个角色 + 导出格式改成卡片。

测试数据：3 个资源（直接放在扫描目录下）
    503122      E: idle 6 帧 / attack 4 帧；SE: idle 6 帧          （只有 E、SE 两个方向有 attack/…）
    503123      E: idle 6 帧；SE: idle 6 帧 / attack 4 帧
    50103101    body + shadow 两个部件：E: idle 6 帧 / dead 1 帧（全透明占位图）
每个方向的内容位置不同，这样能分辨每一格是哪个方向。

验证：
1. core（不启动界面，且不应带入 PySide6）
   - resolved_names：重名自动加 _2；「只用 ID」
   - plan_units / count_outputs / planned_outputs：和真正导出的文件完全一致
   - run_multi：平铺命名（ID_动作_方向）/ 每个角色一个文件夹 / 展示合集 / 各方向拼一张 / 方向和动作筛选
   - 已存在的文件跳过（只补缺的）、进度单调不回退、取消不留半截文件、单个角色出错不拖累后面
2. 界面
   - 卡片选择器：5 张卡片、默认 GIF、点一下就选中并发信号、选中态样式、和下拉框同名的接口
   - 导出弹窗：格式是卡片，下面一行显示选中格式的说明
   - 批量弹窗：角色清单（全选 / 全不选 / 反选 / 搜索 / 无内容的灰掉）、范围只剩两种、
     方向动作筛选、命名和跳过选项、预计导出数、选项被记住
   - 左栏：visible_group_keys 跟着搜索 / 分类筛选变；「⤓」按钮发信号
   - 主窗口真实流程：用批量弹窗的结果真的写出文件

运行：python tests/test_m46_multi.py
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw

from src.core import compose
from src.core.export import ExportOptions
from src.core.export.batch import plan_combos
from src.core.export.multi import (MultiTarget, count_outputs, filter_combos, plan_units,
                                   planned_outputs, resolved_names, run_multi)
from src.core.scanner import scan_root
from src.core.template import load_templates

assert not any(m.startswith("PySide6") for m in sys.modules), "批量导出核心不应导入 PySide6"

CANVAS = (160, 160)
X0 = {"E": 20, "SE": 80}          # 每个方向的内容水平位置不同（分辨方向用）


def mk(folder: Path, spec: dict, color) -> None:
    """spec = {(方向, 动作): 帧数}；动作名以 dead 开头的画全透明（占位图）。每帧内容向右挪 2px。"""
    for (d, a), n in spec.items():
        ad = folder / d / a
        ad.mkdir(parents=True)
        for k in range(n):
            img = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
            if a != "dead":
                x = X0[d] + k * 2
                ImageDraw.Draw(img).rectangle([x, 40, x + 30, 120], fill=color)
            img.save(ad / f"{k + 1:04d}.png")


def settle(app, cond, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def main():
    tpl = load_templates()[0]
    tmp = Path(tempfile.mkdtemp(prefix="m46_"))
    out = Path(tempfile.mkdtemp(prefix="m46_out_"))                   # 输出放扫描目录外面
    try:
        mk(tmp / "503122", {("E", "idle"): 6, ("E", "attack"): 4, ("SE", "idle"): 6}, (200, 80, 60, 255))
        mk(tmp / "503123", {("E", "idle"): 6, ("SE", "idle"): 6, ("SE", "attack"): 4}, (60, 160, 200, 255))
        mk(tmp / "50103101_body", {("E", "idle"): 6, ("E", "dead"): 1}, (220, 200, 90, 255))
        mk(tmp / "50103101_shadow", {("E", "idle"): 6}, (0, 0, 0, 100))
        r = scan_root(tmp, tpl)
        groups = {g.key: g for g in r.groups}
        ctx = compose.ComposeContext(groups=r.groups, tpl=tpl)
        look = compose.LookConfig()
        targets = []
        for key, name, label in (("503122", "宝箱怪-503122", "503122 · 宝箱怪"),
                                 ("503123", "地精-503123", "503123 · 地精"),
                                 ("50103101", "剑客-50103101", "50103101 · 剑客")):
            g = groups[key]
            targets.append(MultiTarget(key=key, target=g, name=name, short=key, label=label,
                                       combos=plan_combos(g, look, ctx)))
        t1, t2, t3 = targets
        assert t1.combos == [("E", "idle"), ("E", "attack"), ("SE", "idle")], t1.combos
        assert t2.combos == [("E", "idle"), ("SE", "idle"), ("SE", "attack")], t2.combos
        assert ("E", "dead") in t3.combos

        # ---------------- 1. 命名 ----------------
        print("== 1. 命名 ==")
        dup = [MultiTarget("a", None, "甲-501", "501"), MultiTarget("b", None, "甲-501", "501"),
               MultiTarget("c", None, "乙-502", "502")]
        assert resolved_names(dup) == ["甲-501", "甲-501_2", "乙-502"], resolved_names(dup)
        assert resolved_names(dup, short=True) == ["501", "501_2", "502"]
        assert resolved_names([MultiTarget("x", None, 'a:b/c', "a")]) == ["a_b_c"], "文件名里的非法字符要换掉"
        print("  ✓ 重名自动加 _2；只用 ID；非法字符替换")

        # ---------------- 2. 计划 ----------------
        print("== 2. 计划 ==")
        strip = ExportOptions(fmt="strip", background=None, crop_padding=2)
        dirs_o = ExportOptions(fmt="strip", background=None, crop_padding=2, strip_mode="dirs", dirs_frame=1)
        assert filter_combos(t1.combos, {"E"}, None) == [("E", "idle"), ("E", "attack")]
        assert filter_combos(t1.combos, None, {"idle"}) == [("E", "idle"), ("SE", "idle")]
        assert [k for k, _i, _n in plan_units(t1, strip, "all")] == ["each"]
        assert [n for _k, _i, n in plan_units(t1, strip, "showcase")] == [1, 1], "展示合集：每个方向 1 个文件"
        assert [(k, n) for k, _i, n in plan_units(t1, dirs_o, "all")] == [("dirs", 2)], "各方向拼一张：每个动作 1 张"
        assert count_outputs(targets, strip, "all") == 3 + 3 + 2
        assert count_outputs(targets, dirs_o, "all") == 2 + 2 + 2
        assert count_outputs(targets, strip, "all", dirs={"E"}) == 2 + 1 + 2
        assert count_outputs(targets, strip, "all", actions={"attack"}) == 1 + 1
        print(f"  ✓ 每个方向×动作 8 个 / 各方向拼一张 6 张 / 筛选后数量对")

        # ---------------- 3. 平铺 + 每个动作各一个文件 ----------------
        print("== 3. 平铺导出 ==")
        o1 = out / "flat"
        prog = []
        rep = run_multi(targets, ctx, strip, o1, scope="all", flat=True, skip_existing=False,
                        progress=lambda i, n, label: prog.append((i, n, label)))
        # 空帧：50103101 的 E·dead 是全透明占位图 → 跳过；其余 7 个导出
        assert (len(rep.ok), len(rep.skipped), len(rep.failed)) == (7, 1, 0), (rep.summary(), rep.skipped)
        assert rep.skipped[0][0] == "50103101 · 剑客 · E · dead" and "空帧" in rep.skipped[0][1], rep.skipped
        names = sorted(p.name for p in o1.iterdir())
        assert names == sorted([
            "宝箱怪-503122-攻击-E_横条.png", "宝箱怪-503122-待机-E_横条.png",
            "宝箱怪-503122-待机-SE_横条.png",
            "地精-503123-攻击-SE_横条.png", "地精-503123-待机-E_横条.png",
            "地精-503123-待机-SE_横条.png",
            "剑客-50103101-待机_横条.png"]), names
        assert rep.folder == o1
        assert Image.open(o1 / "宝箱怪-503122-待机-E_横条.png").width > Image.open(o1 / "宝箱怪-503122-攻击-E_横条.png").width, \
            "idle 6 帧比 attack 4 帧的横条宽"
        # 进度：单调不回退，最后 = (总数, 总数)
        assert all(prog[i][0] <= prog[i + 1][0] for i in range(len(prog) - 1)), prog
        assert prog[-1][:2] == (8, 8) and all(p[1] == 8 for p in prog), prog[-3:]
        assert prog[0][2].startswith("503122 · 宝箱怪"), prog[0]
        # 计划和实际一致
        planned = planned_outputs(targets, strip, "all", o1, flat=True)
        assert len(planned) == 8 and {p.name for p in planned if p.exists()} == set(names), "计划列出的路径要和真正写出的一致"
        print(f"  ✓ {rep.summary()}；文件名 ID_动作_方向_横条.png；空帧跳过；进度 {prog[0][:2]}→{prog[-1][:2]}")

        # ---------------- 4. 每个角色一个文件夹 / 只用 ID ----------------
        print("== 4. 文件夹 / 只用 ID ==")
        o2 = out / "folder"
        run_multi(targets, ctx, strip, o2, scope="all", flat=False)
        assert sorted(p.name for p in o2.iterdir()) == sorted(["剑客-50103101", "地精-503123", "宝箱怪-503122"])
        assert sorted(p.name for p in (o2 / "宝箱怪-503122").iterdir()) == sorted(
            ["宝箱怪-503122-待机-E_横条.png", "宝箱怪-503122-攻击-E_横条.png",
             "宝箱怪-503122-待机-SE_横条.png"])
        o3 = out / "short"
        run_multi(targets, ctx, strip, o3, scope="all", flat=True, short=True)
        assert "503122-攻击-E_横条.png" in {p.name for p in o3.iterdir()}
        print("  ✓ 每个角色一个文件夹（方向_动作_横条.png）；只用 ID：503122_attack_E_横条.png")

        # ---------------- 5. 各方向拼一张 ----------------
        print("== 5. 各方向拼一张 ==")
        o4 = out / "dirs"
        # 不裁剪：每一格都是整张 160 宽的画布，这样「几个方向就几倍宽」才能直接比较
        dirs_full = ExportOptions(fmt="strip", background=None, crop_padding=None, strip_mode="dirs", dirs_frame=1)
        rep4 = run_multi(targets, ctx, dirs_full, o4, flat=True, short=True)
        n4 = sorted(p.name for p in o4.iterdir())
        assert n4 == sorted(["503122-攻击-全向-帧2.png", "503122-待机-全向-帧2.png",
                             "503123-攻击-全向-帧2.png", "503123-待机-全向-帧2.png",
                             "50103101-待机-全向-帧2.png"]), n4          # 帧号 = dirs_frame + 1 = 2
        assert [x[0] for x in rep4.skipped if "dead" in x[0]], rep4.skipped
        # 503122 idle：E 和 SE 两格；attack 只有 E 一个方向 → 1 格
        # 503122 的 attack 只有 E 方向（资源里没有 SE 的 attack）→ 报告里写明原因；idle 两个方向齐全 → 没有提示
        notes = [(n, why) for n, why in rep4.notes if n.startswith("503122")]
        assert len(notes) == 1 and "attack" in notes[0][0] and "只有 E" in notes[0][1] and "没有 SE" in notes[0][1], rep4.notes
        assert not [n for n, _w in rep4.notes if "idle" in n], "idle 两个方向都有，不该有提示"
        assert "提示 503122" in rep4.details() or "提示 503122 ·" in rep4.details(), rep4.details()
        w_idle = Image.open(o4 / "503122-待机-全向-帧2.png").width
        w_att = Image.open(o4 / "503122-攻击-全向-帧2.png").width
        assert (w_idle, w_att) == (320, 160), f"idle 有 2 个方向、attack 只有 1 个：{w_idle} vs {w_att}"
        print(f"  ✓ {rep4.summary()}；attack 只有 1 个方向 → 1 格，idle 2 个方向 → 2 格")

        # ---------------- 6. 展示合集 + 筛选 ----------------
        print("== 6. 展示合集 / 筛选 ==")
        o5 = out / "show"
        run_multi(targets[:1], ctx, strip, o5, scope="showcase", flat=True, short=True)
        assert sorted(p.name for p in o5.iterdir()) == sorted(["503122-展示-E_横条.png", "503122-展示-SE_横条.png"])
        o6 = out / "filt"
        rep6 = run_multi(targets, ctx, strip, o6, scope="all", flat=True, short=True, dirs={"E"}, actions={"idle"})
        assert sorted(p.name for p in o6.iterdir()) == \
            sorted(["503122-待机_横条.png", "503123-待机_横条.png", "50103101-待机_横条.png"]), sorted(p.name for p in o6.iterdir())
        rep7 = run_multi(targets, ctx, strip, out / "none", scope="all", dirs={"SE"}, actions={"dead"})
        assert len(rep7.skipped) == 3 and not rep7.ok and "没有可导出" in rep7.skipped[0][1], rep7.skipped
        print("  ✓ 展示合集每个方向 1 个；方向 / 动作筛选；筛光了的角色记「没有可导出」")

        # ---------------- 7. 已存在的跳过 ----------------
        print("== 7. 接着做 ==")
        first = sorted(o1.iterdir())[0]
        stamp = {p.name: p.stat().st_mtime_ns for p in o1.iterdir()}
        time.sleep(0.05)
        rep_s = run_multi(targets, ctx, strip, o1, scope="all", flat=True, skip_existing=True)
        assert len(rep_s.ok) == 0 and sum("已存在" in why for _n, why in rep_s.skipped) == 7, rep_s.summary()
        assert {p.name: p.stat().st_mtime_ns for p in o1.iterdir()} == stamp, "跳过的文件不应被重写"
        first.unlink()                                             # 删掉一个 → 只补这一个
        rep_s2 = run_multi(targets, ctx, strip, o1, scope="all", flat=True, skip_existing=True)
        assert len(rep_s2.ok) == 1 and rep_s2.ok[0][1].name == first.name, (rep_s2.summary(), rep_s2.ok)
        # 各方向拼一张也能跳过
        rep_s3 = run_multi(targets, ctx, dirs_o, o4, flat=True, short=True, skip_existing=True)
        assert not rep_s3.ok and sum("已存在" in why for _n, why in rep_s3.skipped) == 5
        print("  ✓ 跳过已存在的（不重写）；删掉一个只补这一个；各方向拼一张同样支持")

        # ---------------- 8. 取消 / 出错 ----------------
        print("== 8. 取消 / 出错 ==")
        for limit in (0, 2, 7, 15, 30):
            shutil.rmtree(out / "cancel", ignore_errors=True)
            n = {"n": 0}

            def stop():
                n["n"] += 1
                return n["n"] > limit
            rc = run_multi(targets, ctx, strip, out / "cancel", scope="all", flat=True, should_stop=stop)
            assert rc.cancelled or limit >= 30, (limit, rc.summary())
            for f in (out / "cancel").rglob("*.png"):
                Image.open(f).load()                               # 半截文件会在这里报错
        calls = []

        def look_for(t):
            calls.append(t.key)
            if t.key == "503123":
                raise RuntimeError("模拟：这个角色的叠层出错")
            return compose.LookConfig()
        rf = run_multi(targets, ctx, strip, out / "err", scope="all", flat=True, look_for=look_for)
        assert [x[0] for x in rf.failed] == ["503123 · 地精"] and "模拟" in rf.failed[0][1], rf.failed
        assert len(rf.ok) == 4, f"另外两个角色照常导出（3 + 1）: {rf.summary()}"
        print("  ✓ 在 5 个位置取消：已写的都完整；一个角色出错，其余照常")

        # ---------------- 9. 卡片选择器 ----------------
        print("== 9. 卡片选择器 ==")
        from PySide6.QtCore import QPoint, QSettings, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance() or QApplication([])
        import src.app as appmod
        from src.ui.card_picker import CardPicker
        from src.ui.export_dialog import ExportDialog
        from src.ui.multi_export_dialog import MultiExportDialog

        cp = CardPicker()
        for text, data in (("A", "a"), ("B", "b"), ("C", "c")):
            cp.addItem(text, data, desc=f"{text}说明", tip=f"{text}的完整说明")
        cp.show()
        got = []
        cp.currentIndexChanged.connect(got.append)
        assert cp.count() == 3 and cp.currentData() == "a" and cp.currentIndex() == 0, "默认选中第一张"
        assert cp.card(0).property("sel") == "true" and cp.card(1).property("sel") == "false"
        QTest.mouseClick(cp.card(1), Qt.LeftButton)
        assert cp.currentData() == "b" and got == [1], (cp.currentData(), got)
        assert cp.card(1).property("sel") == "true" and cp.card(0).property("sel") == "false", "选中态要跟着换"
        QTest.mouseClick(cp.card(1), Qt.LeftButton)
        assert got == [1], "再点已选中的卡片不重复发信号"
        cp.setCurrentIndex(2)
        assert cp.currentData() == "c" and cp.currentTip() == "C的完整说明" and cp.currentText() == "C"
        assert cp.findData("b") == 1 and cp.findData("zzz") == -1 and cp.itemText(0) == "A"
        cp.setCurrentIndex(99)
        assert cp.currentIndex() == 2, "越界忽略"
        print("  ✓ 默认第一张 / 点一下选中并发信号 / 选中态 / 同下拉框的接口")

        ini = out / "settings.ini"                                  # 设置隔离（不碰注册表）
        appmod.QSettings = lambda *a, **k: QSettings(str(ini), QSettings.IniFormat)
        settings = QSettings(str(ini), QSettings.IniFormat)
        warned = []
        QMessageBox.warning = staticmethod(lambda *a, **k: warned.append(a[2] if len(a) > 2 else ""))
        # 任何「询问」弹窗都是模态的：测试里没人点就会一直卡住。改成「出现就立刻报错」，变成明确的失败而不是挂起
        asked = []

        def _no_question(*a, **k):
            asked.append(a[2] if len(a) > 2 else "")
            raise AssertionError(f"测试里不应弹出询问窗口：{asked[-1][:60]}")
        QMessageBox.question = staticmethod(_no_question)

        d0 = ExportDialog(None, name="x", subtitle="E · idle", layers="层", fps=12, default_dir=out / "dd",
                          rel_path="x/E_idle", settings=settings, direction="E", action="idle")
        d0.show()
        app.processEvents()
        assert isinstance(d0.fmt, CardPicker) and d0.fmt.count() == 5
        assert [d0.fmt.itemData(i) for i in range(5)] == ["gif", "apng", "webp", "pngseq", "strip"]
        assert d0._fmt_desc.text() == d0.fmt.currentTip() and "GIF" in d0._fmt_desc.text()
        QTest.mouseClick(d0.fmt.card(4), Qt.LeftButton)                # 点「横条图」卡片
        assert d0.fmt.currentData() == "strip" and "横条图" in d0._fmt_desc.text()
        assert d0.strip_mode.isVisibleTo(d0), "点卡片和选下拉框一样触发联动"
        print("  ✓ 导出弹窗：格式是 5 张卡片，点「横条图」就切换，下面显示它的说明")

        # ---------------- 10. 批量弹窗 ----------------
        print("== 10. 批量导出弹窗 ==")
        empty = MultiTarget("zz", None, "999_空的", "999", "999 · 空的", combos=[])
        kw = dict(targets=targets + [empty], tpl_dirs=list(tpl.directions), tpl_actions=list(tpl.actions),
                  fps=12, default_dir=out / "bd", settings=settings, frame_index=0)
        d = MultiExportDialog(None, **kw)
        d.show()
        app.processEvents()
        side = d._side
        assert d.windowTitle() == "批量导出多个角色"
        assert [t.key for t in d.selected_targets()] == ["503122", "503123", "50103101"], "默认全选（按传入顺序）；无内容的不算"
        assert not (side._items[3].flags() & Qt.ItemIsEnabled), "没有可导出内容的灰掉"
        assert "已选 3 / 3" in side.count_label.text(), side.count_label.text()
        # 范围：只剩两种
        assert not d._scope_radios["current"].isVisibleTo(d) and not d._scope_radios["direction"].isVisibleTo(d)
        assert d.scope() == "all" and d._scope_radios["showcase"].isEnabled()
        assert "每个方向×动作各导出 1 个文件" in d._scope_radios["all"].text()
        # 默认值
        assert d.flat() is True and d.short_names() is False and d.skip_existing() is False
        assert d.dirs_filter() is None and d.actions_filter() is None
        assert "已选 3 个角色 · 预计导出" in d._sub_lbl.text(), d._sub_lbl.text()
        # 选格式 → 预计数量和例子文件名跟着变
        d.fmt.setCurrentIndex(d.fmt.findData("strip"))
        assert f"预计导出 {count_outputs(targets, d.options(), d.scope())} 个文件" in d._sub_lbl.text(), d._sub_lbl.text()
        assert "文件名例如：宝箱怪-503122-待机-E_横条.png" in d.path_note.text(), d.path_note.text()
        d._name_radios["id"].setChecked(True)
        assert "文件名例如：503122-待机-E_横条.png" in d.path_note.text()
        d._layout_radios["folder"].setChecked(True)
        assert "每个角色一个文件夹" in d.path_note.text()
        d._layout_radios["flat"].setChecked(True)
        # 按方向排：展示合集不适用，选着它会退回
        d._scope_radios["showcase"].setChecked(True)
        assert d.scope() == "showcase"
        d.strip_mode.setCurrentIndex(d.strip_mode.findData("dirs"))
        assert d.scope() == "all" and not d._scope_radios["showcase"].isEnabled(), "按方向排：展示合集灰掉并退回"
        assert "各方向的同一帧拼在一起" in d._scope_radios["all"].text()
        assert d.options().strip_mode == "dirs" and d.options().tag == ""
        d.strip_mode.setCurrentIndex(d.strip_mode.findData("frames"))
        # 弹窗：「各方向拼一张」时写清楚这个动作缺哪些方向（用 3 个方向、attack 只有 NW、SE 的例子）
        from src.ui.export_dialog import ExportDialog as _ED
        combos_demo = [(dd, "idle") for dd in ("E", "NW", "SE")] + [("NW", "attack"), ("SE", "attack")]
        dd0 = _ED(None, name="x", subtitle="s", layers="l", fps=12, default_dir=out / "dd", rel_path="x/NW_attack",
                  settings=settings, direction="NW", action="attack", scopes={"direction": 2, "all": 5},
                  combos=combos_demo, describe=lambda a, b: (8, "层"))
        dd0.fmt.setCurrentIndex(dd0.fmt.findData("strip"))
        dd0.strip_mode.setCurrentIndex(dd0.strip_mode.findData("dirs"))
        txt = dd0._scope_radios["current"].text()
        assert "2 个方向：NW、SE；缺 E" in txt, txt
        dd0.act_combo.setCurrentIndex(dd0.act_combo.findData("idle"))
        assert "缺" not in dd0._scope_radios["current"].text() and "3 个方向：E、NW、SE" in dd0._scope_radios["current"].text(), \
            dd0._scope_radios["current"].text()
        # 清单操作
        side.select_none()
        assert d.selected_targets() == [] and "预计导出 0" in d._sub_lbl.text() and "还没有勾选角色" in d.path_note.text()
        d.accept()
        assert warned and "勾选要导出的角色" in warned[-1] and d.result() == 0, "一个角色都没勾选不能导出"
        side.invert()
        assert [t.key for t in d.selected_targets()] == ["503122", "503123", "50103101"], "反选不会勾上无内容的"
        side.search.setText("地精")
        assert side.visible_count() == 1 and "搜索显示 1" in side.count_label.text()
        side.select_none()                                           # 只对看得见的生效
        assert [t.key for t in d.selected_targets()] == ["503122", "50103101"]
        side.search.setText("")
        side.select_all()
        assert len(d.selected_targets()) == 3
        # 筛选：取消一个方向 / 动作
        d._dir_checks["SE"].setChecked(False)
        assert d.dirs_filter() == set(tpl.directions) - {"SE"}
        for cb in d._dir_checks.values():
            cb.setChecked(False)
        warned.clear()
        d.accept()
        assert warned and "至少各勾选一个" in warned[-1], "方向全不选不能导出"
        for cb in d._dir_checks.values():
            cb.setChecked(True)
        assert d.dirs_filter() is None
        # 记住
        d._layout_radios["folder"].setChecked(True)
        d._name_radios["id"].setChecked(True)
        d._skip_chk.setChecked(True)
        d._act_checks["dead"].setChecked(False)
        d.dir_edit.setText(str(out / "mem"))
        d.accept()
        assert d.result() == 1
        d2 = MultiExportDialog(None, **kw)
        assert d2.flat() is False and d2.short_names() is True and d2.skip_existing() is True
        assert d2.actions_filter() == set(tpl.actions) - {"dead"}, "上次取消勾选的动作被记住"
        assert Path(d2.dir_edit.text()) == out / "mem", "输出位置也被记住"
        print("  ✓ 清单全选/全不选/反选/搜索/灰掉；范围两种；筛选；命名；预计数量；选项被记住")

        # ---------------- 11. 主窗口真实流程 ----------------
        print("== 11. 主窗口 ==")
        settings.remove("multi")                                     # 前面的弹窗保存过设置，清掉免得影响下面的默认值
        settings.remove("export")
        settings.sync()
        win = appmod.MainWindow()
        try:
            win._on_folder_dropped(tmp)
            settle(app, lambda: False, 0.5)
            keys = win.part_list.visible_group_keys()
            assert sorted(keys) == sorted(["503122", "503123", "50103101"]), keys
            win.part_list.filter_edit.setText("503123")
            assert win.part_list.visible_group_keys() == ["503123"], "跟着搜索筛选变"
            win.part_list.filter_edit.setText("")
            # ⚠ 点「⤓」会让主窗口真的打开批量弹窗（模态，要等人点按钮才返回），测试里没人点就会一直卡住。
            # 所以先把主窗口用的弹窗换成「立刻取消」的假弹窗，再点按钮；同时确认弹窗收到的清单是对的
            fired, opened = [], []

            class AutoCancel(MultiExportDialog):
                def exec(self):
                    opened.append([t.key for t in self.selected_targets()])
                    return 0                                   # 0 = 用户点了「取消」
            real_dialog = appmod.MultiExportDialog
            appmod.MultiExportDialog = AutoCancel
            try:
                win.part_list.batch_export_requested.connect(lambda: fired.append(1))
                win.part_list.batch_btn.click()
            finally:
                appmod.MultiExportDialog = real_dialog
            assert fired == [1], "「⤓」按钮发信号"
            assert len(opened) == 1 and sorted(opened[0]) == sorted(keys), f"按钮打开的弹窗应带入左栏当前全部资源: {opened}"
            # 左栏筛选后再点：只带入筛选出来的
            opened.clear()
            win.part_list.filter_edit.setText("503123")
            appmod.MultiExportDialog = AutoCancel
            try:
                win.part_list.batch_btn.click()
            finally:
                appmod.MultiExportDialog = real_dialog
            win.part_list.filter_edit.setText("")
            assert opened == [["503123"]], f"筛选后只带入筛选出来的: {opened}"
            mts = win._multi_targets(keys)
            assert [m.key for m in mts] == keys and all(m.combos for m in mts), [(m.key, m.combos) for m in mts]
            assert mts[0].short == mts[0].key or mts[0].short
            print(f"  ✓ 左栏筛选 → 清单：{[m.label for m in mts]}")

            win._settings.setValue("export/out_dir", str(out / "ui"))
            dlg = MultiExportDialog(None, targets=mts, tpl_dirs=list(tpl.directions),
                                    tpl_actions=list(tpl.actions), fps=12, default_dir=out / "ui",
                                    settings=win._settings)
            dlg.fmt.setCurrentIndex(dlg.fmt.findData("strip"))
            dlg._name_radios["id"].setChecked(True)
            dlg._layout_radios["flat"].setChecked(True)
            dlg.dir_edit.setText(str(out / "ui"))
            dlg.crop.setChecked(True)
            got = {}

            def on_done(rep):
                got["rep"] = rep
                win._close_batch_progress()
            win._on_batch_done = on_done
            win._start_multi_export(dlg, tmp)
            assert settle(app, lambda: "rep" in got, 60), "批量导出应在 60 秒内结束"
            files = sorted(p.name for p in (out / "ui").iterdir())
            assert len(files) == count_outputs(dlg.selected_targets(), dlg.options(), dlg.scope()) - 1, files   # 少的 1 个是空帧占位
            assert "503122-攻击-E_横条.png" in files and "503123-攻击-SE_横条.png" in files, files
            assert got["rep"].folder == out / "ui"
            print(f"  ✓ 真实导出：{got['rep'].summary()}，{len(files)} 个文件平铺在输出目录")

            # 再导出一次并勾「跳过已存在」：一个都不重做
            got.clear()
            dlg2 = MultiExportDialog(None, targets=mts, tpl_dirs=list(tpl.directions),
                                     tpl_actions=list(tpl.actions), fps=12, default_dir=out / "ui",
                                     settings=win._settings)
            dlg2.fmt.setCurrentIndex(dlg2.fmt.findData("strip"))
            dlg2._name_radios["id"].setChecked(True)
            dlg2._layout_radios["flat"].setChecked(True)
            dlg2._skip_chk.setChecked(True)
            dlg2.dir_edit.setText(str(out / "ui"))
            win._start_multi_export(dlg2, tmp)
            assert settle(app, lambda: "rep" in got, 60)
            assert len(got["rep"].ok) == 0 and sum("已存在" in w for _n, w in got["rep"].skipped) == len(files)
            print("  ✓ 勾「跳过已存在」再导出：一个都不重做")
        finally:
            win.close()

        print("\nALL M46 MULTI PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(out, ignore_errors=True)


if __name__ == "__main__":
    main()
