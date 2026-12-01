"""帧数账目（M44 阶段 3）：右栏里的「方向 × 动作」帧数总览，取代原来悬浮在画布右下角的 HUD。

为什么要有它
------------
以前想知道「这个资源每个方向、每个动作各有多少帧、有没有问题」，只能把鼠标悬停到画布右下角的
HUD 上展开，而且 HUD 还会挡住角色。现在改成右栏里一个常驻的小表格：

            E    SE    S    SW    W
    idle    8    8     8    8     8
    run     8⚠   8     8    8     8      ← ⚠ = 帧号断档 / 各部件帧数不一致（红色）
    attack  6    ·     6    6     6      ← · = 这个方向没有这个动作

- 一眼看全貌：格子里的数字就是帧数，红色 ⚠ 的格子有问题，悬停看详情
- 当前选中的（方向, 动作）金色边框；当前方向这一列、当前动作这一行有淡淡的金色底
- 点格子 = 同时切方向 + 动作；点上面的方向名 / 左边的动作名 = 只切方向 / 只切动作
- 表格下面列出有问题的行（最多 4 条），不用悬停也看得到

本文件只负责「显示」，帧数怎么统计仍在 core/stats.py（和以前的 HUD 同一份数据、同一个口径）。
"""
from __future__ import annotations

import html

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QLabel, QSizePolicy, QToolTip, QVBoxLayout, QWidget

from ..core.stats import ComboStat, HudStats

# 配色（与全局深色主题一致）
_C_CARD = QColor("#2A2E33")        # 有数据的格子底
_C_BORDER = QColor("#3A3F46")      # 格子边框
_C_GOLD = QColor("#D4AF37")        # 当前选中 / 合计
_C_TEXT = QColor("#E8E4D9")        # 正文（帧数）
_C_LABEL = QColor("#96A1AD")       # 表头、行名
_C_DIM = QColor("#5A616A")         # 「这里没有」的小点
_C_RED = QColor("#E24B4A")         # 有问题
_C_HOVER = QColor("#96A1AD")       # 鼠标悬停的格子边框
_GOLD_TINT = QColor(212, 175, 55, 22)    # 当前行/列的淡金底（半透明）

ROW_H = 26            # 每行高度
HEAD_H = 26           # 表头（方向名）高度
LABEL_MIN_W, LABEL_MAX_W = 40, 96       # 左边「动作名」那一列的宽度范围
BLANK_TEXT = "空"      # 整条序列都是全透明占位图（M36）


class AdMatrix(QWidget):
    """方向 × 动作 的帧数表格（只读 + 可点击跳转）。"""

    cell_clicked = Signal(str, str)      # 点了有数据的格子：(方向, 动作)
    direction_clicked = Signal(str)      # 点了表头的方向名
    action_clicked = Signal(str)         # 点了左边的动作名

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)                     # 不按鼠标也要收到移动（悬停高亮）
        self.setFocusPolicy(Qt.NoFocus)                 # 不抢键盘焦点：方向键要留给主窗口切方向/动作
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._dirs: list[str] = []                      # 列（方向）
        self._acts: list[str] = []                      # 行（动作）
        self._cells: dict[tuple[str, str], ComboStat] = {}
        self._current: tuple[str | None, str | None] = (None, None)
        self._blank: set[tuple[str, str]] = set()
        self._hover: tuple[str, str] | None = None
        font = QFont(self.font())
        font.setPixelSize(13)                           # 正文不小于 13px
        self.setFont(font)
        self._apply_height()

    # ---------------- 数据 ----------------
    def set_data(self, rows: list[ComboStat], tpl_dirs: list[str], tpl_acts: list[str],
                 current: tuple[str | None, str | None] = (None, None)) -> None:
        """全量刷新。

        列 = 模板里的全部方向（缺的方向显示小点，一眼看出缺了谁）+ 数据里模板外的方向（如「特效」）；
        行 = 数据里出现过的动作（按模板顺序，模板外的排最后）——没有任何方向有的动作不占一行。
        """
        self._cells = {(r.direction, r.action): r for r in rows}
        extra_dirs = sorted({r.direction for r in rows} - set(tpl_dirs))
        self._dirs = list(tpl_dirs) + extra_dirs
        present = {r.action for r in rows}
        self._acts = [a for a in tpl_acts if a in present] + sorted(present - set(tpl_acts))
        self._current = current
        self._hover = None
        self._apply_height()
        self.update()

    def clear(self) -> None:
        self.set_data([], [], [])

    def set_current(self, current: tuple[str | None, str | None]) -> None:
        if current != self._current:
            self._current = current
            self.update()

    def set_blank(self, blank: set[tuple[str, str]]) -> None:
        """空帧序列集合（M36 后台抽样的结果）：这些格子显示红色「空」。"""
        blank = set(blank)
        if blank != self._blank:
            self._blank = blank
            self.update()

    # ---------------- 给测试和外部用的查询 ----------------
    def dirs(self) -> list[str]:
        return list(self._dirs)

    def acts(self) -> list[str]:
        return list(self._acts)

    def has_cell(self, direction: str, action: str) -> bool:
        return (direction, action) in self._cells

    def cell_text(self, direction: str, action: str) -> str | None:
        """格子里显示的文字（没有数据返回 None）。"""
        r = self._cells.get((direction, action))
        if r is None:
            return None
        if (direction, action) in self._blank:
            return BLANK_TEXT
        return f"{r.count}⚠" if r.has_issues else str(r.count)

    def cell_issue(self, direction: str, action: str) -> bool:
        r = self._cells.get((direction, action))
        return bool(r is not None and (r.has_issues or (direction, action) in self._blank))

    def cell_rect(self, direction: str, action: str) -> QRectF | None:
        """某个格子在控件里的矩形（点击测试用）。"""
        if direction not in self._dirs or action not in self._acts:
            return None
        label_w, col_w = self._geom()
        i, j = self._dirs.index(direction), self._acts.index(action)
        return QRectF(label_w + i * col_w, HEAD_H + j * ROW_H, col_w, ROW_H)

    # ---------------- 尺寸 / 几何 ----------------
    def _apply_height(self) -> None:
        """高度 = 表头 + 每个动作一行；没有数据时高度为 0（显隐由 StatsCard 控制）。"""
        self.setFixedHeight(0 if not self._acts else HEAD_H + len(self._acts) * ROW_H + 2)

    def _geom(self) -> tuple[float, float]:
        """(动作名那一列的宽度, 每个方向列的宽度)。方向多了自动变窄，铺满整个控件宽度。"""
        fm = self.fontMetrics()
        label_w = max((fm.horizontalAdvance(a) for a in self._acts), default=0) + 14
        label_w = max(LABEL_MIN_W, min(LABEL_MAX_W, label_w))
        n = max(1, len(self._dirs))
        return float(label_w), max(1.0, (self.width() - label_w) / n)

    def _hit(self, pos: QPointF):
        """鼠标位置 → ("cell", 方向, 动作) / ("dir", 方向) / ("act", 动作) / None。"""
        label_w, col_w = self._geom()
        x, y = pos.x(), pos.y()
        if y < 0:
            return None
        if y < HEAD_H:
            if x >= label_w:
                i = int((x - label_w) // col_w)
                if 0 <= i < len(self._dirs):
                    return ("dir", self._dirs[i])
            return None
        j = int((y - HEAD_H) // ROW_H)
        if not (0 <= j < len(self._acts)):
            return None
        if x < label_w:
            return ("act", self._acts[j])
        i = int((x - label_w) // col_w)
        if 0 <= i < len(self._dirs):
            return ("cell", self._dirs[i], self._acts[j])
        return None

    # ---------------- 鼠标 ----------------
    def mouseMoveEvent(self, event) -> None:
        hit = self._hit(event.position())
        new = (hit[1], hit[2]) if hit and hit[0] == "cell" and (hit[1], hit[2]) in self._cells else None
        if new != self._hover:
            self._hover = new
            self.setCursor(Qt.PointingHandCursor if (new or (hit and hit[0] != "cell")) else Qt.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        hit = self._hit(event.position())
        if hit is None:
            return
        if hit[0] == "cell":
            if (hit[1], hit[2]) in self._cells:         # 空格子（这个方向没有这个动作）点了没反应
                self.cell_clicked.emit(hit[1], hit[2])
        elif hit[0] == "dir":
            self.direction_clicked.emit(hit[1])
        else:
            self.action_clicked.emit(hit[1])

    def event(self, ev) -> bool:
        """悬停提示：格子 → 这一项的详情（帧数 / 帧号范围 / 断档 / 不一致部件）。"""
        if ev.type() == QEvent.ToolTip:
            hit = self._hit(QPointF(ev.pos()))
            text = ""
            if hit and hit[0] == "cell" and (hit[1], hit[2]) in self._cells:
                text = self._tip(self._cells[(hit[1], hit[2])])
            elif hit and hit[0] == "dir":
                text = f"方向 {hit[1]}（点击切换到这个方向）"
            elif hit and hit[0] == "act":
                text = f"动作 {hit[1]}（点击切换到这个动作）"
            if text:
                QToolTip.showText(ev.globalPos(), text, self)
            else:
                QToolTip.hideText()
                ev.ignore()
            return True
        return super().event(ev)

    def _tip(self, r: ComboStat) -> str:
        lines = [f"{r.direction} · {r.action}：{r.count} 帧"]
        if r.first is not None and r.last is not None:
            lines.append("帧号 " + (f"{r.first}–{r.last}" if r.is_flat else f"{r.first:04d}–{r.last:04d}"))
        if r.source:
            lines.append(f"帧数取自 {r.source}（主件没有这个组合）")
        if r.gaps:
            lines.append(f"⚠ 缺帧 {r.gaps[:8]}{'…' if len(r.gaps) > 8 else ''}")
        for m in r.mismatch:
            lines.append(f"⚠ 与主件帧数不一致：{m}")
        if (r.direction, r.action) in self._blank:
            lines.append("⚠ 空帧：图片全透明（占位图）")
        return "\n".join(lines)

    # ---------------- 绘制 ----------------
    def paintEvent(self, event) -> None:
        if not self._acts:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        label_w, col_w = self._geom()
        cur_d, cur_a = self._current
        fm = p.fontMetrics()

        # 当前方向那一列、当前动作那一行：淡淡的金色底，帮助眼睛对齐到表头 / 行名
        if cur_d in self._dirs:
            i = self._dirs.index(cur_d)
            p.fillRect(QRectF(label_w + i * col_w, 0, col_w, HEAD_H + len(self._acts) * ROW_H), _GOLD_TINT)
        if cur_a in self._acts:
            j = self._acts.index(cur_a)
            p.fillRect(QRectF(0, HEAD_H + j * ROW_H, self.width(), ROW_H), _GOLD_TINT)

        # 表头：方向名
        for i, d in enumerate(self._dirs):
            p.setPen(_C_GOLD if d == cur_d else _C_LABEL)
            f = QFont(self.font())
            f.setBold(d == cur_d)
            p.setFont(f)
            p.drawText(QRectF(label_w + i * col_w, 0, col_w, HEAD_H), Qt.AlignCenter, d)
        # 行名：动作名
        for j, a in enumerate(self._acts):
            p.setPen(_C_GOLD if a == cur_a else _C_LABEL)
            f = QFont(self.font())
            f.setBold(a == cur_a)
            p.setFont(f)
            text = fm.elidedText(a, Qt.ElideRight, int(label_w) - 8)
            p.drawText(QRectF(4, HEAD_H + j * ROW_H, label_w - 6, ROW_H),
                       Qt.AlignVCenter | Qt.AlignLeft, text)

        # 格子
        for j, a in enumerate(self._acts):
            for i, d in enumerate(self._dirs):
                rect = QRectF(label_w + i * col_w, HEAD_H + j * ROW_H, col_w, ROW_H).adjusted(2, 2, -2, -2)
                r = self._cells.get((d, a))
                if r is None:
                    p.setPen(_C_DIM)
                    p.setFont(self.font())
                    p.drawText(rect, Qt.AlignCenter, "·")      # 没有这个组合
                    continue
                is_cur = (d == cur_d and a == cur_a)
                bad = r.has_issues or (d, a) in self._blank
                p.setPen(Qt.NoPen)
                p.setBrush(_C_CARD)
                p.drawRoundedRect(rect, 4, 4)
                # 边框：当前 = 金色粗框；有问题 = 红框；悬停 = 浅灰；其他 = 暗边
                if is_cur:
                    pen = QPen(_C_GOLD, 2)
                elif bad:
                    pen = QPen(_C_RED, 1)
                elif self._hover == (d, a):
                    pen = QPen(_C_HOVER, 1)
                else:
                    pen = QPen(_C_BORDER, 1)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
                # 文字：数字（有问题带 ⚠ 变红）；空帧显示「空」
                f = QFont(self.font())
                f.setBold(is_cur)
                p.setFont(f)
                p.setPen(_C_RED if bad else (_C_GOLD if is_cur else _C_TEXT))
                p.drawText(rect, Qt.AlignCenter, self.cell_text(d, a) or "")
        p.end()


class StatsCard(QWidget):
    """右栏「帧数账目」区块的内容：资源名 + 副标题 + 合计 + 方向×动作表格 + 问题清单。"""

    cell_clicked = Signal(str, str)
    direction_clicked = Signal(str)
    action_clicked = Signal(str)

    MAX_ISSUE_LINES = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)

        self._title_lbl = QLabel()
        self._title_lbl.setStyleSheet("color: #E8E4D9; font-size: 14px; font-weight: 600;")
        self._title_lbl.setWordWrap(True)
        self._sub_lbl = QLabel()
        self._sub_lbl.setStyleSheet("color: #96A1AD; font-size: 13px;")
        self._sub_lbl.setWordWrap(True)
        self._total_lbl = QLabel()
        self._total_lbl.setTextFormat(Qt.RichText)
        self._total_lbl.setStyleSheet("color: #D4AF37; font-size: 13px;")
        self._total_lbl.setWordWrap(True)
        self.grid = AdMatrix()
        self._issues_lbl = QLabel()
        self._issues_lbl.setTextFormat(Qt.RichText)
        self._issues_lbl.setWordWrap(True)
        self._issues_lbl.setStyleSheet("font-size: 13px;")
        self._empty_lbl = QLabel("选中左栏的资源后，这里显示每个方向、每个动作的帧数。")
        self._empty_lbl.setWordWrap(True)
        self._empty_lbl.setStyleSheet("color: #7A828C; font-size: 13px; padding: 2px 0;")

        for w in (self._title_lbl, self._sub_lbl, self._total_lbl, self.grid,
                  self._issues_lbl, self._empty_lbl):
            lay.addWidget(w)
        self.grid.cell_clicked.connect(self.cell_clicked)
        self.grid.direction_clicked.connect(self.direction_clicked)
        self.grid.action_clicked.connect(self.action_clicked)

        self._stats: HudStats | None = None
        self._blank: set[tuple[str, str]] = set()
        self.set_stats(None)

    # ---------------- 刷新 ----------------
    def set_stats(self, stats: HudStats | None, tpl=None) -> None:
        """全量刷新；stats 为 None（没选中资源）时只显示一行提示。"""
        self._stats = stats
        has = stats is not None and bool(stats.rows)
        for w in (self._title_lbl, self._sub_lbl, self._total_lbl, self.grid, self._issues_lbl):
            w.setVisible(has)
        self._empty_lbl.setVisible(not has)
        if not has:
            self.grid.clear()
            return
        self._title_lbl.setText(stats.title)
        self._sub_lbl.setText(stats.subtitle)
        tpl_dirs = list(tpl.directions) if tpl is not None else []
        tpl_acts = list(tpl.actions) if tpl is not None else []
        self.grid.set_data(stats.rows, tpl_dirs, tpl_acts, stats.current)
        self.grid.set_blank(self._blank)
        self._refresh_texts()

    def set_current(self, current: tuple[str | None, str | None]) -> None:
        self.grid.set_current(current)

    def set_blank(self, blank: set[tuple[str, str]]) -> None:
        """空帧集合变了（后台抽样回来）：格子红「空」+ 问题清单都要跟着变。"""
        self._blank = set(blank)
        self.grid.set_blank(self._blank)
        self._refresh_texts()

    def _refresh_texts(self) -> None:
        stats = self._stats
        if stats is None or not stats.rows:
            return
        n_dirs = len({r.direction for r in stats.rows})
        n_acts = len({r.action for r in stats.rows})
        bad_rows = [r for r in stats.rows if r.has_issues or (r.direction, r.action) in self._blank]
        total = f"合计 {stats.grand} 帧 · {n_dirs}方向 × {n_acts}动作"
        if bad_rows:
            total += f" <span style='color:#E24B4A;'>· ⚠ {len(bad_rows)} 处</span>"
        self._total_lbl.setText(total)
        if len(stats.totals) > 1:
            self._total_lbl.setToolTip("各部件帧数小计：\n" + "\n".join(f"{k} {v} 帧" for k, v in stats.totals.items()))
        else:
            self._total_lbl.setToolTip("")
        # 问题清单（不用悬停就能看到有什么问题）
        lines: list[str] = []
        for r in bad_rows[: self.MAX_ISSUE_LINES]:
            bits: list[str] = []
            if r.gaps:
                bits.append(f"缺帧 {r.gaps[:3]}{'…' if len(r.gaps) > 3 else ''}")
            bits.extend(r.mismatch)
            if (r.direction, r.action) in self._blank:
                bits.append("空帧占位")
            lines.append(f"<span style='color:#E24B4A;'>⚠ {html.escape(r.direction)}·{html.escape(r.action)}："
                         f"{html.escape('，'.join(bits))}</span>")
        if len(bad_rows) > self.MAX_ISSUE_LINES:
            lines.append(f"<span style='color:#96A1AD;'>…另有 {len(bad_rows) - self.MAX_ISSUE_LINES} 处</span>")
        self._issues_lbl.setText("<br>".join(lines))
        self._issues_lbl.setVisible(bool(lines))

    # ---------------- 给测试用 ----------------
    def issue_lines(self) -> list[str]:
        """问题清单的纯文字（每条一行）。"""
        if not self._issues_lbl.isVisibleTo(self) or not self._issues_lbl.text():
            return []
        import re
        return [re.sub(r"<[^>]+>", "", s) for s in self._issues_lbl.text().split("<br>")]
