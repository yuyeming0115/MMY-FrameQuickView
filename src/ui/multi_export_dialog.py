"""批量导出多个角色的弹窗（M46 阶段 1）。

它是「导出弹窗」（ExportDialog）的一个子类：格式、背景、尺寸、放大、标注、帧间距、输出目录这些选项
完全沿用，一行不重写；区别只有这几处：
    - 左边多了一个「角色清单」（带勾选框和搜索，默认带入左栏当前筛选出来的全部资源）
    - 不再有「导出哪个方向 / 动作」「当前动画」：改成「方向」「动作」两排勾选，限定每个角色导出哪些
    - 范围只剩两种：每个方向×动作各导出 1 个文件 / 每个方向导出 1 个展示合集
      （格式选「横条图 + 按方向排」时：每个角色的每个动作导出 1 张，各方向同一帧拼在一起）
    - 多了「文件整理」「文件名」「已存在的文件直接跳过」三项
每个角色一律用默认叠层（见 core/export/multi.py 开头的说明），所以这里没有「叠层」可选。

弹窗只负责「让用户选」，选完用 selected_targets() / dirs_filter() / actions_filter() / scope() /
flat() / short_names() / skip_existing() / options() / output_dir() 取结果；真正的导出在 MultiExportWorker 里。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QRadioButton, QVBoxLayout, QWidget,
)

from ..core.export.multi import MultiTarget, count_outputs, planned_outputs
from .export_dialog import ExportDialog

_MUTED = "color: #96A1AD;"

_LIST_QSS = """
QListWidget { background: #1E2023; border: 1px solid #3A3F46; border-radius: 6px; outline: none; }
QListWidget::item { padding: 4px 6px; color: #E8E4D9; }
QListWidget::item:hover { background: #2A2E33; }
QListWidget::item:disabled { color: #5A616A; }
"""
_SMALL_BTN_QSS = (
    "QPushButton { background: #2A2E33; border: 1px solid #3A3F46; border-radius: 6px;"
    " color: #E8E4D9; padding: 4px 10px; font-size: 13px; }"
    "QPushButton:hover { border-color: #D4AF37; color: #D4AF37; }"
)


class _TargetPanel(QWidget):
    """左边的角色清单：搜索框 + 全选 / 全不选 / 反选 + 带勾选框的列表。"""

    changed = Signal()                    # 勾选变了（弹窗据此刷新「预计导出 N 个」）

    def __init__(self, targets: list[MultiTarget], parent=None):
        super().__init__(parent)
        self.setFixedWidth(400)
        self._targets = targets
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        title = QLabel("选择要导出的角色")
        title.setStyleSheet("color: #D4AF37; font-size: 16px; font-weight: 600;")
        lay.addWidget(title)
        tip = QLabel("默认带入左栏当前筛选出的全部资源。想只导出一类（怪物 / BOSS…），先在左栏点分类再打开本窗口。")
        tip.setWordWrap(True)
        tip.setStyleSheet(_MUTED)
        lay.addWidget(tip)

        self.search = QLineEdit()
        self.search.setPlaceholderText("🔍 搜索 ID / 中文名…")
        self.search.textChanged.connect(self._apply_search)
        lay.addWidget(self.search)

        row = QHBoxLayout()
        row.setSpacing(6)
        for text, fn in (("全选", self.select_all), ("全不选", self.select_none), ("反选", self.invert)):
            b = QPushButton(text)
            b.setStyleSheet(_SMALL_BTN_QSS)
            b.setToolTip(f"{text}：只对当前搜索结果里看得见的角色生效")
            b.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)

        self.count_label = QLabel()
        self.count_label.setStyleSheet(_MUTED)
        lay.addWidget(self.count_label)

        self.list = QListWidget()
        self.list.setStyleSheet(_LIST_QSS)
        self.list.setSelectionMode(QListWidget.NoSelection)
        self.list.setMinimumHeight(380)
        self.list.setUniformItemSizes(True)
        self.list.setTextElideMode(Qt.ElideRight)                 # 太长的名字用省略号，鼠标放上去看全名
        self._items: list[QListWidgetItem] = []
        for t in targets:
            n = len(t.combos)
            item = QListWidgetItem(f"{t.label}  ·  {n} 个组合" if n else f"{t.label}  ·  无可导出内容")
            item.setToolTip(f"{t.label}\n能导出 {n} 个方向×动作" if n else f"{t.label}\n资源里没有可导出的方向×动作")
            if n:
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked)                    # 默认全选
            else:
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled & ~Qt.ItemIsUserCheckable)   # 没内容：灰掉不可选
            self.list.addItem(item)
            self._items.append(item)
        self.list.itemChanged.connect(self._on_item_changed)
        lay.addWidget(self.list, 1)
        self._update_count()

    # ---------------- 取结果 ----------------
    def checked_targets(self) -> list[MultiTarget]:
        """勾选了的角色（按清单顺序）。"""
        return [t for t, it in zip(self._targets, self._items)
                if it.flags() & Qt.ItemIsUserCheckable and it.checkState() == Qt.Checked]

    def visible_count(self) -> int:
        return sum(1 for it in self._items if not it.isHidden())

    # ---------------- 操作 ----------------
    def _bulk(self, fn) -> None:
        """批量改勾选：期间不发信号（改完统一发一次），否则几百个角色会刷新几百次。"""
        self.list.blockSignals(True)
        try:
            for it in self._items:
                if it.isHidden() or not (it.flags() & Qt.ItemIsUserCheckable):
                    continue
                it.setCheckState(fn(it.checkState() == Qt.Checked))
        finally:
            self.list.blockSignals(False)
        self._update_count()
        self.changed.emit()

    def select_all(self) -> None:
        self._bulk(lambda _on: Qt.Checked)

    def select_none(self) -> None:
        self._bulk(lambda _on: Qt.Unchecked)

    def invert(self) -> None:
        self._bulk(lambda on: Qt.Unchecked if on else Qt.Checked)

    def _apply_search(self, text: str) -> None:
        text = text.strip().lower()
        for t, it in zip(self._targets, self._items):
            it.setHidden(bool(text) and text not in t.label.lower() and text not in t.name.lower())
        self._update_count()

    def _on_item_changed(self, _item) -> None:
        self._update_count()
        self.changed.emit()

    def _update_count(self) -> None:
        total = sum(1 for it in self._items if it.flags() & Qt.ItemIsUserCheckable)
        self.count_label.setText(f"已选 {len(self.checked_targets())} / {total} 个角色"
                                 + (f"（搜索显示 {self.visible_count()} 个）" if self.search.text().strip() else ""))


def _check_grid(names: list[str], per_row: int = 5) -> tuple[QWidget, dict[str, QCheckBox]]:
    """一排排的勾选框（方向 / 动作筛选用）。"""
    host = QWidget()
    grid = QGridLayout(host)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(10)
    boxes: dict[str, QCheckBox] = {}
    for i, n in enumerate(names):
        cb = QCheckBox(n)
        cb.setChecked(True)
        boxes[n] = cb
        grid.addWidget(cb, i // per_row, i % per_row)
    return host, boxes


def _radio_row(options: list[tuple[str, str]]) -> tuple[QWidget, dict[str, QRadioButton]]:
    """一行单选按钮（互斥）。options = [(代号, 文字)]。"""
    host = QWidget()
    lay = QVBoxLayout(host)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(4)
    group = QButtonGroup(host)
    radios: dict[str, QRadioButton] = {}
    for code, text in options:
        rb = QRadioButton(text)
        group.addButton(rb)
        lay.addWidget(rb)
        radios[code] = rb
    return host, radios


def _add_rows(dlg: "MultiExportDialog", form, where: str, side: _TargetPanel,
              tpl_dirs: list[str], tpl_actions: list[str]) -> None:
    """往导出弹窗的表单里加批量导出专用的几行（由 ExportDialog.__init__ 在两个位置回调）。"""
    s = dlg._settings
    if where == "top":
        dlg._side = side
        side.changed.connect(dlg._refresh)
        # 方向 / 动作筛选：限定每个角色导出哪些（默认全选；上次取消勾选的会记住）
        tip = QLabel("只导出勾选的方向 / 动作（默认全部）。某个角色没有的组合会自动略过。")
        tip.setStyleSheet(_MUTED)
        form.addRow("筛选", tip)
        w, dlg._dir_checks = _check_grid(tpl_dirs, 5)
        form.addRow("方向", w)
        w, dlg._act_checks = _check_grid(tpl_actions, 5)
        form.addRow("动作", w)
        off_d = {x for x in s.value("multi/dirs_off", "", type=str).split(",") if x}
        off_a = {x for x in s.value("multi/acts_off", "", type=str).split(",") if x}
        for n, cb in dlg._dir_checks.items():
            cb.setChecked(n not in off_d)
            cb.toggled.connect(dlg._refresh)
        for n, cb in dlg._act_checks.items():
            cb.setChecked(n not in off_a)
            cb.toggled.connect(dlg._refresh)
    else:
        w, dlg._layout_radios = _radio_row([
            ("flat", "平铺：全部放在一个文件夹里，文件名带角色名（推荐，方便一起发给别人）"),
            ("folder", "每个角色一个文件夹"),
        ])
        form.addRow("文件整理", w)
        w, dlg._name_radios = _radio_row([
            ("full", "ID + 中文名（如 501031001_昆仑剑侠「剑」武器_attack_SE）"),
            ("id", "只用 ID（如 501031001_attack_SE）"),
        ])
        form.addRow("文件名", w)
        dlg._skip_chk = QCheckBox("已存在的文件直接跳过（中途停了，再导出一次就只补没做完的）")
        form.addRow("", dlg._skip_chk)
        dlg._layout_radios["flat" if s.value("multi/flat", True, type=bool) else "folder"].setChecked(True)
        dlg._name_radios["id" if s.value("multi/short", False, type=bool) else "full"].setChecked(True)
        dlg._skip_chk.setChecked(s.value("multi/skip", False, type=bool))
        for rb in (*dlg._layout_radios.values(), *dlg._name_radios.values()):
            rb.toggled.connect(dlg._refresh)


class MultiExportDialog(ExportDialog):
    def __init__(self, parent, *, targets: list[MultiTarget], tpl_dirs: list[str],
                 tpl_actions: list[str], fps: int, default_dir: Path, settings: QSettings,
                 frame_index: int = 0):
        """
        targets      要列在清单里的角色（MultiTarget：名字、能导出的方向×动作）
        tpl_dirs / tpl_actions   模板里的全部方向 / 动作（「方向」「动作」两排勾选用）
        fps          默认帧率（预览当前的 FPS）
        frame_index  「各方向拼一张」默认取第几帧（从 0 开始）
        """
        side = _TargetPanel(targets)
        super().__init__(
            parent, name="批量导出多个角色", subtitle="", layers="", fps=fps,
            default_dir=default_dir, rel_path="批量/x", settings=settings,
            scopes={"direction": 2, "all": 2}, scope="all", direction="", action="",
            showcase_actions=None, frame_index=frame_index, side_widget=side,
            extra_rows=lambda dlg, form, where: _add_rows(dlg, form, where, side, tpl_dirs, tpl_actions),
        )
        self.setWindowTitle("批量导出多个角色")
        self._scope_radios["all"].setEnabled(True)
        self._scope_radios["all"].setChecked(True)
        self._refresh()

    # ---------------- 范围：只剩两种 ----------------
    def _apply_scope_texts(self) -> None:
        rb = self._scope_radios
        for k in ("current", "direction"):              # 单个导出才有的范围：隐藏
            rb[k].setVisible(False)
            rb[k].setEnabled(False)
        if self._dirs_mode():
            rb["all"].setText("每个角色的每个动作导出 1 张图（各方向的同一帧拼在一起）")
            rb["showcase"].setText("每个方向导出 1 个展示合集（按方向排时不适用）")
            rb["showcase"].setEnabled(False)
        else:
            rb["all"].setText("每个方向×动作各导出 1 个文件")
            rb["showcase"].setText("每个方向导出 1 个展示合集（把选中的动作首尾相接）")
            rb["showcase"].setEnabled(True)
        rb["all"].setEnabled(True)
        if not rb["all"].isChecked() and not (rb["showcase"].isChecked() and rb["showcase"].isEnabled()):
            rb["all"].setChecked(True)

    def _refresh_inner(self) -> None:
        super()._refresh_inner()
        opts = self.options()
        sel = self._side.checked_targets()
        scope = self.scope()
        n = count_outputs(sel, opts, scope, self.dirs_filter(), self.actions_filter())
        unit = "个文件夹" if opts.fmt == "pngseq" else "个文件"
        self._sub_lbl.setText(f"已选 {len(sel)} 个角色 · 预计导出 {n} {unit}")
        self._layer_lbl.setText("叠层：每个角色都用默认叠层（自己的部件 + 同形象组合 + 影子），"
                                "不带预览里手动关掉的层和手动穿戴的翅膀 / 特效")
        out = self.output_dir()
        if not sel:
            note = "还没有勾选角色。"
        elif n == 0:
            note = "按现在的方向 / 动作筛选，没有可导出的内容。"
        else:
            sample = planned_outputs(sel[:1], opts, scope, out, self.dirs_filter(), self.actions_filter(),
                                     self.flat(), self.short_names())
            eg = sample[0].name if sample else ""
            where = f"{out}" if self.flat() else f"{out}\\（每个角色一个文件夹）"
            note = f"将保存到：{where}\n文件名例如：{eg}"
            if n > 500:
                note += f"\n文件比较多（{n} 个），可能要几分钟；随时能取消，勾上「已存在的文件直接跳过」后再导出一次可以接着做。"
        self.path_note.setText(note)

    # ---------------- 校验 / 保存 ----------------
    def accept(self) -> None:
        if not self._side.checked_targets():
            QMessageBox.warning(self, "批量导出", "请先在左边勾选要导出的角色")
            return
        if not any(cb.isChecked() for cb in self._dir_checks.values()) or \
                not any(cb.isChecked() for cb in self._act_checks.values()):
            QMessageBox.warning(self, "批量导出", "方向和动作至少各勾选一个")
            return
        super().accept()

    def _save(self) -> None:
        super()._save()
        s = self._settings
        s.setValue("multi/flat", self.flat())
        s.setValue("multi/short", self.short_names())
        s.setValue("multi/skip", self.skip_existing())
        s.setValue("multi/dirs_off", ",".join(n for n, cb in self._dir_checks.items() if not cb.isChecked()))
        s.setValue("multi/acts_off", ",".join(n for n, cb in self._act_checks.items() if not cb.isChecked()))
        s.sync()

    # ---------------- 给调用方取结果 ----------------
    def selected_targets(self) -> list[MultiTarget]:
        return self._side.checked_targets()

    def dirs_filter(self) -> set[str] | None:
        """勾选的方向；全部勾选返回 None（= 不筛选，这样模板外的方向如「特效」也会导出）。"""
        on = {n for n, cb in self._dir_checks.items() if cb.isChecked()}
        return None if len(on) == len(self._dir_checks) else on

    def actions_filter(self) -> set[str] | None:
        """勾选的动作；全部勾选返回 None（同上）。"""
        on = {n for n, cb in self._act_checks.items() if cb.isChecked()}
        return None if len(on) == len(self._act_checks) else on

    def flat(self) -> bool:
        """True = 平铺（所有文件放一个文件夹，文件名带角色名）；False = 每个角色一个文件夹。"""
        return self._layout_radios["flat"].isChecked()

    def short_names(self) -> bool:
        """True = 文件名只用 ID。"""
        return self._name_radios["id"].isChecked()

    def skip_existing(self) -> bool:
        return self._skip_chk.isChecked()
