"""左栏部件列表：按 ID 分组 + 中文名 + 可搜索 + 分类 chips 过滤 + 缺漏红点 + 内联改名。

- 组头显示 `502019 · 杜如晦`（来自 NameMap，无映射则只显示 ID）
- 过滤框下方一行分类 chips（主角/伙伴/怪物/BOSS/NPC/坐骑/翅膀/特效，来自模板
  categories 规则），单击过滤、再点取消，与搜索框叠加（AND）
- 组头 F2/双击可改中文名，回车写回匹配表 txt
- ↑↓ 键移动、回车打开（QTreeWidget 原生支持）
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QSize, QRectF
from PySide6.QtGui import (QColor, QBrush, QGuiApplication, QIcon, QPixmap, QPainter,
                           QPen, QFont, QFontMetrics)
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLineEdit, QLabel, QMenu, QPushButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QAbstractItemView, QHeaderView, QWidget, QSizePolicy,
)

from .hover_scroll import enable_hover_scroll
from .flow_layout import FlowLayout

from ..core.cleanup import cleanup_target_parts, collect_extra_cleanup_items
from ..core.namemap import NameMap
from ..core.rarity import RARITY_ORANGE, RARITY_RED, rarity_label
from ..core.scanner import PartData, ScanResult, level_label
from ..core.template import Template

GOLD = QColor("#D4AF37")
SUB = QColor("#96A1AD")
TEXT = QColor("#E8E4D9")

# M51：卡面品质配色（沿用 MMY Studio `RarityStyle` 的常量，两个软件看起来是一套）
RARITY_PALETTE: dict[str, dict] = {
    RARITY_RED: {
        "text": "👑 红卡",
        "fg": QColor("#FFD8A8"),               # 徽章字色
        "border": QColor("#FF5666"),
        "bg": QColor(82, 13, 23, 240),         # 暗绯红底
        "name": QColor("#FF6B78"),             # 组头文字色
        "id": QColor("#FF7A85"),
    },
    RARITY_ORANGE: {
        "text": "◆ 橙卡",
        "fg": QColor("#FFD07A"),
        "border": QColor("#FFAA3B"),
        "bg": QColor(56, 31, 10, 235),         # 暗金棕底
        "name": QColor("#FFD07A"),
        "id": QColor("#E29B42"),
    },
}
BADGE_H = 20                                   # 品质徽章图标高（px）
BADGE_EXTRA_W = 62                             # 徽章占用的额外宽度（估算列宽用）
_BADGE_CACHE: dict[str, QIcon] = {}


def _rarity_badge_icon(rar: str) -> QIcon | None:
    """M51：画品质徽章（暗底 + 品质色描边的小圆角胶囊），按品质缓存。"""
    pal = RARITY_PALETTE.get(rar)
    if pal is None:
        return None
    icon = _BADGE_CACHE.get(rar)
    if icon is not None:
        return icon
    text = pal["text"]
    font = QFont()
    font.setPixelSize(12)
    font.setBold(True)
    fm = QFontMetrics(font)
    w = fm.horizontalAdvance(text) + 12
    pm = QPixmap(max(1, w), BADGE_H)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(QPen(pal["border"], 1))
    p.setBrush(QBrush(pal["bg"]))
    p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, BADGE_H - 1), 5, 5)
    p.setPen(QPen(pal["fg"]))
    p.setFont(font)
    p.drawText(QRectF(0, 0, w, BADGE_H), Qt.AlignCenter, text)
    p.end()
    icon = QIcon(pm)
    _BADGE_CACHE[rar] = icon
    return icon

CHIP_STYLE = (
    "QPushButton { background: #2A2E33; border: 1px solid #3A3F46; border-radius: 4px;"
    " color: #96A1AD; padding: 2px 10px; font-size: 13px; }"
    "QPushButton:checked { color: #D4AF37; border-color: #D4AF37;"
    " background: rgba(212,175,55,0.12); }"
    "QPushButton:hover { border-color: #D4AF37; color: #D4AF37; }"
)

# 列宽不再硬编码：树第 0 列在 resizeEvent 里跟随容器宽度（容器宽 - 折叠按钮 28 - padding 12 ≈ - 40）。
# 容器允许拖动范围 220~480，列宽自然跟动。
LIST_COL_MIN_WIDTH = 160       # 列宽下限（防止 splitter 拖太小时列被压到 0）
LIST_COL_PADDING = 40           # 容器宽 - 折叠按钮 28 - 内边距 12


class PartList(QFrame):
    part_selected = Signal(object)  # PartData
    group_selected = Signal(str)    # 组 key（点击组头时触发：ID 组=res_id，套装组=父文件夹路径）
    pick_namemap = Signal()         # 点击「📖 选择匹配表」按钮时触发，app 打开文件选择
    clean_extra_requested = Signal(str)  # M43：左栏右键清理多余动作（传树项 key）
    export_requested = Signal(str)       # M45：左栏右键「导出该资源全部动画」（传树项 key）
    batch_export_requested = Signal()    # M46：点「⤓」按钮 / 右键「批量导出当前筛选的资源」（导出多个角色）
    part_scale_requested = Signal(str, float)  # M48：左栏右键「缩放该部件」(资源名, 缩放系数)
    group_scale_requested = Signal(str, float)  # M49：组头右键「整组缩放」(组 key, 缩放系数)
    layer_scatter_requested = Signal(str)       # M49：组头右键「按层导出散帧」(组 key)
    rarity_change_requested = Signal(str, str)  # M51：组头右键「设为红卡 / 橙卡 / 普通」(res_id, "red"/"orange"/"" )
    scale_of = None                      # M48：查某资源当前缩放系数的函数（由 app 注入），(资源名) → float
    group_parts_of = None                # M49：查某组可缩放部件的资源名列表（由 app 注入），(组 key) → list[str]
    rarity_of = None                     # M51：查某角色当前品质的函数（由 app 注入），(res_id) → "red"/"orange"/""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._parts: dict[str, PartData] = {}   # folder str -> PartData
        self._namemap: NameMap | None = None
        self._result: ScanResult | None = None
        self._tpl: Template | None = None
        self._loading = False                    # 防止 itemChanged 递归
        self._fills_check = False                # M37 起默认关（🟠 降噪）；启动时 app 会同步实际值

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        # 过滤框 + 折叠/展开 toggle
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(4)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("🔍 过滤部件 / 中文名…")
        self.filter_edit.textChanged.connect(self._apply_filter)
        filter_row.addWidget(self.filter_edit, 1)

        self.collapse_btn = QPushButton("▶")
        self.collapse_btn.setFixedWidth(28)
        self.collapse_btn.setToolTip("折叠 / 展开 所有 ID 组")
        self.collapse_btn.setStyleSheet(
            "QPushButton { background: #2A2E33; border: 1px solid #3A3F46; border-radius: 6px;"
            " color: #96A1AD; padding: 4px 0; font-size: 13px; }"
            "QPushButton:hover { border-color: #D4AF37; color: #D4AF37; }"
        )
        self.collapse_btn.clicked.connect(self._toggle_collapse)
        filter_row.addWidget(self.collapse_btn)

        # 「📖 选择匹配表」按钮：手动指定 ID-中文名映射 txt，
        # 兜底自动发现失败 / QSettings 失效的情况，比顶部菜单更直观。
        self.map_btn = QPushButton("📖")
        self.map_btn.setFixedWidth(28)
        self.map_btn.setToolTip("选择 ID-中文名匹配表（手动指定 txt）")
        self.map_btn.setStyleSheet(
            "QPushButton { background: #2A2E33; border: 1px solid #3A3F46; border-radius: 6px;"
            " color: #96A1AD; padding: 4px 0; font-size: 13px; }"
            "QPushButton:hover { border-color: #D4AF37; color: #D4AF37; }"
        )
        self.map_btn.clicked.connect(lambda: self.pick_namemap.emit())
        filter_row.addWidget(self.map_btn)

        # 「⤓」按钮：批量导出当前筛选出来的全部资源（M46）。先用上面的搜索框 / 下面的分类筛好，再点它
        self.batch_btn = QPushButton("⤓")
        self.batch_btn.setFixedWidth(28)
        self.batch_btn.setToolTip("批量导出当前筛选出来的全部资源（横条图 / 动画）\n"
                                  "先用搜索框或分类筛好，再点这里  ·  快捷键 Ctrl+Shift+E")
        self.batch_btn.setStyleSheet(
            "QPushButton { background: #2A2E33; border: 1px solid #3A3F46; border-radius: 6px;"
            " color: #96A1AD; padding: 4px 0; font-size: 13px; }"
            "QPushButton:hover { border-color: #D4AF37; color: #D4AF37; }"
        )
        self.batch_btn.clicked.connect(lambda: self.batch_export_requested.emit())
        filter_row.addWidget(self.batch_btn)
        layout.addLayout(filter_row)

        # 分类 chips 行（M21）：过滤框正下方，流式换行；只显示当前结果存在的分类
        self._category_order: list[str] = []        # 模板 categories 顺序
        self._active_category: str = ""             # "" = 全部
        self._active_rarity: str = ""               # M51：品质筛选 ""/"red"/"orange"
        self._chips: dict[str, QPushButton] = {}    # category(""=全部) / "rarity:red" -> chip
        self._chips_host = QWidget()
        self._chips_host.setStyleSheet("background: transparent;")
        self._chips_layout = FlowLayout(self._chips_host, margin=0, spacing=4)
        self._chips_host.hide()
        layout.addWidget(self._chips_host)

        self._all_expanded = False  # 默认折叠（▶ 状态）；rebuild 后所有 ID 组收起

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIconSize(QSize(62, BADGE_H))      # M51：品质徽章图标（只有红/橙卡组头有）
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(14)
        self.tree.setEditTriggers(QAbstractItemView.EditKeyPressed | QAbstractItemView.SelectedClicked)
        self.tree.itemSelectionChanged.connect(self._on_select)
        self.tree.itemChanged.connect(self._on_item_changed)
        # 滚动条按需出现；overlay 样式下隐藏时不占布局空间，避免切换条目时宽度回弹。
        self.tree.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        enable_hover_scroll(self.tree)  # 鼠标离开自动隐藏滚动条
        self.tree.setUniformRowHeights(True)        # 行高一致 = sizeHint 不抖
        self.tree.setExpandsOnDoubleClick(False)
        # 右键菜单：复制 ID / ID·中文名 / 文件夹路径
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._on_context_menu)
        # 锁定第 0 列宽度 = 不再随「最长可见条目」自动 resize 导致侧栏扩缩。
        header = self.tree.header()
        header.setStretchLastSection(False)              # 关键：关闭末列自动拉伸，Fixed 才真正生效
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        # 初始化时按当前容器宽（此时 = 220，setMinimumWidth 触发）算一列宽，
        # 后续真正拖 splitter 时由 resizeEvent 同步刷新。
        header.resizeSection(0, max(LIST_COL_MIN_WIDTH, self.width() - LIST_COL_PADDING))
        layout.addWidget(self.tree, 1)

        self.count_label = QLabel("未加载")
        self.count_label.setStyleSheet("color: #96A1AD; font-size: 13px; padding: 2px 4px;")
        layout.addWidget(self.count_label)

        # 左栏宽度允许 splitter 拖动：220~480 区间。
        #   - setMinimumWidth(220) 防 splitter 拖太小看不到 ID；
        #   - setMaximumWidth(480) 防左栏过大挤压右栏画布；
        #   - 树内列宽由 resizeEvent 同步跟随容器宽 = self.width() - 40。
        # 之前 setFixedWidth(220) 锁死导致长 ID+中文（如"50142004 · 月河郡主(琴)·发"）出省略号。
        self.setMinimumWidth(220)
        self.setMaximumWidth(480)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(max(220, self.width()), 600)

    def resizeEvent(self, event) -> None:
        """容器宽度变化（splitter 拖动）时，同步树第 0 列宽 = 容器宽 - 折叠按钮 28 - padding 12。"""
        super().resizeEvent(event)
        new_w = max(LIST_COL_MIN_WIDTH, self.width() - LIST_COL_PADDING)
        header = self.tree.header()
        if header.sectionSize(0) != new_w:
            header.resizeSection(0, new_w)

    def preferred_width(self) -> int | None:
        """M39：按当前最长条目估算左栏理想宽度（含内边距），供 app 自适应加宽。

        仅估算组头/子项文本宽度（emoji 等宽字符可能略低估，padding 已留余量）；
        结果夹在 [最小宽, 面板最大宽] 区间。无数据返回 None。
        """
        if self._result is None:
            return None
        fm = self.tree.fontMetrics()
        longest = 0
        for i in range(self.tree.topLevelItemCount()):
            grp_item = self.tree.topLevelItem(i)
            badge = BADGE_EXTRA_W if not grp_item.icon(0).isNull() else 0   # M51：品质徽章
            longest = max(longest, fm.horizontalAdvance(grp_item.text(0)) + badge)
            for j in range(grp_item.childCount()):
                longest = max(longest, fm.horizontalAdvance(grp_item.child(j).text(0)))
        if longest <= 0:
            return None
        return max(LIST_COL_MIN_WIDTH, min(self.maximumWidth(), longest + LIST_COL_PADDING))

    # ---------------- 数据 ----------------
    def set_namemap(self, namemap: NameMap) -> None:
        self._namemap = namemap

    def set_template(self, tpl: Template | None) -> None:
        """模板分类顺序（chips 顺序与模板 categories 配置一致）。"""
        self._tpl = tpl
        self._category_order = tpl.category_names() if tpl else []

    def set_fills_check(self, enabled: bool) -> None:
        """fills 警告检测开关：关闭后左栏不再显示 🟠 橙点（🔴 红点缺漏不受影响）。

        轻量路径：只更新现有条目的标记文本，不重建树——重建会触发选择变化，
        导致 A/B 区重新解码（资源多时明显卡顿）。
        """
        if self._fills_check == enabled:
            return
        self._fills_check = enabled
        self._refresh_dots()

    def _refresh_dots(self) -> None:
        """遍历现有树条目，仅更新 🔴/🟠 标记（不重建、不触发选择变化）。"""
        if self._result is None:
            return
        grp_by_id = {g.key: g for g in self._result.groups}
        self._loading = True   # 防 setText 触发 itemChanged 走改名回写逻辑
        try:
            for i in range(self.tree.topLevelItemCount()):
                grp_item = self.tree.topLevelItem(i)
                key = grp_item.data(0, Qt.UserRole) or ""
                if not key.startswith("GRP:"):
                    continue
                grp = grp_by_id.get(key[4:])
                if grp is None:
                    continue
                text = grp_item.text(0).replace("  🔴", "").replace("  🟠", "")
                if grp.has_issues:
                    text += "  🔴"
                elif self._fills_check and grp.has_warnings:
                    text += "  🟠"
                grp_item.setText(0, text)
                for j in range(grp_item.childCount()):
                    child = grp_item.child(j)
                    pd = self._parts.get(child.data(0, Qt.UserRole))
                    if pd is None:
                        continue
                    ctext = child.text(0).replace("  🔴", "").replace("  🟠", "")
                    if pd.has_issues:
                        ctext += "  🔴"
                    elif self._fills_check and pd.has_warnings:
                        ctext += "  🟠"
                    child.setText(0, ctext)
        finally:
            self._loading = False

    def load_result(self, result: ScanResult) -> None:
        self._result = result
        self._rebuild()
        # 默认选中第一个部件
        for i in range(self.tree.topLevelItemCount()):
            grp_item = self.tree.topLevelItem(i)
            if grp_item.childCount() > 0:
                self.tree.setCurrentItem(grp_item.child(0))
                break

    def refresh_names(self) -> None:
        """匹配表热更新后刷新显示（保持当前选中）。"""
        current = None
        items = self.tree.selectedItems()
        if items:
            current = items[0].data(0, Qt.UserRole)
        self._rebuild()
        if current:
            self._select_by_key(current)

    def _rebuild(self) -> None:
        if self._result is None:
            return
        self._loading = True
        try:
            self.tree.clear()
            self._parts.clear()

            for grp in self._result.groups:
                if grp.is_outfit:
                    # 套装组（M23）：显示父文件夹名（去 _部件 后缀）+ 套装标记，不查匹配表
                    header = f"{grp.display_name}（套装·{len(grp.parts)}件）"
                elif grp.is_variant:
                    # M36.1：worldboss 变体主项：`504004_世界BOSS · 黑龙王`
                    cn = self._namemap.lookup(grp.parts[0].name, grp.res_id) \
                        if (self._namemap and grp.parts) else None
                    header = grp.display_name + (f" · {cn}" if cn else "")
                else:
                    header = grp.res_id
                    if self._namemap:
                        # 用组内任意部件的文件夹名做精确查找
                        first = grp.parts[0]
                        header = self._namemap.display(first.name, grp.res_id)
                    if getattr(grp, "level", ""):
                        header += f" · {level_label(grp.level)}"
                if grp.has_issues:
                    header += "  🔴"
                elif self._fills_check and grp.has_warnings:
                    header += "  🟠"
                grp_item = QTreeWidgetItem([header])
                grp_item.setForeground(0, QBrush(SUB))
                grp_item.setData(0, Qt.UserRole, "GRP:" + grp.key)
                grp_item.setData(0, Qt.UserRole + 1, grp.category)
                # M51：卡面品质（红卡 / 橙卡）→ 组头徽章 + 文字染品质色；普通卡保持原样
                rar = self._rarity_of_res(grp.res_id)
                grp_item.setData(0, Qt.UserRole + 2, rar)
                if rar:
                    grp_item.setIcon(0, _rarity_badge_icon(rar))
                    grp_item.setForeground(0, QBrush(RARITY_PALETTE[rar]["name"]))
                # 组头可选中（叠层显示）；ID 组可编辑（F2 改名写匹配表），套装组不可
                flags = grp_item.flags() | Qt.ItemIsSelectable
                if not grp.is_outfit:
                    flags |= Qt.ItemIsEditable
                grp_item.setFlags(flags)
                self.tree.addTopLevelItem(grp_item)

                # 影子归属：组内同 ID 主件（武器影子/身体影子），套装跨 ID 双影子可区分
                sibs = [(q.res_id, q.part) for q in grp.parts]
                for pd in grp.parts:
                    if pd.is_flat:
                        # 特效层（M25）：显示匹配表中文名（如 游龙「环绕特效」），兜底「特效」
                        cn = (self._namemap.lookup(pd.name, pd.res_id) or "特效") \
                            if self._namemap else "特效"
                    elif self._namemap:
                        cn, _ = self._namemap.part_cn_in(pd.part, pd.res_id, sibs)
                    else:
                        cn = pd.part or "（整体资源）"
                    if grp.is_outfit:
                        # 套装组跨 ID：子项 = `ID 中文`（如 501031005 武器影子）
                        label = f"{pd.res_id} {cn}"
                    else:
                        if pd.part == "worldboss":
                            # M36：变体组内子行只写「世界BOSS」（组头已含 ID 与中文名）；
                            # 混编组（套装内）则补 ID 中文名区分
                            if grp.is_variant:
                                label = "世界BOSS"
                            else:
                                id_cn = self._namemap.lookup(pd.name, pd.res_id) \
                                    if self._namemap else None
                                label = f"世界BOSS · {id_cn}" if id_cn else "世界BOSS"
                        else:
                            label = pd.part if pd.part else "（整体资源）"
                            if self._namemap:
                                label = f"{label} · {cn}"
                    if pd.has_issues:
                        label += "  🔴"
                    elif self._fills_check and pd.has_warnings:
                        label += "  🟠"
                    child = QTreeWidgetItem([label])
                    child.setData(0, Qt.UserRole, str(pd.folder))
                    child.setFlags(child.flags() & ~Qt.ItemIsEditable)
                    child.setForeground(0, QBrush(GOLD if pd.part else TEXT))
                    grp_item.addChild(child)
                    self._parts[str(pd.folder)] = pd
                grp_item.setExpanded(False)   # 默认折叠：只显示 ID/角色 组头，点击 ▼ 展开

            self._rebuild_chips()
            self._apply_filter(self.filter_edit.text())
        finally:
            self._loading = False

    # ---------------- M51：品质 chips / 过滤 ----------------
    def _rebuild_chips(self) -> None:
        """按当前扫描结果重建 chips：分类（模板顺序）+ 卡面品质（红卡/橙卡）。

        M51：红/橙卡 chip 只在实际有这种组时出现；分类不足以成行但存在品质组时
        仍显示整行（只有品质 chip 也值得筛）。
        """
        for btn in self._chips.values():
            btn.hide()
            btn.deleteLater()
        self._chips.clear()
        self._active_category = ""
        self._active_rarity = ""
        if self._result is None:
            self._chips_host.hide()
            return
        present = {g.category for g in self._result.groups if g.category}
        names = [c for c in self._category_order if c in present]
        # 统计各组头品质（data UserRole+2 在建树时写入）
        rar_counts = {RARITY_RED: 0, RARITY_ORANGE: 0}
        for i in range(self.tree.topLevelItemCount()):
            r = self.tree.topLevelItem(i).data(0, Qt.UserRole + 2) or ""
            if r in rar_counts:
                rar_counts[r] += 1
        rar_present = [r for r in (RARITY_RED, RARITY_ORANGE) if rar_counts[r] > 0]
        if len(names) < 2 and not rar_present:   # 没分类也没品质 → 隐藏整行，不占左栏空间
            self._chips_host.hide()
            return
        self._make_chip("全部", "")
        for name in names:
            self._make_chip(name, name)
        for r in rar_present:
            self._make_rarity_chip(r, rar_counts[r])
        self._chips_host.show()
        self._sync_chips()

    def _make_chip(self, text: str, category: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setCheckable(True)
        btn.setFixedHeight(24)
        btn.setStyleSheet(CHIP_STYLE)
        btn.setToolTip(f"只看「{text}」类资源（再点一次取消）")
        btn.clicked.connect(lambda _=False, c=category: self._on_chip_clicked(c))
        self._chips_layout.addWidget(btn)
        self._chips[category] = btn
        return btn

    def _make_rarity_chip(self, rarity: str, count: int) -> QPushButton:
        """M51：卡面品质筛选 chip（👑 红卡 (N) / ◆ 橙卡 (N)），与分类/搜索叠加（AND）。"""
        btn = QPushButton(f"{rarity_label(rarity)} ({count})")
        btn.setCheckable(True)
        btn.setFixedHeight(24)
        btn.setStyleSheet(CHIP_STYLE)
        btn.setToolTip(f"只看「{rarity_label(rarity)}」角色（再点一次取消）")
        btn.clicked.connect(lambda _=False, r=rarity: self._on_rarity_chip_clicked(r))
        self._chips_layout.addWidget(btn)
        self._chips["rarity:" + rarity] = btn
        return btn

    def _on_chip_clicked(self, category: str) -> None:
        if not category or self._active_category == category:
            self._active_category = ""    # 点「全部」或再点当前 chip → 取消过滤
        else:
            self._active_category = category
        self._sync_chips()
        self._apply_filter(self.filter_edit.text())

    def _on_rarity_chip_clicked(self, rarity: str) -> None:
        """M51：品质 chip 开关（单选：再点取消）。"""
        self._active_rarity = "" if self._active_rarity == rarity else rarity
        self._sync_chips()
        self._apply_filter(self.filter_edit.text())

    def _sync_chips(self) -> None:
        rar = getattr(self, "_active_rarity", "")
        for key, btn in self._chips.items():
            if key.startswith("rarity:"):
                btn.setChecked(key[len("rarity:"):] == rar)
            else:
                btn.setChecked(key == self._active_category)

    def _refresh_count(self) -> None:
        if self._result is None:
            return
        n_issue = sum(1 for p in self._result.parts if p.has_issues)
        text = (f"共 {len(self._result.parts)} 项 · 按 ID 分组 · {n_issue} 项缺漏"
                + (f" · 忽略 {len(self._result.ignored)}" if self._result.ignored else ""))
        labels = []
        if self._active_category:
            labels.append(self._active_category)
        if getattr(self, "_active_rarity", ""):
            labels.append(rarity_label(self._active_rarity))
        if labels:
            total = self.tree.topLevelItemCount()
            visible = sum(1 for i in range(total)
                          if not self.tree.topLevelItem(i).isHidden())
            text = f"{' / '.join(labels)} · {visible}/{total} 组 · " + text
        self.count_label.setText(text)

    def _select_by_key(self, key: str) -> None:
        for i in range(self.tree.topLevelItemCount()):
            grp_item = self.tree.topLevelItem(i)
            # 先检查组头本身（key = "GRP:xxxx"）
            if grp_item.data(0, Qt.UserRole) == key:
                self.tree.setCurrentItem(grp_item)
                return
            # 再检查子项（key = "xxxx_part"）
            for j in range(grp_item.childCount()):
                child = grp_item.child(j)
                if child.data(0, Qt.UserRole) == key:
                    self.tree.setCurrentItem(child)
                    return

    def visible_group_keys(self) -> list[str]:
        """当前筛选（搜索文字 + 分类）后看得见的资源组的 key（不带 GRP: 前缀），按左栏显示顺序。"""
        keys: list[str] = []
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            key = item.data(0, Qt.UserRole) or ""
            if not item.isHidden() and key.startswith("GRP:"):
                keys.append(key[4:])
        return keys

    def current_key(self) -> str | None:
        """当前选中项的 key（如 GRP:50103101 或 50103101_weapon），无选中返回 None。"""
        items = self.tree.selectedItems()
        if not items:
            return None
        return items[0].data(0, Qt.UserRole)

    def _apply_filter(self, text: str) -> None:
        """分类 chips + 品质 chips（M51）+ 搜索文字叠加过滤（AND）。"""
        text = text.strip().lower()
        cat = self._active_category
        rar = getattr(self, "_active_rarity", "")
        for i in range(self.tree.topLevelItemCount()):
            grp_item = self.tree.topLevelItem(i)
            cat_ok = (not cat) or (grp_item.data(0, Qt.UserRole + 1) or "") == cat
            rar_ok = (not rar) or ((grp_item.data(0, Qt.UserRole + 2) or "") == rar)
            grp_hit = text in grp_item.text(0).lower()
            visible_children = 0
            for j in range(grp_item.childCount()):
                child = grp_item.child(j)
                hit = (cat_ok and rar_ok
                       and ((not text) or grp_hit or text in child.text(0).lower()))
                child.setHidden(not hit)
                visible_children += int(hit)
            grp_item.setHidden(
                (not cat_ok)
                or (not rar_ok)
                or (bool(text) and not grp_hit and visible_children == 0)
            )
        self._refresh_count()

    def _toggle_collapse(self) -> None:
        """一键折叠 / 展开所有 ID 组。"""
        if self._all_expanded:
            self.tree.collapseAll()
            self.collapse_btn.setText("▶")
        else:
            self.tree.expandAll()
            self.collapse_btn.setText("▼")
        self._all_expanded = not self._all_expanded

    def _on_select(self) -> None:
        items = self.tree.selectedItems()
        if not items:
            return
        key = items[0].data(0, Qt.UserRole)
        if not key:
            return
        if key.startswith("GRP:"):
            self.group_selected.emit(key[4:])
        elif key in self._parts:
            self.part_selected.emit(self._parts[key])

    def _on_item_changed(self, item: QTreeWidgetItem, _col: int) -> None:
        """组头内联改名：`502019 · 杜如晦` → 取 · 后的部分写回匹配表。"""
        if self._loading or self._namemap is None or self._result is None:
            return
        key = item.data(0, Qt.UserRole) or ""
        if not key.startswith("GRP:"):
            return
        grp = next((g for g in self._result.groups if g.key == key[4:]), None)
        # 套装组不可改名（display_name 来自文件夹名，改文件夹名不在功能范围）
        if grp is None or grp.is_outfit:
            return
        text = item.text(0).replace("  🔴", "")
        new_name = text.split(" · ", 1)[1].strip() if " · " in text else ""
        if new_name:
            self._namemap.set_name(grp.res_id, new_name)
        self.refresh_names()

    # ---------------- 右键菜单 ----------------
    def _on_context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        key = item.data(0, Qt.UserRole)
        if not key:
            return

        res_id: str | None = None
        name: str | None = None
        folder_path: str | None = None
        outfit = None

        if key.startswith("GRP:"):
            # 组头：按 key 查组；res_id / 中文名按组类型取
            grp = next((g for g in self._result.groups if g.key == key[4:]), None) if self._result else None
            if grp is None:
                return
            res_id = grp.res_id
            if grp.is_outfit:
                # 套装组：可复制父文件夹路径与全部部件 ID
                folder_path = grp.key
                outfit = grp
            elif self._namemap and grp.parts:
                name = self._namemap.lookup(grp.parts[0].name, grp.res_id)
        else:
            # 子项：key = 文件夹路径
            pd = self._parts.get(key)
            if pd is None:
                return
            res_id = pd.res_id
            folder_path = str(pd.folder)
            if self._namemap:
                name = self._namemap.lookup(pd.name, pd.res_id)

        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #2A2E33; border: 1px solid #3A3F46; padding: 4px; }"
            "QMenu::item { color: #E8E4D9; padding: 6px 18px; border-radius: 3px; }"
            "QMenu::item:selected { background: #3A3F46; color: #D4AF37; }"
        )
        if outfit is not None:
            all_ids = ", ".join(dict.fromkeys(p.res_id for p in outfit.parts))
            menu.addAction(f"复制全部 ID（{all_ids}）", lambda: self._copy_text(all_ids))
            if res_id:
                menu.addAction(f"复制主 ID（{res_id}）", lambda: self._copy_text(res_id))
        else:
            menu.addAction(f"复制 ID（{res_id}）", lambda: self._copy_text(res_id or ""))
            if name:
                full = f"{res_id} · {name}"
                menu.addAction(f"复制 ID · 中文名（{full}）", lambda: self._copy_text(full))
        if folder_path:
            menu.addSeparator()
            menu.addAction("复制文件夹路径", lambda: self._copy_text(folder_path))

        # M48：缩放该部件（轴心 = 原始画布中心）。单部件视图下右栏没有「显示层」面板，
        # 只能从这里调；组视图里改了也会同步（同一个资源名同一份记忆）。
        scale_pd = None
        act_scale = None
        if not key.startswith("GRP:"):
            pd_scale = self._parts.get(key)
            if pd_scale is not None and not pd_scale.is_flat:
                scale_pd = pd_scale
                menu.addSeparator()
                menu.addAction(f"🔍 缩放该部件（当前 {self._scale_of(scale_pd):.0%}）…",
                               lambda: None)
                act_scale = menu.actions()[-1]

        # M49：组头「整组缩放」+「按层导出散帧」
        group_scale_names: list[str] = []
        act_group_scale = None
        act_scatter = None
        if key.startswith("GRP:"):
            group_scale_names = self._group_parts_of(key[4:])
            if group_scale_names:
                menu.addSeparator()
                menu.addAction(f"🔍 整组缩放（{len(group_scale_names)} 个部件）…",
                               lambda: None)
                act_group_scale = menu.actions()[-1]
                menu.addAction("⤓ 按层导出散帧（缩放后的部件）…", lambda: None)
                act_scatter = menu.actions()[-1]

        # M51：组头右键「设为红卡 / 橙卡 / 普通」—— 卡面品质覆写（存本工具 QSettings）
        if key.startswith("GRP:") and grp is not None and not grp.is_outfit:
            cur_rar = self._rarity_of_res(res_id or "")
            menu.addSeparator()
            for lab, val in (("👑 红卡", RARITY_RED),
                             ("◆ 橙卡", RARITY_ORANGE),
                             ("⚪ 普通", "")):
                mark = "✓ " if cur_rar == val else "　 "
                menu.addAction(f"{mark}设为{lab}",
                               lambda _=False, v=val, rid=(res_id or ""):
                               self.rarity_change_requested.emit(rid, v))

        # M45：导出该资源的全部动画（弹出导出弹窗，默认选「整个角色」）
        menu.addSeparator()
        menu.addAction("⤓ 导出该资源全部动画…",
                       lambda _=False, k=key: self.export_requested.emit(k))
        n_vis = len(self.visible_group_keys())
        menu.addAction(f"⤓ 批量导出当前筛选的 {n_vis} 个资源…",
                       lambda _=False: self.batch_export_requested.emit())

        if self._tpl is not None:
            extra_items = []
            if key.startswith("GRP:") and grp is not None and not grp.is_flat:
                targets = cleanup_target_parts(grp.parts)
                extra_items = collect_extra_cleanup_items(targets, self._tpl, grp)
            elif not key.startswith("GRP:"):
                pd_cur = self._parts.get(key)
                if pd_cur is not None and not pd_cur.is_flat:
                    parent_grp = (
                        next((g for g in self._result.groups if pd_cur in g.parts), None)
                        if self._result else None
                    )
                    extra_items = collect_extra_cleanup_items([pd_cur], self._tpl, parent_grp)
            if extra_items:
                menu.addSeparator()
                menu.addAction(
                    f"🧹 清理多余动作（{len(extra_items)} 项）…",
                    lambda _=False, k=key: self.clean_extra_requested.emit(k),
                )
        chosen = menu.exec(self.tree.viewport().mapToGlobal(pos))
        if scale_pd is not None and act_scale is not None and chosen is act_scale:
            self._pick_scale(scale_pd, self.tree.viewport().mapToGlobal(pos))
        if act_group_scale is not None and chosen is act_group_scale:
            self._pick_group_scale(key[4:], group_scale_names,
                                   self.tree.viewport().mapToGlobal(pos))
        if act_scatter is not None and chosen is act_scatter:
            self.layer_scatter_requested.emit(key[4:])

    def _group_parts_of(self, group_key: str) -> list[str]:
        """M49：某组可缩放部件的资源名列表（由 app 注入的函数算；没注入就返回空）。"""
        if not callable(self.group_parts_of):
            return []
        try:
            return [str(n) for n in (self.group_parts_of(group_key) or [])]
        except Exception:
            return []

    def _scale_of(self, pd) -> float:
        """M48：某资源当前的缩放系数（由 app 注入的函数读，默认 1.0）。"""
        if callable(self.scale_of):
            try:
                return float(self.scale_of(pd.name))
            except (TypeError, ValueError):
                return 1.0
        return 1.0

    def _rarity_of_res(self, res_id: str) -> str:
        """M51：某角色当前的卡面品质（app 注入的函数；没注入就当普通）。"""
        if callable(self.rarity_of):
            try:
                r = str(self.rarity_of(res_id) or "")
            except Exception:
                r = ""
            return r if r in RARITY_PALETTE else ""
        return ""

    _SCALE_MENU_QSS = (
        "QMenu { background: #2A2E33; color: #E8E4D9; border: 1px solid #3A3F46; padding: 4px; border-radius: 4px; }"
        "QMenu::item { padding: 6px 18px; font-size: 14px; border-radius: 2px; }"
        "QMenu::item:selected { background: #D4AF37; color: #1E2023; font-weight: bold; }"
        "QMenu::item:disabled { color: #96A1AD; }"
        "QMenu::separator { height: 1px; background: #3A3F46; margin: 4px 6px; }"
    )
    _SCALE_PCTS = (100, 90, 80, 70, 60, 50, 40, 30, 20)

    def _pick_scale(self, pd, global_pos) -> None:
        """M48：弹出比例选择菜单，选中后发 part_scale_requested（缩放 key = 资源名）。"""
        menu = QMenu(self)
        menu.setStyleSheet(self._SCALE_MENU_QSS)
        cur = self._scale_of(pd)
        label = self._namemap.lookup(pd.name, pd.res_id) if self._namemap else None
        head = menu.addAction(f"缩放 · {label or pd.name} · 轴心 = 画布中心")
        head.setEnabled(False)
        menu.addSeparator()
        chosen: dict[object, float] = {}
        for pct in self._SCALE_PCTS:
            act = menu.addAction(f"{pct}%" + ("   ✓" if abs(cur - pct / 100) < 1e-6 else ""))
            chosen[act] = pct / 100
        act = menu.exec(global_pos)
        if act is not None and act in chosen:
            self.part_scale_requested.emit(pd.name, chosen[act])

    def _pick_group_scale(self, group_key: str, names: list[str], global_pos) -> None:
        """M49：整组缩放——把这一组所有参与合成的部件设成同一个比例。

        范围由 app 算好传进来（本组 + 跨ID形象组合 + 穿戴 + 穿戴翅膀），这里只管选比例。
        """
        menu = QMenu(self)
        menu.setStyleSheet(self._SCALE_MENU_QSS)
        head = menu.addAction(f"整组缩放 · {len(names)} 个部件 · 轴心 = 画布中心")
        head.setEnabled(False)
        menu.addSeparator()
        chosen: dict[object, float] = {}
        for pct in self._SCALE_PCTS:
            act = menu.addAction(f"{pct}%")
            chosen[act] = pct / 100
        act = menu.exec(global_pos)
        if act is not None and act in chosen:
            self.group_scale_requested.emit(group_key, chosen[act])

    @staticmethod
    def _copy_text(text: str) -> None:
        QGuiApplication.clipboard().setText(text)
