# -*- coding: utf-8 -*-
"""M45 补充：PNG 序列导出 + 展示合集（自选动作、动作名标注）。

测试数据：套装（4 个部件）× 方向 E / SE × 动作 idle(6 帧) / attack(4 帧)，
SE 方向另有一个全透明的 dead（模拟美术占位图）。

验证：
1. core（不启动界面，且不应带入 PySide6）
   - PNG 序列：文件夹 + 文件名（前缀_0001.png）、尺寸/半透明、铺背景、重复导出清掉多出来的旧帧
     （只删自己命名规则的文件，别的文件不动）
   - 路径：PNG 序列没有扩展名（with_ext / item_path / showcase_path / planned_paths，资源名带点号也对）
   - 文字标签：只改左上角、不改别处；标签数和帧数不一致会报错；放大时字跟着变大
   - 批量：一个动作一个文件夹；展示合集 + 标注（每段标签不同、没勾选标注时画面不变）；自选动作
2. 界面
   - 弹窗：「合集内容」勾选区只在选了展示合集时出现；至少勾一个；勾选和标注开关被记住
   - 弹窗：选 PNG 序列 → 帧率/循环灰掉、路径没有扩展名、背景非透明时有提示
   - 主窗口真实流程：展示合集（只选部分动作 + 标注）和 PNG 序列批量，文件真的写出来

运行：python tests/test_m45_export_extras.py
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
from src.core.export import ExportOptions, export_frames, with_ext
from src.core.export.batch import (item_path, plan_combos, planned_paths, run_batch,
                                   showcase_path)
from src.core.scanner import scan_root
from src.core.template import load_templates

assert not any(m.startswith("PySide6") for m in sys.modules), "导出核心不应导入 PySide6"

CANVAS = (160, 160)
NAME = "女侠客-501521005"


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


def square_frames(n: int) -> list[Image.Image]:
    """n 帧 100×60：右下方 4×4（70..73, 40..43）红色不透明，其余全透明。

    画面要比标签大、内容要离左上角远：标签画在左上角，不能盖到内容，才能检查「内容不被改动」。
    """
    out = []
    for _ in range(n):
        im = Image.new("RGBA", (100, 60), (0, 0, 0, 0))
        ImageDraw.Draw(im).rectangle([70, 40, 73, 43], fill=(255, 0, 0, 255))
        out.append(im)
    return out


def corner_has_ink(img: Image.Image, w=60, h=24) -> bool:
    """左上角 w×h 区域里有没有不透明像素（标签画在这里）。"""
    return img.convert("RGBA").crop((0, 0, w, h)).getchannel("A").getbbox() is not None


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
    tmp = Path(tempfile.mkdtemp(prefix="m45x_"))
    out = Path(tempfile.mkdtemp(prefix="m45x_out_"))                # 输出放扫描目录外面
    try:
        # ---------------- 1. PNG 序列 ----------------
        print("== 1. PNG 序列 ==")
        seq = ExportOptions(fmt="pngseq", background=None, crop_padding=2)
        assert seq.ext == "", "PNG 序列输出的是文件夹，没有扩展名"
        d1 = out / "SE_idle"
        info = export_frames(square_frames(3), d1, seq)
        files = sorted(p.name for p in d1.iterdir())
        assert files == ["SE_idle_0001.png", "SE_idle_0002.png", "SE_idle_0003.png"], files
        assert info["frames"] == 3 and info["size"] == (8, 8) and info["sequence"] is True, info    # 4×4 内容 + 2px 留白
        im = Image.open(d1 / "SE_idle_0001.png")
        assert im.mode == "RGBA" and im.size == (8, 8)
        assert im.getpixel((0, 0))[3] == 0, "透明背景应保留"
        assert im.getpixel((4, 4)) == (255, 0, 0, 255), "内容像素应原样保留"
        # 铺背景色
        d2 = out / "flat"
        export_frames(square_frames(2), d2, ExportOptions(fmt="pngseq", background="#1E2023", crop_padding=2))
        px = Image.open(d2 / "flat_0001.png").convert("RGBA").getpixel((0, 0))
        assert px == (30, 32, 35, 255), f"应铺上背景色: {px}"
        # 重复导出：帧数变少 → 清掉多出来的旧帧；文件夹里别的文件不动
        (d1 / "SE_idle_0009.png").write_bytes(b"old")
        (d1 / "readme.txt").write_text("别删我", encoding="utf-8")
        export_frames(square_frames(2), d1, seq)
        files = sorted(p.name for p in d1.iterdir())
        assert files == ["SE_idle_0001.png", "SE_idle_0002.png", "readme.txt"], \
            f"多出来的旧帧要删，别的文件要留: {files}"
        print("  ✓ 文件名 前缀_0001.png / 尺寸 / 半透明 / 铺背景 / 重复导出清旧帧且不误删")

        # ---------------- 2. 路径 ----------------
        print("== 2. 路径 ==")
        assert with_ext(Path("a/b"), "gif") == Path("a/b.gif") and with_ext(Path("a/b"), "") == Path("a/b")
        assert with_ext(Path("a/x.v2_女侠客"), "gif").name == "x.v2_女侠客.gif", "资源名里有点号也不能被当成扩展名"
        assert item_path(out, "x.v2", "SE", "idle", "").name == "x.v2-待机", "资源名里的点号不被当成扩展名"
        assert showcase_path(out, NAME, "E", "").name == "女侠客-501521005-展示"
        assert [p.name for p in planned_paths([("E", "idle"), ("E", "attack")], out, NAME, "", False)] == \
            ["女侠客-501521005-待机", "女侠客-501521005-攻击"]
        print("  ✓ 没有扩展名时不会多出一个点；资源名里的点号不会被当成扩展名")

        # ---------------- 3. 文字标签 ----------------
        print("== 3. 文字标签 ==")
        plain = ExportOptions(fmt="pngseq", background=None, crop_padding=None)
        export_frames(square_frames(4), out / "nolabel", plain)
        lab = ExportOptions(fmt="pngseq", background=None, crop_padding=None,
                            frame_labels=["idle", "idle", "attack", "attack"])
        export_frames(square_frames(4), out / "label", lab)
        a0 = Image.open(out / "nolabel" / "nolabel_0001.png")
        b0 = Image.open(out / "label" / "label_0001.png")
        b2 = Image.open(out / "label" / "label_0003.png")
        assert not corner_has_ink(a0), "没有标签时左上角应是空的"
        assert corner_has_ink(b0), "左上角应画上标签"
        assert b0.tobytes() != a0.tobytes(), "有标签的帧和无标签的帧应不同"
        content = (68, 38, 76, 46)                       # 红色方块和它周围一圈
        assert b0.crop(content).tobytes() == a0.crop(content).tobytes(), "内容区域不应被改动"
        assert b0.crop((0, 0, 60, 30)).tobytes() != b2.crop((0, 0, 60, 30)).tobytes(), "不同文字，标签应不同"
        try:
            export_frames(square_frames(3), out / "bad", ExportOptions(fmt="pngseq", frame_labels=["a"]))
            raise AssertionError("标签数和帧数不一致应报错")
        except ValueError as e:
            assert "不一致" in str(e)
        # 放大 2×：字也跟着等比变大（标签占的范围更大）
        big = ExportOptions(fmt="pngseq", background=None, crop_padding=None, scale=2,
                            frame_labels=["attack"] * 2)
        export_frames(square_frames(2), out / "big", big)
        # 比较「标签占多宽」：1× 的标签 vs 2× 的标签（只看左上角，避开右下方的内容）
        w1 = Image.open(out / "label" / "label_0003.png").getchannel("A").crop((0, 0, 60, 30)).getbbox()
        w2 = Image.open(out / "big" / "big_0001.png").getchannel("A").crop((0, 0, 120, 60)).getbbox()
        assert w1 is not None and w2 is not None and (w2[2] - w2[0]) > (w1[2] - w1[0]), (w1, w2)
        print("  ✓ 只改左上角、不改内容；不同文字不同；数量不一致报错；放大时字变大")

        # ---------------- 4. 批量：PNG 序列 / 展示合集 ----------------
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

        # 一个动作一个文件夹
        pdir = out / "seq_all"
        rep = run_batch(grp, all_items, look, ctx, ExportOptions(fmt="pngseq", background=None), pdir, NAME)
        assert (len(rep.ok), len(rep.skipped), len(rep.failed)) == (4, 1, 0), rep.summary()
        folders = sorted(p.name for p in (pdir / NAME).iterdir())
        assert folders == sorted(["女侠客-501521005-攻击-E", "女侠客-501521005-待机-E",
                                  "女侠客-501521005-攻击-SE", "女侠客-501521005-待机-SE"]), folders
        assert len(list((pdir / NAME / "女侠客-501521005-待机-E").glob("*.png"))) == 6
        assert len(list((pdir / NAME / "女侠客-501521005-攻击-SE").glob("*.png"))) == 4
        print(f"  ✓ PNG 序列 {rep.summary()}：每个动作一个文件夹，帧数正确")

        # 展示合集：不标注 → 左上角没有任何东西
        nol = out / "sc_plain"
        run_batch(grp, e_items, look, ctx, ExportOptions(fmt="pngseq", background=None, crop_padding=None),
                  nol, NAME, showcase=True, showcase_labels=False)
        plain_frames = sorted((nol / NAME / "女侠客-501521005-展示").glob("*.png"))
        assert len(plain_frames) == 10, "idle 6 + attack 4"
        assert not any(corner_has_ink(Image.open(f)) for f in plain_frames), "没勾选标注时左上角应是空的"
        # 展示合集 + 标注：每一帧左上角都有标签；同一段的标签一样、不同段不一样
        wl = out / "sc_label"
        run_batch(grp, e_items, look, ctx, ExportOptions(fmt="pngseq", background=None, crop_padding=None),
                  wl, NAME, showcase=True, showcase_labels=True)
        fr = [Image.open(f).convert("RGBA").crop((0, 0, 60, 24))
              for f in sorted((wl / NAME / "女侠客-501521005-展示").glob("*.png"))]
        assert len(fr) == 10 and all(f.getchannel("A").getbbox() is not None for f in fr), "每一帧都应有标签"
        assert len({f.tobytes() for f in fr[:6]}) == 1, "idle 这一段（前 6 帧）标签应完全一样"
        assert len({f.tobytes() for f in fr[6:]}) == 1, "attack 这一段（后 4 帧）标签应完全一样"
        assert fr[0].tobytes() != fr[6].tobytes(), "idle 和 attack 的标签应不同"
        # 自选动作：只放 attack（界面层按勾选过滤 items 再交给 run_batch）
        pick = [c for c in e_items if c[1] == "attack"]
        run_batch(grp, pick, look, ctx, ExportOptions(fmt="gif", fps=12), out / "sc_pick", NAME, showcase=True)
        assert Image.open(out / "sc_pick" / NAME / "女侠客-501521005-展示.gif").n_frames == 4
        print("  ✓ 展示合集：标注 / 不标注 / 自选动作")

        # ---------------- 5. 界面：弹窗 ----------------
        print("== 5. 导出弹窗 ==")
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance() or QApplication([])
        import src.app as appmod
        from src.ui.export_dialog import ExportDialog

        ini = out / "settings.ini"                                  # 设置隔离（不碰注册表）
        appmod.QSettings = lambda *a, **k: QSettings(str(ini), QSettings.IniFormat)
        settings = QSettings(str(ini), QSettings.IniFormat)
        kw = dict(name="x", subtitle="E · idle · 6 帧", layers="身体", fps=12, default_dir=out,
                  rel_path=f"{NAME}/E_idle", settings=settings, direction="E", action="idle",
                  scopes={"direction": 2, "all": 5}, showcase_actions=["idle", "attack"])
        warned = []
        QMessageBox.warning = staticmethod(lambda *a, **k: warned.append(a[2] if len(a) > 2 else ""))

        d = ExportDialog(None, **kw)
        assert not d._sc_box.isVisibleTo(d), "没选展示合集时不显示「合集内容」"
        d._scope_radios["showcase"].setChecked(True)
        assert d._sc_box.isVisibleTo(d) and d._sc_row_label.isVisibleTo(d), "选了展示合集才显示"
        assert d.showcase_actions() == ["idle", "attack"] and d.showcase_label() is False, "默认全选、不标注"
        d._sc_checks["attack"].setChecked(False)
        assert d.showcase_actions() == ["idle"]
        d._sc_checks["idle"].setChecked(False)
        d.accept()
        assert warned and "至少" in warned[-1] and d.result() == 0, "一个动作都没勾选不能导出"
        d._sc_checks["idle"].setChecked(True)
        d.sc_label.setChecked(True)
        d.accept()
        assert d.result() == 1, "勾选了动作应能确定"
        d2 = ExportDialog(None, **kw)                                # 重新打开：上次的选择被记住
        assert d2._sc_checks["attack"].isChecked() is False and d2._sc_checks["idle"].isChecked() is True
        assert d2.showcase_label() is True
        d3 = ExportDialog(None, **{**kw, "showcase_actions": None})   # 不传动作列表：没有勾选区
        d3._scope_radios["showcase"].setChecked(True)
        assert not d3._sc_box.isVisibleTo(d3) and d3.showcase_actions() == []
        print("  ✓ 合集内容区：只在展示合集时出现 / 至少勾一个 / 勾选与标注开关被记住")

        d4 = ExportDialog(None, **kw)
        d4.bg.setCurrentIndex(d4.bg.findData("#1E2023"))
        d4.fmt.setCurrentIndex(d4.fmt.findData("pngseq"))
        assert not d4.fps.isEnabled() and not d4.loop.isEnabled(), "PNG 序列没有帧率和循环"
        assert d4.output_path().name == "E_idle" and d4.options().ext == "", d4.output_path()
        assert "文件夹" in d4.path_note.text()
        assert d4.bg_hint.isVisibleTo(d4) and "透明" in d4.bg_hint.text(), "PNG 序列铺背景色时应建议选透明"
        d4.bg.setCurrentIndex(d4.bg.findData(""))
        assert not d4.bg_hint.isVisibleTo(d4)
        d4.fmt.setCurrentIndex(d4.fmt.findData("gif"))
        assert d4.fps.isEnabled() and d4.output_path().name == "E_idle.gif"
        print("  ✓ PNG 序列：帧率/循环灰掉、路径无扩展名、背景提示")

        # ---------------- 6. 界面：主窗口真实流程 ----------------
        print("== 6. 主窗口批量流程 ==")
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
            got = {}

            def on_done(rep):
                got["rep"] = rep
                win._close_batch_progress()
            win._on_batch_done = on_done

            # 展示合集：只选 attack + 标注，PNG 序列
            dest = out / "ui_sc"
            win._start_batch_export(job, "showcase", items2, dir_items, look2, ctx2,
                                    ExportOptions(fmt="pngseq", background=None, crop_padding=None),
                                    dest, tmp, sc_actions=["attack"], sc_label=True)
            assert settle(app, lambda: "rep" in got, 30), "导出应在 30 秒内结束"
            files = sorted((dest / NAME / "女侠客-501521005-展示").glob("*.png"))
            assert len(files) == 4, f"只选了 attack（4 帧）: {len(files)}"
            assert all(corner_has_ink(Image.open(f)) for f in files), "标注应画上"
            print(f"  ✓ 展示合集（只选 attack + 标注 + PNG 序列）：{len(files)} 张")

            # 整个角色 + PNG 序列
            got.clear()
            dest2 = out / "ui_all"
            win._start_batch_export(job, "all", items2, dir_items, look2, ctx2,
                                    ExportOptions(fmt="pngseq", background=None), dest2, tmp)
            assert settle(app, lambda: "rep" in got, 30)
            assert sorted(p.name for p in (dest2 / NAME).iterdir()) == \
                sorted(["女侠客-501521005-攻击-E", "女侠客-501521005-待机-E",
                        "女侠客-501521005-攻击-SE", "女侠客-501521005-待机-SE"])
            print(f"  ✓ 整个角色 PNG 序列：{got['rep'].summary()}")
        finally:
            win.close()

        print("\nALL M45 EXPORT EXTRAS PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(out, ignore_errors=True)


if __name__ == "__main__":
    main()
