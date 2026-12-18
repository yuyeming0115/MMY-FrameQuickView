# -*- coding: utf-8 -*-
"""M45 导出再优化：标注字号 / 横条图「各方向拼一张」/ 导出弹窗里直接换方向和动作。

验证：
1. core（不启动界面，且不应带入 PySide6）
   - 标注字号：默认 12；字号越大标签越大；放大 2× 时 12px ≈ 1× 时 24px（字等比变大）；留白跟着字号变
   - 方向名：英文代号 / 中文罗盘名
   - 各方向拼一张（run_dirs_strips）：每个动作 1 张；方向按模板顺序从左到右；每一格正是该方向的那一帧；
     取第 N 帧（换帧号画面不同）；某方向没有这一帧 → 那一格跳过并写明原因；空帧跳过；
     标注标的是方向名（每一格都标）；取消不留半截文件；文件名 动作_全向_帧N.png
2. 界面
   - 弹窗：「方向 / 动作」下拉框能直接换；说明文字（帧数、叠层）、范围里的数字、合集可勾选的动作、
     文件名都跟着变；换方向时尽量保持原来的动作
   - 弹窗：横条图才出现「横条排法」；「按方向排」才出现「取哪一帧」（默认 = 预览当前帧）；
     这时「当前方向全部动作」「展示合集」灰掉，原来选着它们会退回「当前动画」
   - 弹窗：字号、横条排法被记住；没勾标注时字号灰掉
   - 主窗口真实流程：弹窗里换了方向/动作后，导出的就是换了之后的；「各方向拼一张」真的写出文件

运行：python tests/test_m45_dirs_strip.py
"""
import dataclasses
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
from src.core.export import ExportOptions, export_frames
from src.core.export.batch import (_frame_at, dirs_path, plan_combos, plan_dirs_groups,
                                   planned_dirs_paths, run_dirs_strips)
from src.core.export.label import DIR_ZH, cjk_font_available, direction_label
from src.core.scanner import scan_root
from src.core.template import load_templates

assert not any(m.startswith("PySide6") for m in sys.modules), "导出核心不应导入 PySide6"

CANVAS = (160, 160)
NAME = "女侠客-501521005"
SE_SHIFT = 40          # SE 方向的内容比 E 方向向右偏这么多像素（这样两个方向的画面不同，才能验证顺序和取帧）


def make_part(folder: Path, box, color, step: int = 1) -> None:
    """一个部件：E 和 SE 两个方向（SE 整体右移 SE_SHIFT）；idle 6 帧、attack 4 帧；
    SE 另有 dead 1 帧，全透明（占位图）。每一帧内容向右挪 step 像素（这样每一帧的画面都不同）。"""
    for d in ("E", "SE"):
        shift = SE_SHIFT if d == "SE" else 0
        num = 1
        acts = [("idle", 6), ("attack", 4)] + ([("dead", 1)] if d == "SE" else [])
        for a, n in acts:
            ad = folder / d / a
            ad.mkdir(parents=True)
            for k in range(n):
                img = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
                if a != "dead":
                    x0, y0, x1, y1 = box
                    ImageDraw.Draw(img).rectangle(
                        [x0 + shift + k * step, y0, x1 + shift + k * step - 1, y1 - 1], fill=color)
                img.save(ad / f"{num + k:04d}.png")
            num += n


def blank_frames(n: int) -> list[Image.Image]:
    return [Image.new("RGBA", (100, 60), (0, 0, 0, 0)) for _ in range(n)]


def ink_box(img: Image.Image, region=None):
    a = img.convert("RGBA").getchannel("A")
    return (a.crop(region) if region else a).getbbox()


def settle(app, cond, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def main():
    tpl = load_templates()[0]
    tmp = Path(tempfile.mkdtemp(prefix="m45d_"))
    out = Path(tempfile.mkdtemp(prefix="m45d_out_"))                # 输出放扫描目录外面
    try:
        # ---------------- 1. 标注字号 ----------------
        print("== 1. 标注字号 ==")
        base = ExportOptions(fmt="pngseq", background=None, crop_padding=None, label_text="attack")
        assert base.label_size == 12, "默认字号应是 12（和以前一样大）"

        def label_extent(opts, name):
            export_frames(blank_frames(1), out / name, opts)
            b = ink_box(Image.open(out / name / f"{name}_0001.png"))
            return b[2] - b[0], b[3] - b[1]
        w12, h12 = label_extent(base, "s12")
        w24, h24 = label_extent(dataclasses.replace(base, label_size=24), "s24")
        w2x, h2x = label_extent(dataclasses.replace(base, scale=2), "s12x2")
        assert w24 > w12 and h24 > h12, f"字号越大标签越大: 12px={w12}×{h12} 24px={w24}×{h24}"
        assert (w2x, h2x) == (w24, h24), f"放大 2× 时 12px 应和 1× 的 24px 一样大: {(w2x, h2x)} vs {(w24, h24)}"
        print(f"  ✓ 默认 12px；12px={w12}×{h12}，24px={w24}×{h24}；放大 2× 时 12px 等同 24px")

        # ---------------- 2. 方向名 ----------------
        print("== 2. 方向名 ==")
        assert direction_label("SE", "en") == "SE" and direction_label("XX", "zh") == "XX"
        if cjk_font_available():
            assert direction_label("SE", "zh") == "东南" and direction_label("N", "zh") == "北"
        assert set(tpl.directions) <= set(DIR_ZH), "模板里每个方向都应有中文名"
        print("  ✓ 英文代号 / 中文罗盘名；模板里每个方向都有中文名")

        # ---------------- 3. 各方向拼一张 ----------------
        print("== 3. 各方向拼一张 ==")
        scan = tmp / "501521005_女侠客_部件"
        make_part(scan / "501521005_shadow", (40, 130, 90, 138), (0, 0, 0, 100))
        make_part(scan / "501521005_body", (55, 40, 85, 129), (200, 80, 60, 255))
        make_part(scan / "501031005_weapon", (30, 70, 55, 80), (220, 200, 90, 255), 2)
        make_part(scan / "501031005_shadow", (25, 130, 55, 136), (0, 0, 0, 90), 2)
        r = scan_root(scan, tpl)
        grp = r.groups[0]
        ctx = compose.ComposeContext(groups=r.groups, tpl=tpl)
        look = compose.LookConfig()
        all_items = plan_combos(grp, look, ctx)
        assert all_items == [("E", "idle"), ("E", "attack"), ("SE", "idle"), ("SE", "attack"), ("SE", "dead")]
        assert plan_dirs_groups(all_items) == [("idle", ["E", "SE"]), ("attack", ["E", "SE"]), ("dead", ["SE"])]
        assert dirs_path(out, NAME, "idle", 3, "png").name == "女侠客-501521005-待机-全向-帧3.png"
        assert [p.name for p in planned_dirs_paths(all_items, out, NAME, "png", 3)] == \
            ["女侠客-501521005-待机-全向-帧3.png", "女侠客-501521005-攻击-全向-帧3.png",
             "女侠客-501521005-死亡-全向-帧3.png"]

        # 不裁剪、不留间距：整条的宽 = 方向数 × 画布宽，第 k 格就是第 k 个方向的画面
        raw = ExportOptions(fmt="strip", background=None, crop_padding=None, dirs_frame=2)
        rep = run_dirs_strips(grp, all_items, look, ctx, raw, out / "d", NAME)
        # dead 动作只有 1 帧：取第 3 帧时 SE 那一格跳过，整张 dead 也就没有可拼的方向 → 记 2 条
        assert (len(rep.ok), len(rep.skipped), len(rep.failed)) == (2, 2, 0), rep.summary()
        assert rep.skipped[0][0] == "SE · dead" and "只有 1 帧，没有第 3 帧" in rep.skipped[0][1], rep.skipped
        assert rep.skipped[1][0].startswith("dead") and "没有一个方向" in rep.skipped[1][1], rep.skipped
        # 取第 1 帧时 dead 有帧但全透明（占位图）→ 跳过并写明「空帧」
        rep_b = run_dirs_strips(grp, [("SE", "dead")], look, ctx,
                                ExportOptions(fmt="strip", background=None, crop_padding=None, dirs_frame=0),
                                out / "blank", NAME)
        assert not rep_b.ok and "空帧" in rep_b.skipped[0][1], rep_b.skipped
        files = sorted(p.name for p in (out / "d" / NAME).iterdir())
        assert files == sorted(["女侠客-501521005-攻击-全向-帧3.png",
                                "女侠客-501521005-待机-全向-帧3.png"]), files
        strip = Image.open(out / "d" / NAME / "女侠客-501521005-待机-全向-帧3.png").convert("RGBA")
        assert strip.size == (2 * 160, 160), strip.size
        e_img, why = _frame_at(grp, "E", "idle", 2, look, ctx, True, None)
        se_img, why2 = _frame_at(grp, "SE", "idle", 2, look, ctx, True, None)
        assert e_img is not None and se_img is not None, (why, why2)
        assert strip.crop((0, 0, 160, 160)).tobytes() == e_img.convert("RGBA").tobytes(), "第 1 格应是 E 方向的第 3 帧"
        assert strip.crop((160, 0, 320, 160)).tobytes() == se_img.convert("RGBA").tobytes(), "第 2 格应是 SE 方向的第 3 帧"
        assert e_img.tobytes() != se_img.tobytes(), "两个方向的画面应不同（测试数据本身要能区分）"
        e0, _ = _frame_at(grp, "E", "idle", 0, look, ctx, True, None)
        assert e0.tobytes() != e_img.tobytes(), "第 1 帧和第 3 帧画面应不同（帧号真的生效）"
        print(f"  ✓ {rep.summary()}；文件名 动作_全向_帧N；方向按模板顺序；每一格正是该方向的第 3 帧")

        # 裁剪：各格共用一个裁剪框 → 每格一样大，宽 = 2 × 格宽
        rep_c = run_dirs_strips(grp, all_items, look, ctx,
                                ExportOptions(fmt="strip", background=None, crop_padding=4, dirs_frame=0),
                                out / "c", NAME)
        info = rep_c.ok[0][2]
        assert info["strip"] is True and info["size"][0] % 2 == 0 and info["size"][1] < 160, info
        assert Image.open(rep_c.ok[0][1]).size == tuple(info["size"])
        print(f"  ✓ 按内容裁剪：整条 {info['size']}，每格一样大")

        # 帧号超出：attack 只有 4 帧，取第 5 帧 → attack 跳过并写明原因；idle 有 6 帧照常出
        rep_o = run_dirs_strips(grp, all_items, look, ctx,
                                ExportOptions(fmt="strip", background=None, crop_padding=None, dirs_frame=4),
                                out / "o", NAME)
        assert [x[0] for x in rep_o.ok] == ["idle · 全向 · 帧5"], rep_o.ok
        reasons = " ".join(why for _n, why in rep_o.skipped)
        assert "只有 4 帧，没有第 5 帧" in reasons, reasons
        assert any(n.startswith("attack") and "没有一个方向" in w for n, w in rep_o.skipped), rep_o.skipped
        print("  ✓ 帧号超出：那一格 / 那一张跳过并写明「只有 4 帧，没有第 5 帧」")

        # 标注：每一格标方向名（位置在左上，不盖到内容）
        lab = dataclasses.replace(raw, label_lang="en")
        run_dirs_strips(grp, all_items, look, ctx, lab, out / "l", NAME, labels=True)
        ls = Image.open(out / "l" / NAME / "女侠客-501521005-待机-全向-帧3.png").convert("RGBA")
        assert ls.tobytes() != strip.tobytes(), "标注后画面应不同"
        c0, c1 = ls.crop((0, 0, 160, 160)), ls.crop((160, 0, 320, 160))
        u0, u1 = strip.crop((0, 0, 160, 160)), strip.crop((160, 0, 320, 160))
        assert ink_box(c0, (0, 0, 50, 24)) is not None and ink_box(c1, (0, 0, 50, 24)) is not None, "每一格都应有标签"
        assert c0.crop((0, 0, 50, 24)).tobytes() != c1.crop((0, 0, 50, 24)).tobytes(), "E 和 SE 的标签文字应不同"
        assert c0.crop((50, 30, 160, 160)).tobytes() == u0.crop((50, 30, 160, 160)).tobytes(), "标签之外不应改动"
        big = dataclasses.replace(lab, label_size=24)
        run_dirs_strips(grp, all_items, look, ctx, big, out / "l24", NAME, labels=True)
        b24 = ink_box(Image.open(out / "l24" / NAME / "女侠客-501521005-待机-全向-帧3.png").crop((0, 0, 50, 40)))
        b12 = ink_box(c0, (0, 0, 50, 40))
        assert (b24[2] - b24[0]) > (b12[2] - b12[0]), "字号 24 的标签应比 12 的大"
        print("  ✓ 标注标的是方向名（E / SE），每一格都有；字号生效；标签之外不动")

        # 取消：不留半截文件（在不同位置喊停，已写出的都得是能完整读出来的 PNG）
        for limit in (0, 1, 4, 9, 14):                     # 完整跑一遍大约 20 次「要不要停」检查，这几个位置都在中途
            shutil.rmtree(out / "x", ignore_errors=True)
            n = {"n": 0}

            def stop():
                n["n"] += 1
                return n["n"] > limit
            rep_x = run_dirs_strips(grp, all_items, look, ctx, raw, out / "x", NAME, should_stop=stop)
            assert rep_x.cancelled, limit
            for f in (out / "x").rglob("*.png"):
                Image.open(f).load()                       # 半截文件会在这里报错
        print("  ✓ 在 5 个不同位置取消：已写的图都完整")

        # ---------------- 4. 界面：弹窗 ----------------
        print("== 4. 导出弹窗 ==")
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QDialog
        app = QApplication.instance() or QApplication([])
        import src.app as appmod
        from src.ui.export_dialog import ExportDialog

        ini = out / "settings.ini"                                  # 设置隔离（不碰注册表）
        appmod.QSettings = lambda *a, **k: QSettings(str(ini), QSettings.IniFormat)
        settings = QSettings(str(ini), QSettings.IniFormat)
        frames_of = {"idle": 6, "attack": 4, "dead": 1}

        def describe(d, a):
            return frames_of[a], f"层-{d}-{a}"
        e_actions = [c[1] for c in all_items if c[0] == "E"]
        kw = dict(name="x", subtitle="E · idle · 6 帧", layers="层-E-idle", fps=12, default_dir=out / "dd",
                  rel_path=f"{NAME}/{NAME}-待机", settings=settings, direction="E", action="idle",
                  scopes={"direction": 2, "all": 5}, showcase_actions=e_actions,
                  combos=all_items, describe=describe, frame_index=2)

        d = ExportDialog(None, **kw)
        d.show()
        app.processEvents()
        assert d.direction() == "E" and d.action() == "idle"
        assert [d.dir_combo.itemText(i) for i in range(d.dir_combo.count())] == ["E", "SE"]
        assert [d.act_combo.itemText(i) for i in range(d.act_combo.count())] == ["idle", "attack"]
        assert d.dirs_frame.value() == 3, "默认取预览当前帧（第 3 帧）"
        # 换动作
        d.act_combo.setCurrentIndex(d.act_combo.findData("attack"))
        assert d.action() == "attack"
        assert "E · attack · 4 帧" in d._sub_lbl.text(), d._sub_lbl.text()
        assert "层-E-attack" in d._layer_lbl.text(), d._layer_lbl.text()
        assert d.dirs_frame.maximum() == 4, "取哪一帧不应超过这个动画的帧数"
        assert d.output_path().name == "女侠客-501521005-攻击.gif", d.output_path()
        assert "当前动画（E · attack）" in d._scope_radios["current"].text()
        assert "女侠客-501521005-攻击.gif" in d.path_note.text()
        # 换方向：动作尽量保持；这个方向多了一个 dead
        d.dir_combo.setCurrentIndex(d.dir_combo.findData("SE"))
        assert d.direction() == "SE" and d.action() == "attack", (d.direction(), d.action())
        assert [d.act_combo.itemText(i) for i in range(d.act_combo.count())] == ["idle", "attack", "dead"]
        assert set(d._sc_checks) == {"idle", "attack", "dead"}, "展示合集可勾选的动作应跟着方向变"
        assert "SE，3 个文件" in d._scope_radios["direction"].text(), d._scope_radios["direction"].text()
        assert d.output_path().name == "女侠客-501521005-攻击.gif"
        d.act_combo.setCurrentIndex(d.act_combo.findData("dead"))
        assert d.dirs_frame.maximum() == 1
        d.dir_combo.setCurrentIndex(d.dir_combo.findData("E"))              # E 没有 dead → 退回第一个动作
        assert d.action() == "idle", d.action()
        print("  ✓ 方向 / 动作下拉框：说明 / 叠层 / 范围数字 / 合集动作 / 文件名都跟着变；换方向尽量保持动作")

        # 横条排法
        d.fmt.setCurrentIndex(d.fmt.findData("gif"))
        assert not d._strip_mode_label.isVisibleTo(d) and not d.dirs_frame.isVisibleTo(d)
        d._scope_radios["showcase"].setChecked(True)
        assert d.scope() == "showcase"
        d.fmt.setCurrentIndex(d.fmt.findData("strip"))
        assert d._strip_mode_label.isVisibleTo(d) and d.strip_mode.isVisibleTo(d), "选了横条图才出现「横条排法」"
        assert not d.dirs_frame.isVisibleTo(d), "「按帧排」不需要选帧"
        assert d.options().tag == "_横条" and d.options().strip_mode == "frames"
        d.strip_mode.setCurrentIndex(d.strip_mode.findData("dirs"))
        assert d.dirs_frame.isVisibleTo(d) and d._dirs_frame_label.isVisibleTo(d), "「按方向排」才出现「取哪一帧」"
        d.dirs_frame.setValue(3)          # 前面切到 dead（只有 1 帧）时被压到了 1，这里设回第 3 帧
        assert not d._scope_radios["direction"].isEnabled() and not d._scope_radios["showcase"].isEnabled()
        assert d.scope() == "current", "原来选着展示合集：按方向排时退回「当前动画」"
        assert d._scope_radios["current"].text().startswith("当前动作的各方向（idle，2 个方向"), \
            d._scope_radios["current"].text()
        assert "整个角色（每个动作 1 张，3 张图）" in d._scope_radios["all"].text(), d._scope_radios["all"].text()
        assert d.sc_label.text() == "标出方向名"
        o = d.options()
        assert (o.strip_mode, o.dirs_frame, o.tag, o.label_text) == ("dirs", 2, "", "")
        assert d.output_path().name == "女侠客-501521005-待机-全向-帧3.png", d.output_path()
        d.dirs_frame.setValue(5)
        assert d.options().dirs_frame == 4 and d.output_path().name == "女侠客-501521005-待机-全向-帧5.png"
        d._scope_radios["all"].setChecked(True)
        assert "共 3 个文件" in d.path_note.text(), d.path_note.text()
        d.strip_mode.setCurrentIndex(d.strip_mode.findData("frames"))
        assert d._scope_radios["direction"].isEnabled() and d._scope_radios["showcase"].isEnabled(), "切回按帧排：恢复"
        assert d.sc_label.text() == "标出动作名"
        print("  ✓ 横条排法：按方向排时出现「取哪一帧」，范围里不适用的灰掉，文件名 动作_全向_帧N")

        # 字号大于留白：提示会盖到角色（不拦着）
        d.fmt.setCurrentIndex(d.fmt.findData("gif"))
        d.sc_label.setChecked(True)
        d.pad.setValue(8)
        d.label_size.setValue(24)
        assert d.label_warn.isVisibleTo(d) and "留白" in d.label_warn.text(), "字号 24 > 留白 8：应提示会盖到角色"
        assert "36px" in d.label_warn.text(), d.label_warn.text()
        d.pad.setValue(60)
        assert not d.label_warn.isVisibleTo(d), "留白调到 60：不再提示（留白变了要重新判断）"
        d.pad.setValue(8)
        assert d.label_warn.isVisibleTo(d)
        # 提示互不覆盖：PNG 序列铺背景色的「建议透明」提示和字号提示可以同时存在
        d.fmt.setCurrentIndex(d.fmt.findData("pngseq"))
        assert d.bg_hint.isVisibleTo(d) and "透明" in d.bg_hint.text() and d.label_warn.isVisibleTo(d)
        d.fmt.setCurrentIndex(d.fmt.findData("gif"))
        d.pad.setValue(8)
        d.label_size.setValue(12)
        d.fmt.setCurrentIndex(d.fmt.findData("strip"))

        # 字号
        d.sc_label.setChecked(False)
        assert not d.label_size.isEnabled(), "没勾标注时字号灰掉"
        d.sc_label.setChecked(True)
        assert d.label_size.isEnabled()
        d.label_size.setValue(20)
        assert d.options().label_size == 20
        d.strip_mode.setCurrentIndex(d.strip_mode.findData("dirs"))
        d.accept()
        d2 = ExportDialog(None, **kw)
        assert d2.label_size.value() == 20 and d2.strip_mode.currentData() == "dirs", "字号和横条排法应被记住"
        d3 = ExportDialog(None, **{k: v for k, v in kw.items() if k not in ("combos", "describe")})
        assert d3.dir_combo is None and d3.act_combo is None, "不传 combos：没有方向 / 动作下拉框（兼容老用法）"
        assert d3.output_path().name == "女侠客-501521005-待机-全向-帧3.png" or d3.options().strip_mode == "dirs"
        print("  ✓ 字号灰掉 / 生效 / 被记住；不传 combos 时兼容老用法")

        # ---------------- 5. 主窗口真实流程 ----------------
        print("== 5. 主窗口 ==")
        win = appmod.MainWindow()
        try:
            win._on_folder_dropped(scan)
            settle(app, lambda: False, 0.5)
            win.part_list._select_by_key("GRP:" + grp.key)
            settle(app, lambda: win._group is not None, 5)
            settle(app, lambda: len(win.anim_view._frames) >= 3, 10)
            job = win._export_job()
            assert job is not None
            ctx2, look2 = win._compose_ctx(), win._look_snapshot(win._group)
            items2 = plan_combos(job["target"], look2, ctx2)

            # 各方向拼一张：真的写出文件（当前动作 idle 的第 3 帧）
            got = {}

            def on_done(rp):
                got["rep"] = rp
                win._close_batch_progress()
            win._on_batch_done = on_done
            dest = out / "ui_dirs"
            dopts = ExportOptions(fmt="strip", background=None, crop_padding=None, strip_mode="dirs",
                                  dirs_frame=2, label_lang="en")
            win._start_batch_export(job, "current", items2, [c for c in items2 if c[0] == "E"], look2, ctx2,
                                    dopts, dest, tmp, sc_label=True, action="idle")
            assert settle(app, lambda: "rep" in got, 30), "导出应在 30 秒内结束"
            f = dest / NAME / "女侠客-501521005-待机-全向-帧3.png"
            assert f.exists(), list((dest / NAME).glob("*"))
            assert [p.name for p in (dest / NAME).iterdir()] == ["女侠客-501521005-待机-全向-帧3.png"], "只导出当前动作这一张"
            assert Image.open(f).size == (2 * 160, 160), Image.open(f).size      # 2 个方向，每格是 160×160 的画布
            print(f"  ✓ 各方向拼一张（当前动作）：{f.name} {Image.open(f).size}")

            got.clear()
            dest2 = out / "ui_dirs_all"
            win._start_batch_export(job, "all", items2, [c for c in items2 if c[0] == "E"], look2, ctx2,
                                    dopts, dest2, tmp, action="idle")
            assert settle(app, lambda: "rep" in got, 30)
            assert sorted(p.name for p in (dest2 / NAME).iterdir()) == sorted(["女侠客-501521005-攻击-全向-帧3.png", "女侠客-501521005-待机-全向-帧3.png"])
            print(f"  ✓ 整个角色：每个动作 1 张，{got['rep'].summary()}")

            # 弹窗里换了方向 / 动作：导出的是换了之后的
            cur = win.matrix.current()
            target = ("SE", "attack") if cur != ("SE", "attack") else ("E", "idle")
            win.anim_view.goto_frame(2)
            seen = {}

            class FakeDlg(ExportDialog):
                def exec(self):                                   # 代替用户操作：换方向、换动作、选 GIF、点导出
                    seen["frame_default"] = self.dirs_frame.value()
                    self.dir_combo.setCurrentIndex(self.dir_combo.findData(target[0]))
                    self.act_combo.setCurrentIndex(self.act_combo.findData(target[1]))
                    self.fmt.setCurrentIndex(self.fmt.findData("gif"))
                    self._scope_radios["current"].setChecked(True)
                    self.dir_edit.setText(str(out / "ui_switch"))
                    self.accept()
                    return QDialog.Accepted
            appmod.ExportDialog = FakeDlg
            cap = {}
            win._start_export = lambda stack, opts, out_path, canvas_align: cap.update(stack=stack, out=out_path)
            win._on_export_requested()
            assert cap, "应走到单个导出"
            assert cap["out"].name == f"{NAME}-{ {'idle': '待机', 'attack': '攻击'}[target[1]] }.gif", cap["out"]
            n_expect = {"idle": 6, "attack": 4}[target[1]]
            assert max(len(layer) for layer in cap["stack"].layers) == n_expect, "应是换了之后那个动画的叠层"
            if win.anim_view.current_index() == 2:
                assert seen["frame_default"] == 3, "弹窗里「取哪一帧」默认 = 预览当前帧"
            print(f"  ✓ 弹窗里换成 {target[0]} · {target[1]}：导出的就是它（{n_expect} 帧），文件名 {cap['out'].name}")
        finally:
            win.close()

        print("\nALL M45 DIRS STRIP PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(out, ignore_errors=True)


if __name__ == "__main__":
    main()
