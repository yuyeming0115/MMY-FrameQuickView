"""M32 GUI 冒烟（M44.3 改）：帧数账目（原悬浮 HUD，现为右栏「帧数账目」区块）+ 动作按钮角标 + 展开/折叠记忆。

细节检查（点格子跳转、空帧、问题清单等）在 test_m44_stats_card.py；这里保留 M32 当年的主线：
套装组显示合计和「部件帧数不一致」标记、按钮角标颜色、折叠状态持久化。
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests._settings_isolation import isolate_settings  # noqa: E402
_ISOLATED = isolate_settings("m32_gui")

from PySide6.QtWidgets import QApplication

app = QApplication([])

from src.app import MainWindow
from src.core.template import load_templates

tpl = load_templates()[0]


def make_part(base: Path, name: str, dirs=("E",), acts=("idle",), n=8):
    d = base / name
    for dr in dirs:
        for a in acts:
            (d / dr / a).mkdir(parents=True)
            for i in range(1, n + 1):
                (d / dr / a / f"{i:04d}.png").write_bytes(b"x")
    return d


tmp = Path(tempfile.mkdtemp())
try:
    # 套装：body 8帧 + weapon 7帧（不一致） → 帧数账目应显示 ⚠
    outfit = tmp / "501521005_女侠客_部件"
    make_part(outfit, "501031005_weapon", n=7)
    make_part(outfit, "501521005_body", n=8)

    w = MainWindow()
    w.show()                      # offscreen 下不 show 则子控件 isVisible 恒 False
    w._on_folder_dropped(outfit)
    app.processEvents()

    # 显式选中套装组（自动选中第一项是部件视图）
    w._on_group_selected(str(outfit))
    app.processEvents()

    card = w.stats_card
    assert card.isVisible(), "帧数账目默认应可见"
    assert not hasattr(w.anim_view, "_hud"), "悬浮 HUD 已下线"
    assert "套装 · 2件" in card._sub_lbl.text(), card._sub_lbl.text()
    total = card._total_lbl.text()
    assert "合计" in total and "8 帧" in total, total
    assert card.grid.cell_text("E", "idle") == "8⚠", "weapon 7帧 与主件 8帧 不一致，格子应带 ⚠"
    assert any("weapon 7帧" in s for s in card.issue_lines()), card.issue_lines()
    assert "weapon 7帧" in card.grid._tip(card.grid._cells[("E", "idle")]), "悬停应说明哪个部件不一致"
    print("[1] OK 帧数账目: 合计 + 不一致标记（格子 ⚠ + 问题清单 + 悬停详情）")

    # 动作按钮角标：当前方向下 idle 行动按钮应有角标
    btn = w.matrix.act_stack._buttons.get("idle")
    assert btn is not None and btn._badge.isVisible(), "idle 按钮应有帧数角标"
    assert btn._badge.text() == "8", btn._badge.text()
    # M32.2 方向按钮角标：E 方向 = 该方向动作数 1；E 含 mismatch 行 → 红角标（异常优先）
    dbtn = w.matrix.dir_stack._buttons.get("E")
    assert dbtn is not None and dbtn._badge.isVisible(), "E 方向按钮应有动作数角标"
    assert dbtn._badge.text() == "1", dbtn._badge.text()
    assert "#C74444" in dbtn._badge.styleSheet(), "含异常的方向角标应为红色"
    # idle 行自带 mismatch → 动作角标同样红色（异常优先，紫色断言见 [3]）
    assert "#C74444" in btn._badge.styleSheet(), "含异常的动作角标应为红色"
    print("[2] OK 按钮角标: 动作 idle→8（红=行内有不一致），方向 E→1（红）")

    # 切到 weapon 视角（组内部件仍是组视图）→ 改选散件视图验证单部件
    # 单部件：拖入 body 目录本身
    body_dir = outfit / "501521005_body"
    w._on_folder_dropped(body_dir)
    app.processEvents()
    assert card.isVisible()
    total2 = card._total_lbl.text()
    assert "16 帧" in total2 or "8 帧" in total2, total2
    # M32.2/3 分色：无异常时方向角标=蓝、动作角标=紫
    dbtn2 = w.matrix.dir_stack._buttons.get("E")
    assert "#4C8FD6" in dbtn2._badge.styleSheet(), "无异常方向角标应为蓝色"
    abtn2 = w.matrix.act_stack._buttons.get("idle")
    assert "#9C6ADE" in abtn2._badge.styleSheet(), "动作角标应为紫色"
    print("[3] OK 单部件帧数账目: body 8帧/组合 合计 16 帧(2动作时)")

    # 折叠「帧数账目」区块 → 内容隐藏，QSettings 已写（沿用老设置名 hud/visible）
    sec = w._stats_section
    assert sec.is_expanded()
    sec.header.click()
    app.processEvents()
    assert not card.isVisible() and not sec.is_expanded()
    assert w._settings.value("hud/visible", True, type=bool) is False
    # 再点开 → 恢复
    sec.header.click()
    app.processEvents()
    assert card.isVisible() and w._settings.value("hud/visible", True, type=bool) is True
    print("[4] OK 折叠联动: 隐藏/显示 + QSettings")

    print("\nALL PASS")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
