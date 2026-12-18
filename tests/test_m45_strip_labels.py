# -*- coding: utf-8 -*-
"""M45 导出优化：勾选框看得清 / 输出路径记忆 / 横条图 / 标注位置与中英文。

验证：
1. core（不启动界面，且不应带入 PySide6）
   - 横条图：宽 = 帧数×格宽 + 间距×(帧数-1)，高 = 格高；帧从左到右按顺序排；
     透明背景保留透明、纯色背景连空隙一起铺上；帧间距；文件名 SE_idle_横条.png
   - 标注位置：6 个位置（上/下 × 左/中/右）标签真的出现在对应的位置；横条图只标第一格
   - 标注语言：中文（待机…）/ 英文；没有中文字体时自动退回英文；模板里每个动作都有中文名
   - 批量：每个动作一张横条图、展示合集一张超长横条；标注只改第一格；不标注时画面完全一样
2. 界面
   - 勾选框 / 单选框：选中和没选中肉眼能分辨（用像素检查：选中有金色、没选中没有，没选中也看得见边框）
   - 输出路径：上次用的被记住；不存在时退回默认；「默认位置」按钮
   - 格式选「横条图」：帧率/循环灰掉、出现帧间距、路径带「_横条」
   - 标注：勾选后位置/语言才能选；单个导出带当前动作的文字、批量导出不带；位置/语言/帧间距被记住
   - 主窗口真实流程：横条图单个导出 + 展示合集横条图 + 导出完成提示

运行：python tests/test_m45_strip_labels.py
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
from src.core.export import ExportOptions, export_frames
from src.core.export.batch import (item_path, plan_combos, planned_paths, run_batch,
                                   showcase_path)
from src.core.export.label import ACTION_ZH, action_label, cjk_font_available
from src.core.scanner import scan_root
from src.core.template import load_templates

assert not any(m.startswith("PySide6") for m in sys.modules), "导出核心不应导入 PySide6"

CANVAS = (160, 160)
NAME = "女侠客-501521005"
RED = (255, 0, 0, 255)


def make_part(folder: Path, box, color, step: int = 1) -> None:
    """一个部件：E 和 SE 两个方向；idle 6 帧、attack 4 帧；SE 另有 dead 1 帧，全透明（占位图）。"""
    for d in ("E", "SE"):
        num = 1
        acts = [("idle", 6), ("attack", 4)] + ([("dead", 1)] if d == "SE" else [])
        for a, n in acts:
            ad = folder / d / a
            ad.mkdir(parents=True)
            for k in range(n):
                img = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
                if a != "dead":
                    x0, y0, x1, y1 = box
                    ImageDraw.Draw(img).rectangle([x0 + k * step, y0, x1 + k * step - 1, y1 - 1],
                                                  fill=color)
                img.save(ad / f"{num + k:04d}.png")
            num += n


def moving_frames(n: int) -> list[Image.Image]:
    """n 帧 100×60：一个 4×4 红块，第 k 帧在 x = 70 + 6k、y = 40（用来验证帧的左右顺序）。"""
    out = []
    for k in range(n):
        im = Image.new("RGBA", (100, 60), (0, 0, 0, 0))
        ImageDraw.Draw(im).rectangle([70 + 6 * k, 40, 73 + 6 * k, 43], fill=RED)
        out.append(im)
    return out


def blank_frames(n: int) -> list[Image.Image]:
    return [Image.new("RGBA", (100, 60), (0, 0, 0, 0)) for _ in range(n)]


def ink_box(img: Image.Image, region=None):
    """（区域内）不透明像素的外框。"""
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
    tmp = Path(tempfile.mkdtemp(prefix="m45s_"))
    out = Path(tempfile.mkdtemp(prefix="m45s_out_"))                # 输出放扫描目录外面
    try:
        # ---------------- 1. 横条图 ----------------
        print("== 1. 横条图 ==")
        st = ExportOptions(fmt="strip", background=None, crop_padding=0, gap=3)
        assert st.ext == "png" and st.tag == "_横条"
        info = export_frames(moving_frames(3), out / "a_横条.png", st)
        im = Image.open(out / "a_横条.png").convert("RGBA")
        # 内容并集：x 70..87（最后一帧红块在 82..85，故并集 70..86），裁成 16 宽 × 4 高
        assert info["strip"] is True and info["frames"] == 3 and info["sequence"] is False
        assert info["size"] == (3 * 16 + 2 * 3, 4) == im.size, (info["size"], im.size)
        assert im.getpixel((1, 1)) == RED, "第 1 帧的红块在最左边"
        assert im.getpixel((16 + 3 + 6 + 1, 1)) == RED, "第 2 帧的红块在第 2 格里偏右 6px"
        assert im.getpixel((16 + 3 + 1, 1))[3] == 0, "第 2 格左边是透明的（顺序对：不是第 1 帧的红块）"
        assert im.getpixel((16 + 1, 1))[3] == 0, "格子之间的 3px 空隙是透明的"
        assert im.getpixel((2 * (16 + 3) + 12 + 1, 1)) == RED, "第 3 帧的红块在第 3 格里偏右 12px"
        flat = ExportOptions(fmt="strip", background="#1E2023", crop_padding=0, gap=3)
        export_frames(moving_frames(3), out / "b_横条.png", flat)
        im2 = Image.open(out / "b_横条.png").convert("RGBA")
        assert im2.getpixel((16 + 1, 1)) == (30, 32, 35, 255), "纯色背景要连空隙一起铺上"
        assert im2.getpixel((1, 1)) == RED
        zero = ExportOptions(fmt="strip", background=None, crop_padding=0, gap=0)
        export_frames(moving_frames(3), out / "c_横条.png", zero)
        assert Image.open(out / "c_横条.png").width == 48, "间距 0 = 紧挨着"
        print("  ✓ 尺寸 = 帧数×格宽+间距；帧从左到右；透明/纯色背景；间距 0")

        # ---------------- 2. 标注位置 ----------------
        print("== 2. 标注位置 ==")
        for pos, (h, v) in {"tl": ("l", "t"), "tc": ("c", "t"), "tr": ("r", "t"),
                            "bl": ("l", "b"), "bc": ("c", "b"), "br": ("r", "b")}.items():
            d = out / f"pos_{pos}"
            export_frames(blank_frames(2), d, ExportOptions(fmt="pngseq", background=None, crop_padding=None,
                                                            label_text="attack", label_pos=pos))
            for k in (1, 2):                                          # 动画：每一帧都标
                box = ink_box(Image.open(d / f"pos_{pos}_000{k}.png"))
                assert box is not None, f"{pos} 第 {k} 帧没有标签"
                cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                if h == "l":
                    assert cx < 35, (pos, box)
                elif h == "c":
                    assert 38 < cx < 62, (pos, box)
                else:
                    assert cx > 65, (pos, box)
                assert (cy < 30) == (v == "t"), (pos, box)
        print("  ✓ 左上/上中/右上/左下/下中/右下 6 个位置都在对应的地方（每一帧）")

        # 横条图：只标第一格（每格 100 宽）
        sp = out / "strip_label.png"
        export_frames(blank_frames(3), sp, ExportOptions(fmt="strip", background=None, crop_padding=None,
                                                         label_text="attack", label_pos="br"))
        sim = Image.open(sp)
        assert sim.size == (300, 60)
        assert ink_box(sim, (0, 0, 100, 60)) is not None, "第一格应有标签"
        assert ink_box(sim, (100, 0, 300, 60)) is None, "后面的格子不标（横条图只标每段的第一格）"
        b = ink_box(sim, (0, 0, 100, 60))
        assert (b[0] + b[2]) / 2 > 65 and (b[1] + b[3]) / 2 > 30, f"右下: {b}"
        print("  ✓ 横条图只标第一格，位置同样生效")

        # ---------------- 3. 标注语言 ----------------
        print("== 3. 标注语言 ==")
        assert set(tpl.actions) <= set(ACTION_ZH), f"模板里这些动作没有中文名: {set(tpl.actions) - set(ACTION_ZH)}"
        assert action_label("idle", "en") == "idle" and action_label("foo", "en") == "foo"
        assert action_label("foo", "zh") == "foo", "没收录的动作原样显示"
        if cjk_font_available():
            assert action_label("idle", "zh") == "待机" and action_label("ride_run", "zh") == "骑乘跑步"
            for lang in ("zh", "en"):
                export_frames(blank_frames(1), out / f"lang_{lang}",
                              ExportOptions(fmt="pngseq", background=None, crop_padding=None,
                                            label_text=action_label("attack", lang)))
            zh = Image.open(out / "lang_zh" / "lang_zh_0001.png")
            en = Image.open(out / "lang_en" / "lang_en_0001.png")
            assert zh.tobytes() != en.tobytes() and ink_box(zh) is not None, "中文和英文标签应不同"
            print("  ✓ 中文（待机 / 骑乘跑步）/ 英文；模板里每个动作都有中文名")
        else:
            assert action_label("idle", "zh") == "idle", "没有中文字体时应退回英文，免得变成方块"
            print("  ✓（本机没有中文字体：中文自动退回英文）")

        # ---------------- 4. 批量 ----------------
        print("== 4. 批量导出 ==")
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
        e_items = plan_combos(grp, look, ctx, "E")

        # 路径
        assert item_path(out, NAME, "SE", "idle", "png", "_横条").name == "女侠客-501521005-待机_横条.png"
        assert showcase_path(out, NAME, "E", "png", "_横条").name == "女侠客-501521005-展示_横条.png"
        assert [p.name for p in planned_paths(e_items, out, NAME, "png", False, "_横条")] == \
            ["女侠客-501521005-待机_横条.png", "女侠客-501521005-攻击_横条.png"]
        assert [p.name for p in planned_paths(e_items, out, NAME, "png", True, "_横条")] == \
            ["女侠客-501521005-展示_横条.png"]

        # 同一份画面：用同样的裁剪导出 GIF，得到每个动作「每一格」该有多大（不同动作的内容范围不一样，要分开算）
        g = run_batch(grp, e_items, look, ctx, ExportOptions(fmt="gif"), out / "g", NAME)
        cell_size = {label: info["size"] for label, _p, info in g.ok}          # {"E · idle": (宽, 高), ...}
        rep = run_batch(grp, all_items, look, ctx, ExportOptions(fmt="strip", background=None, gap=2),
                        out / "s", NAME)
        assert (len(rep.ok), len(rep.skipped), len(rep.failed)) == (4, 1, 0), rep.summary()
        files = sorted(p.name for p in (out / "s" / NAME).iterdir())
        assert files == sorted(["女侠客-501521005-攻击-E_横条.png", "女侠客-501521005-待机-E_横条.png",
                                "女侠客-501521005-攻击-SE_横条.png",
                                "女侠客-501521005-待机-SE_横条.png"]), files
        iw, ih = cell_size["E · idle"]
        aw, ah = cell_size["E · attack"]
        assert Image.open(out / "s" / NAME / "女侠客-501521005-待机-E_横条.png").size == (6 * iw + 5 * 2, ih), "idle 6 帧"
        assert Image.open(out / "s" / NAME / "女侠客-501521005-攻击-E_横条.png").size == (4 * aw + 3 * 2, ah), "attack 4 帧"
        print(f"  ✓ 每个动作一张横条图：{rep.summary()}，尺寸 = 帧数×格宽+间距")

        # 展示合集横条 + 标注：只改每一段的第一格
        # 展示合集把所有动作的帧放在一起裁剪（内容范围取并集），每一格大小 = 合集 GIF 的画面大小
        gs = run_batch(grp, e_items, look, ctx, ExportOptions(fmt="gif"), out / "gs", NAME, showcase=True)
        gw, gh = gs.ok[0][2]["size"]
        opts = ExportOptions(fmt="strip", background=None, gap=2, label_pos="tl", label_lang="en")
        run_batch(grp, e_items, look, ctx, opts, out / "sc0", NAME, showcase=True)
        run_batch(grp, e_items, look, ctx, opts, out / "sc1", NAME, showcase=True, labels=True)
        a = Image.open(out / "sc0" / NAME / "女侠客-501521005-展示_横条.png")
        b = Image.open(out / "sc1" / NAME / "女侠客-501521005-展示_横条.png")
        assert a.size == b.size == (10 * gw + 9 * 2, gh), (a.size, b.size)
        cell = lambda im, k: im.crop((k * (gw + 2), 0, k * (gw + 2) + gw, gh)).tobytes()
        assert cell(a, 0) != cell(b, 0), "idle 的第一格应有标签"
        assert cell(a, 6) != cell(b, 6), "attack 的第一格（整条的第 7 格）应有标签"
        for k in (1, 2, 3, 4, 5, 7, 8, 9):
            assert cell(a, k) == cell(b, k), f"第 {k + 1} 格不该有标签"
        print("  ✓ 展示合集横条：每个动作只在第一格标")

        # 动画格式 + 标注（每个动画整段标）
        plain = ExportOptions(fmt="pngseq", background=None, label_lang="en")
        run_batch(grp, e_items, look, ctx, plain, out / "ani0", NAME)
        run_batch(grp, e_items, look, ctx, plain, out / "ani1", NAME, labels=True)
        f0 = sorted((out / "ani0" / NAME / "女侠客-501521005-待机").glob("*.png"))
        f1 = sorted((out / "ani1" / NAME / "女侠客-501521005-待机").glob("*.png"))
        assert len(f0) == len(f1) == 6
        assert all(Image.open(a).tobytes() != Image.open(b).tobytes() for a, b in zip(f0, f1)), \
            "动画整段每一帧都应有标签（和不标注的版本逐帧不同）"
        print("  ✓ 动画格式：整段每一帧都标")

        # ---------------- 5. 界面：勾选框看得清 ----------------
        print("== 5. 勾选框 / 单选框 ==")
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance() or QApplication([])
        import src.app as appmod
        from src.ui.export_dialog import ExportDialog

        ini = out / "settings.ini"                                  # 设置隔离（不碰注册表）
        appmod.QSettings = lambda *a, **k: QSettings(str(ini), QSettings.IniFormat)
        settings = QSettings(str(ini), QSettings.IniFormat)
        default_dir = out / "default_dir"
        kw = dict(name="x", subtitle="E · idle · 6 帧", layers="身体", fps=12, default_dir=default_dir,
                  rel_path=f"{NAME}/{NAME}-待机", settings=settings, direction="E", action="idle",
                  scopes={"direction": 2, "all": 5}, showcase_actions=["idle", "attack"])

        def indicator_stats(widget, span=22):
            """控件最左边那一小块（指示器）里：金色像素数 / 浅灰色（边框）像素数。"""
            img = widget.grab().toImage()
            gold = grey = 0
            for x in range(min(span, img.width())):
                for y in range(img.height()):
                    c = img.pixelColor(x, y)
                    if c.red() > 180 and c.green() > 140 and c.blue() < 100:
                        gold += 1
                    elif abs(c.red() - 150) < 30 and abs(c.green() - 161) < 30 and abs(c.blue() - 173) < 30:
                        grey += 1
            return gold, grey

        d = ExportDialog(None, **kw)
        d.show()
        app.processEvents()
        on_g, on_gr = indicator_stats(d._scope_radios["current"])           # 默认选中「当前动画」
        off_g, off_gr = indicator_stats(d._scope_radios["direction"])
        assert on_g >= 10, f"选中的单选框应有金色圆点和金色边框: 金 {on_g}"
        assert off_g == 0, f"没选中的单选框不应有金色: {off_g}"
        assert off_gr >= 10, f"没选中的单选框也要看得到灰色边框（不能和背景融为一体）: 灰 {off_gr}"
        c_on = indicator_stats(d.sc_label)
        d.sc_label.setChecked(True)
        c_on, c_off = indicator_stats(d.sc_label), c_on
        assert c_on[0] >= 40, f"选中的勾选框应是金色实心: {c_on}"
        assert c_off[0] == 0 and c_off[1] >= 10, f"没选中的勾选框：无金色、有灰色边框: {c_off}"
        print(f"  ✓ 单选框 选中 金{on_g}/没选中 金{off_g}灰{off_gr}；勾选框 选中 金{c_on[0]}/没选中 灰{c_off[1]}")
        d.close()

        # ---------------- 6. 界面：输出路径记忆 ----------------
        print("== 6. 输出路径记忆 ==")
        saved_dir = out / "我常用的输出位置"
        saved_dir.mkdir()
        d1 = ExportDialog(None, **kw)
        assert Path(d1.dir_edit.text()) == default_dir, "第一次打开：默认位置"
        d1.dir_edit.setText(str(saved_dir))
        d1.accept()
        d2 = ExportDialog(None, **kw)
        assert Path(d2.dir_edit.text()) == saved_dir, "再次打开：应是上次用的位置"
        assert d2.output_dir() == saved_dir
        d2._default_btn.click()
        assert Path(d2.dir_edit.text()) == default_dir, "「默认位置」按钮：恢复默认"
        # 上次的位置已经用不了（上一级也不存在，比如移动硬盘拔了）→ 退回默认
        settings.setValue("export/out_dir", str(Path("Z:/不存在的盘符/也不存在/导出")))
        settings.sync()
        d3 = ExportDialog(None, **kw)
        assert Path(d3.dir_edit.text()) == default_dir, "上次的位置用不了：退回默认"
        # 上一级还在、目录本身没了（比如被删掉）→ 照样用（导出时会重新创建）
        settings.setValue("export/out_dir", str(saved_dir / "子目录"))
        settings.sync()
        d4 = ExportDialog(None, **kw)
        assert Path(d4.dir_edit.text()) == saved_dir / "子目录"
        print("  ✓ 记住上次的位置 / 默认位置按钮 / 位置失效时退回默认")

        # ---------------- 7. 界面：横条图和标注选项 ----------------
        print("== 7. 弹窗：横条图 + 标注 ==")
        d5 = ExportDialog(None, **kw)
        d5.show()
        app.processEvents()
        assert not d5.gap.isVisibleTo(d5), "不是横条图时不显示帧间距"
        d5.fmt.setCurrentIndex(d5.fmt.findData("strip"))
        assert d5.gap.isVisibleTo(d5) and d5._gap_row_label.isVisibleTo(d5)
        assert not d5.fps.isEnabled() and not d5.loop.isEnabled(), "横条图没有帧率和循环"
        assert d5.options().ext == "png" and d5.options().tag == "_横条"
        assert d5.output_path().name == "女侠客-501521005-待机_横条.png", d5.output_path()
        assert "女侠客-501521005-待机_横条.png" in d5.path_note.text()
        d5.fmt.setCurrentIndex(d5.fmt.findData("gif"))
        assert d5.fps.isEnabled() and not d5.gap.isVisibleTo(d5) and \
            d5.output_path().name == "女侠客-501521005-待机.gif"
        # 标注：勾选后位置/语言才能选
        d5.sc_label.setChecked(False)
        assert not d5.label_pos.isEnabled() and not d5.label_lang.isEnabled()
        d5.sc_label.setChecked(True)
        assert d5.label_pos.isEnabled() and d5.label_lang.isEnabled()
        assert [d5.label_pos.itemText(i) for i in range(6)] == ["左上", "上中", "右上", "左下", "下中", "右下"]
        assert [d5.label_lang.itemText(i) for i in range(2)] == ["中文", "English"]
        d5.label_pos.setCurrentIndex(d5.label_pos.findData("bc"))
        d5.label_lang.setCurrentIndex(d5.label_lang.findData("en"))
        d5.gap.setValue(6)
        o = d5.options()
        assert (o.labels, o.label_pos, o.label_lang, o.gap) == (True, "bc", "en", 6)
        assert o.label_text == "idle", "单个导出：标签文字 = 当前动作"
        d5._scope_radios["direction"].setChecked(True)
        assert d5.options().label_text == "", "批量导出：每个动画的标签由导出时各自生成"
        d5._scope_radios["current"].setChecked(True)
        d5.label_lang.setCurrentIndex(d5.label_lang.findData("zh"))
        assert d5.options().label_text == action_label("idle", "zh")
        d5.label_lang.setCurrentIndex(d5.label_lang.findData("en"))
        d5.accept()
        d6 = ExportDialog(None, **kw)                               # 重新打开：全部被记住
        assert d6.sc_label.isChecked() and d6.label_pos.currentData() == "bc"
        assert d6.label_lang.currentData() == "en" and d6.gap.value() == 6
        print("  ✓ 帧间距 / 灰掉帧率 / 路径带「_横条」/ 标注位置与语言可选并被记住")

        # ---------------- 8. 主窗口真实流程 ----------------
        print("== 8. 主窗口 ==")
        win = appmod.MainWindow()
        try:
            win._on_folder_dropped(scan)
            settle(app, lambda: False, 0.5)
            win.part_list._select_by_key("GRP:" + grp.key)
            settle(app, lambda: win._group is not None, 5)
            job = win._export_job()
            assert job is not None
            ctx2, look2 = win._compose_ctx(), win._look_snapshot(win._group)
            items2 = plan_combos(job["target"], look2, ctx2)
            dir_items = [c for c in items2 if c[0] == "E"]

            # 单个导出：横条图 + 标注（走真实的 ExportWorker）
            done = {}
            win._on_export_done = lambda path, info: done.update(path=path, info=info)
            win._on_export_failed = lambda reason: done.update(failed=reason)
            one = out / "ui_one" / "E_idle_横条.png"
            win._start_export(job["stack"], ExportOptions(fmt="strip", background=None, gap=2,
                                                          label_text="idle", label_lang="en"), one, True)
            assert settle(app, lambda: done, 30), "导出应在 30 秒内结束"
            assert "failed" not in done, done
            assert one.exists() and done["info"]["strip"] is True
            sim = Image.open(one)
            assert sim.size == tuple(done["info"]["size"]) and sim.width > sim.height
            print(f"  ✓ 单个横条图：{done['info']['frames']} 帧 {sim.size}")

            # 展示合集横条 + 标注 + 批量
            got = {}

            def on_batch(rep):
                got["rep"] = rep
                win._close_batch_progress()
            win._on_batch_done = on_batch
            dest = out / "ui_sc"
            win._start_batch_export(job, "showcase", items2, dir_items, look2, ctx2,
                                    ExportOptions(fmt="strip", background=None, gap=0, label_lang="en"),
                                    dest, tmp, sc_actions=["attack"], sc_label=True)
            assert settle(app, lambda: "rep" in got, 30)
            f = dest / NAME / "女侠客-501521005-展示_横条.png"
            assert f.exists(), list((dest / NAME).glob("*"))
            assert Image.open(f).width % 4 == 0, "只选了 attack（4 帧），宽度应是 4 个格子"
            print(f"  ✓ 展示合集横条（只选 attack）：{Image.open(f).size}")

            # 导出完成提示：横条图不显示帧率（把弹窗换成不阻塞的）
            real_exec = appmod.QMessageBox.exec
            appmod.QMessageBox.exec = lambda self, *a: 0
            try:
                del win._on_export_done
                win._on_export_done(str(one), done["info"])
                assert "横条图" in win.statusBar().currentMessage(), win.statusBar().currentMessage()
                assert "fps" not in win.statusBar().currentMessage()
            finally:
                appmod.QMessageBox.exec = real_exec
            print("  ✓ 完成提示：横条图 N 帧 · 宽×高（不显示帧率）")
        finally:
            win.close()

        print("\nALL M45 STRIP + LABELS PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(out, ignore_errors=True)


if __name__ == "__main__":
    main()
