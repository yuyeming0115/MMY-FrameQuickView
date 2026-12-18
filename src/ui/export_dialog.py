"""导出弹窗（M45 阶段 B/C）：选择导出范围、格式、背景、帧率、尺寸、输出目录。

弹窗只负责「让用户选」，选完用 options() / output_dir() 取结果；真正的导出在 ExportWorker 里。
格式、背景、循环、裁剪、放大这些选择会记住（QSettings 的 export/*），下次打开沿用；
帧率每次默认取预览当前的 FPS，输出目录每次默认取「扫描目录旁边的 _导出 文件夹」。
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLayout, QLineEdit, QMessageBox, QPushButton,
    QRadioButton, QSpinBox, QVBoxLayout, QWidget,
)

from ..core.export import ExportOptions, actual_fps, safe_name, with_ext
from ..core.export.batch import dirs_path
from ..core.export.label import LANGS, POSITIONS, action_label
from ..core.export.naming import item_stem
from .card_picker import CardPicker
from .indicator_style import indicator_qss

_MUTED = "color: #96A1AD;"
_WARN = "color: #E8A33D;"


class ExportDialog(QDialog):
    def __init__(self, parent, *, name: str, subtitle: str, layers: str, fps: int,
                 default_dir: Path, rel_path: str, settings: QSettings,
                 scopes: dict | None = None, scope: str = "current",
                 direction: str = "", action: str = "",
                 showcase_actions: list[str] | None = None,
                 combos: list[tuple[str, str]] | None = None,
                 describe: Callable[[str, str], tuple[int, str]] | None = None,
                 frame_index: int = 0,
                 side_widget: QWidget | None = None,
                 extra_rows: Callable | None = None):
        """
        name        资源名（弹窗标题），如「503122 · 宝箱怪」
        subtitle    当前方向/动作/帧数，如「SE · idle · 8 帧」
        layers      本次叠了哪些层（给用户导出前确认）
        fps         默认帧率（预览当前的 FPS）
        default_dir 默认输出目录
        rel_path    输出目录下的相对路径（不含扩展名），如「503122_宝箱怪/SE_idle」
        scopes      各导出范围能导出几个：{"direction": 当前方向有几个动作, "all": 整个角色有几个组合}
                    不传 = 只能导出当前动画（兼容阶段 B 的用法）
        scope       默认选中哪个范围："current" / "direction" / "all" / "showcase"
        direction / action   当前的方向和动作（范围选项的文字里要写）
        showcase_actions     当前方向有哪些动作（按模板顺序）——选「展示合集」时让用户勾选要放进去的；
                             不传 = 没有勾选区（合集固定包含全部动作）
        combos               这个资源所有能导出的 (方向, 动作)。传了就在弹窗里出现「方向 / 动作」两个下拉框，
                             可以直接在弹窗里换要导出的动画，不用关掉弹窗回主界面去选；不传 = 只能导出传进来的那一个
        describe             配合 combos 用：describe(方向, 动作) → (帧数, 叠层文字)。换动作时用它刷新弹窗上方的说明
        frame_index          预览当前显示的是第几帧（从 0 开始）：「各方向拼一张」默认取这一帧
        side_widget          放在弹窗左边的一个面板（批量导出多个角色时放「角色清单」）；不传 = 没有
        extra_rows           往表单里加额外几行的回调 extra_rows(弹窗, 表单, 位置)：
                             位置 "top" = 范围那一行后面，"bottom" = 输出目录那一行前面（批量导出多个角色用）
        """
        super().__init__(parent)
        self.setWindowTitle("导出动画")
        self.setMinimumWidth(520)
        # 勾选框 / 单选框在深色界面里要看得清（见 indicator_style.py）；
        # 另外：下拉框 / 数字框 / 文字在「不可用」时要明显变暗（全局主题没画，用户看不出它被禁用了）
        self.setStyleSheet(indicator_qss() +
                           "QComboBox:disabled, QSpinBox:disabled, QLabel:disabled"
                           " { color: #5A616A; }")
        self._settings = settings
        self._rel_path = rel_path
        self._folder = rel_path.split("/")[0]            # 批量导出时的资源文件夹名
        self._scopes = scopes or {}
        self._action = action                            # 当前动作（单个导出时标注用；有 combos 时随下拉框变化）
        self._dir = direction                            # 当前方向（同上）
        self._default_dir = Path(default_dir)
        self._combos = list(combos or [])
        self._describe = describe
        self._busy = False                               # 正在批量改控件状态时，不要触发刷新（防止来回触发）

        # 弹窗大小跟着内容走：切换范围 / 格式时，有些选项会出现或消失（合集内容、帧间距…），
        # 不加 SetFixedSize 的话弹窗保持原来的高度，多出来的空间会把顶部几行拉得很松
        if side_widget is not None:                      # 左边一个面板 + 右边这一大列选项
            outer = QHBoxLayout(self)
            outer.setSizeConstraint(QLayout.SetFixedSize)
            outer.setSpacing(14)
            outer.addWidget(side_widget)
            lay = QVBoxLayout()
            lay.setSpacing(10)
            outer.addLayout(lay, 1)
        else:
            lay = QVBoxLayout(self)
            lay.setSpacing(10)
            lay.setSizeConstraint(QLayout.SetFixedSize)

        # ---- 顶部：导出的是谁 ----
        title = QLabel(name)
        title.setStyleSheet("color: #D4AF37; font-size: 16px; font-weight: 600;")
        lay.addWidget(title)
        sub = QLabel(subtitle)
        sub.setStyleSheet(_MUTED)
        lay.addWidget(sub)
        self._sub_lbl = sub
        layer_lbl = QLabel("本次叠层：" + layers)
        layer_lbl.setWordWrap(True)
        layer_lbl.setStyleSheet(_MUTED)
        layer_lbl.setToolTip("和预览里看到的完全一样（含显示层开关、穿戴的时装/武器/翅膀/特效）")
        lay.addWidget(layer_lbl)
        self._layer_lbl = layer_lbl

        form = QFormLayout()
        form.setSpacing(8)

        # ---- 导出哪个动画：方向 + 动作（弹窗里直接换，不用回主界面选）----
        self.dir_combo: QComboBox | None = None
        self.act_combo: QComboBox | None = None
        if self._combos:
            pick = QHBoxLayout()
            self.dir_combo = QComboBox()
            self.act_combo = QComboBox()
            seen: list[str] = []
            for d, _a in self._combos:                       # 方向按资源里出现的顺序（= 模板顺序）
                if d not in seen:
                    seen.append(d)
                    self.dir_combo.addItem(d, d)
            _select(self.dir_combo, direction)
            self._fill_actions(action)
            self.dir_combo.setMinimumWidth(72)                # 方向名很短（E / SE），但下拉框不能窄到显示不全
            pick.addWidget(QLabel("方向"))
            pick.addWidget(self.dir_combo)
            pick.addSpacing(12)
            pick.addWidget(QLabel("动作"))
            pick.addWidget(self.act_combo, 1)
            self.dir_combo.currentIndexChanged.connect(self._on_dir_changed)
            self.act_combo.currentIndexChanged.connect(self._on_target_changed)
            form.addRow("导出哪个", _wrap(pick))

        # ---- 导出范围（阶段 C）----
        # 四个单选互斥。某个范围没有内容可导（如只有 1 个动作时「当前方向全部动作」没有意义）就灰掉。
        n_dir = int(self._scopes.get("direction", 0))
        n_all = int(self._scopes.get("all", 0))
        self._scope_radios: dict[str, QRadioButton] = {}
        scope_box = QVBoxLayout()
        scope_box.setSpacing(4)
        scope_group = QButtonGroup(self)
        for key, text, enabled in (
            ("current", f"当前动画（{direction} · {action}）", True),
            ("direction", f"当前方向全部动作（{direction}，{n_dir} 个文件）", n_dir > 1),
            ("all", f"整个角色（全部方向×动作，{n_all} 个文件）", n_all > 1),
            ("showcase", f"展示合集（{direction} 的 {n_dir} 个动作串成 1 个文件）", n_dir > 1),
        ):
            rb = QRadioButton(text)
            rb.setEnabled(enabled)
            scope_group.addButton(rb)
            scope_box.addWidget(rb)
            self._scope_radios[key] = rb
        if len(self._scopes) > 0:                       # 传了范围信息才显示这一行
            form.addRow("范围", _wrap(scope_box))
        first = self._scope_radios.get(scope)
        (first if first is not None and first.isEnabled() else self._scope_radios["current"]).setChecked(True)
        self._form = form
        if extra_rows is not None:
            extra_rows(self, form, "top")

        # ---- 格式 ----
        # 格式：一排卡片，点一下就选中（比下拉框快）。接口和下拉框一样（currentData / setCurrentIndex / findData）
        self.fmt = CardPicker()
        self.fmt.addItem("GIF", "gif", "兼容最好", "GIF：兼容性最好，聊天软件 / 文档都能播（只有 256 色）")
        self.fmt.addItem("APNG", "apng", "保留半透明", "APNG：保留半透明，体积较大（浏览器、新版聊天软件能播）")
        self.fmt.addItem("WebP", "webp", "体积最小", "WebP：无损、保留半透明、体积最小；部分老软件不能播")
        self.fmt.addItem("PNG 序列", "pngseq", "每帧一张", "PNG 序列：每帧一张图，放进一个文件夹，保留半透明；给后期 / 引擎用")
        self.fmt.addItem("横条图", "strip", "排成长图", "横条图 PNG：所有帧（或各方向）排成一张长图；给策划 / 外包一眼看完")
        form.addRow("格式", self.fmt)
        self._fmt_desc = QLabel()                    # 选中那张卡片的完整说明
        self._fmt_desc.setWordWrap(True)
        self._fmt_desc.setStyleSheet(_MUTED)
        form.addRow("", self._fmt_desc)
        # 横条图有两种排法：按帧（同一方向的所有帧）/ 按方向（同一帧的各个方向）
        self.strip_mode = QComboBox()
        self.strip_mode.addItem("按帧排：同一方向的所有帧，从左到右", "frames")
        self.strip_mode.addItem("按方向排：同一帧的各个方向，从左到右", "dirs")
        self._strip_mode_label = QLabel("横条排法")
        form.addRow(self._strip_mode_label, self.strip_mode)
        self.dirs_frame = QSpinBox()
        self.dirs_frame.setRange(1, 9999)
        self.dirs_frame.setPrefix("第 ")
        self.dirs_frame.setSuffix(" 帧")
        self.dirs_frame.setValue(max(1, int(frame_index) + 1))      # 默认 = 预览当前这一帧
        self.dirs_frame.setToolTip("各方向都取这一帧拼在一起。默认是预览里当前显示的那一帧；\n"
                                   "某个方向没有这一帧（帧数比它少）时，那个方向会被跳过并在完成后列出。")
        self._dirs_frame_label = QLabel("取哪一帧")
        form.addRow(self._dirs_frame_label, self.dirs_frame)

        # ---- 背景 ----
        self.bg = QComboBox()
        self.bg.addItem("深色（和工具里看到的一样）", "#1E2023")
        self.bg.addItem("白色", "#FFFFFF")
        self.bg.addItem("透明", "")
        form.addRow("背景", self.bg)
        self.bg_hint = QLabel()                  # GIF + 透明时提示毛边
        self.bg_hint.setWordWrap(True)
        self.bg_hint.setStyleSheet(_WARN)
        form.addRow("", self.bg_hint)

        # ---- 展示合集内容（只在选了「展示合集」时出现）----
        # 勾选要放进合集的动作（默认全选）
        self._sc_actions: list[str] = []
        self._sc_checks: dict[str, QCheckBox] = {}
        self._sc_box = QWidget()
        sc_lay = QVBoxLayout(self._sc_box)
        sc_lay.setContentsMargins(0, 0, 0, 0)
        sc_lay.setSpacing(4)
        self._sc_grid = QGridLayout()
        self._sc_grid.setContentsMargins(0, 0, 0, 0)
        sc_lay.addLayout(self._sc_grid)
        self._set_showcase_actions(list(showcase_actions or []))     # 勾选框放在 _sc_grid 里（换方向时会重建）
        self._sc_row_label = QLabel("合集内容")                  # 表单左边的小标题（和勾选区一起显示/隐藏）
        form.addRow(self._sc_row_label, self._sc_box)

        # ---- 标注动作名（所有范围、所有格式都能用）----
        # 动画（GIF 等）：每一帧都标；横条图：只标每一段的第一格；展示合集：每个动作各标一次
        label_row = QHBoxLayout()
        self.sc_label = QCheckBox("标出动作名")           # 「各方向拼一张」时会改成「标出方向名」
        self.sc_label.setToolTip("在画面上标出这是哪个动作（「各方向拼一张」时标每一格是哪个方向）。\n"
                                 "动画（GIF / APNG / WebP / PNG 序列）：每一帧都标；\n"
                                 "横条图：只标每个动作的第一格。\n"
                                 "标注盖在留白上：「按内容裁剪」的留白太小时可能盖到角色，\n"
                                 "可以调大留白，或者换一个角色没占的位置（比如上中 / 下中）。")
        label_row.addWidget(self.sc_label)
        label_row.addSpacing(8)
        self._label_pos_lbl = QLabel("位置")
        label_row.addWidget(self._label_pos_lbl)
        self.label_pos = QComboBox()
        for code, name in POSITIONS:
            self.label_pos.addItem(name, code)
        label_row.addWidget(self.label_pos)
        label_row.addSpacing(8)
        self._label_lang_lbl = QLabel("语言")
        label_row.addWidget(self._label_lang_lbl)
        self.label_lang = QComboBox()
        for code, name in LANGS:
            self.label_lang.addItem(name, code)
        label_row.addWidget(self.label_lang)
        label_row.addSpacing(8)
        self._label_size_lbl = QLabel("字号")
        label_row.addWidget(self._label_size_lbl)
        self.label_size = QSpinBox()
        self.label_size.setRange(8, 64)
        self.label_size.setSuffix(" px")
        self.label_size.setValue(12)
        self.label_size.setToolTip("标注文字的大小（像素）。导出时选了放大 2×/3×，字会跟着等比变大。")
        label_row.addWidget(self.label_size)
        label_row.addStretch(1)
        form.addRow("标注", _wrap(label_row))
        # 标注会盖到角色时的提醒：单独一行，不和上面「背景」的提示共用（共用会互相覆盖）
        self.label_warn = QLabel()
        self.label_warn.setWordWrap(True)
        self.label_warn.setStyleSheet(_WARN)
        form.addRow("", self.label_warn)

        # ---- 帧率 + 循环 ----
        fps_row = QHBoxLayout()
        self.fps = QSpinBox()
        self.fps.setRange(1, 60)
        self.fps.setValue(max(1, min(60, int(fps))))
        self.fps.setSuffix(" fps")
        fps_row.addWidget(self.fps)
        self.fps_note = QLabel()                 # GIF 实际帧率
        self.fps_note.setStyleSheet(_MUTED)
        fps_row.addWidget(self.fps_note)
        fps_row.addStretch(1)
        self.loop = QCheckBox("无限循环")
        fps_row.addWidget(self.loop)
        form.addRow("帧率", _wrap(fps_row))

        # ---- 尺寸 ----
        size_row = QHBoxLayout()
        self.crop = QRadioButton("按内容裁剪，留白")
        self.pad = QSpinBox()
        self.pad.setRange(0, 200)
        self.pad.setSuffix(" px")
        self.same = QRadioButton("与预览一致")
        self.same.setToolTip("不重新裁剪：按预览当前的「画布对齐」开关原样输出（画布对齐时会有大片空白）")
        grp = QButtonGroup(self)                 # 两个单选互斥
        grp.addButton(self.crop)
        grp.addButton(self.same)
        size_row.addWidget(self.crop)
        size_row.addWidget(self.pad)
        size_row.addSpacing(12)
        size_row.addWidget(self.same)
        size_row.addStretch(1)
        form.addRow("尺寸", _wrap(size_row))
        self.scale = QComboBox()
        for s in (1, 2, 3):
            self.scale.addItem(f"{s}×", s)
        self.scale.setToolTip("放大用最近邻插值：像素边缘清晰不糊，适合小怪")
        form.addRow("放大", self.scale)
        self.gap = QSpinBox()                    # 横条图：格子之间留多少空隙
        self.gap.setRange(0, 64)
        self.gap.setSuffix(" px")
        self.gap.setToolTip("横条图里相邻两帧之间的空隙；0 = 紧挨着（精灵条常用）")
        self._gap_row_label = QLabel("帧间距")
        form.addRow(self._gap_row_label, self.gap)

        if extra_rows is not None:
            extra_rows(self, form, "bottom")

        # ---- 输出目录 ----
        out_row = QHBoxLayout()
        self.dir_edit = QLineEdit(str(self._initial_dir()))
        out_row.addWidget(self.dir_edit, 1)
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._browse)
        out_row.addWidget(browse)
        self._default_btn = QPushButton("默认位置")
        self._default_btn.setToolTip(f"恢复成默认位置：{default_dir}\n（默认 = 资源目录旁边的「…_导出」文件夹）")
        self._default_btn.clicked.connect(lambda: self.dir_edit.setText(str(self._default_dir)))
        out_row.addWidget(self._default_btn)
        form.addRow("输出到", _wrap(out_row))
        self.path_note = QLabel()                # 「将保存为：…」
        self.path_note.setWordWrap(True)
        self.path_note.setStyleSheet(_MUTED)
        form.addRow("", self.path_note)
        lay.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("导出")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

        self._restore()
        # 任何选项变了都刷新提示文字
        for rb in self._scope_radios.values():
            rb.toggled.connect(self._refresh)
        for w in (self.fmt, self.bg, self.scale):
            w.currentIndexChanged.connect(self._refresh)
        self.sc_label.toggled.connect(self._refresh)
        self.strip_mode.currentIndexChanged.connect(self._refresh)
        self.dirs_frame.valueChanged.connect(self._refresh)
        self.label_size.valueChanged.connect(self._refresh)
        self.fps.valueChanged.connect(self._refresh)
        self.crop.toggled.connect(self._refresh)
        self.pad.valueChanged.connect(self._refresh)
        self.dir_edit.textChanged.connect(self._refresh)
        self._refresh()

    # ---------------- 记住 / 恢复选项 ----------------
    def _restore(self) -> None:
        s = self._settings
        _select(self.fmt, s.value("export/fmt", "gif", type=str))
        _select(self.bg, s.value("export/background", "#1E2023", type=str))
        _select(self.scale, s.value("export/scale", 1, type=int))
        self.loop.setChecked(s.value("export/loop", True, type=bool))
        self.pad.setValue(s.value("export/padding", 8, type=int))
        (self.crop if s.value("export/crop", True, type=bool) else self.same).setChecked(True)
        # 展示合集：上次取消勾选的动作（只对当前方向有的动作生效）+ 标注开关
        off = {x for x in s.value("export/showcase_off", "", type=str).split(",") if x}
        for act, cb in self._sc_checks.items():
            cb.setChecked(act not in off)
        # 标注：新键 export/label；没有时沿用旧版本的 export/showcase_label
        self.sc_label.setChecked(s.value("export/label", s.value("export/showcase_label", False, type=bool),
                                         type=bool))
        _select(self.label_pos, s.value("export/label_pos", "tl", type=str))
        _select(self.label_lang, s.value("export/label_lang", "zh", type=str))
        self.gap.setValue(s.value("export/gap", 0, type=int))
        self.label_size.setValue(s.value("export/label_size", 12, type=int))
        _select(self.strip_mode, s.value("export/strip_mode", "frames", type=str))

    def _save(self) -> None:
        s = self._settings
        s.setValue("export/fmt", self.fmt.currentData())
        s.setValue("export/background", self.bg.currentData())
        s.setValue("export/scale", self.scale.currentData())
        s.setValue("export/loop", self.loop.isChecked())
        s.setValue("export/padding", self.pad.value())
        s.setValue("export/crop", self.crop.isChecked())
        if self._sc_checks:
            s.setValue("export/showcase_off", ",".join(a for a, cb in self._sc_checks.items()
                                                       if not cb.isChecked()))
        s.setValue("export/label", self.sc_label.isChecked())
        s.setValue("export/label_pos", self.label_pos.currentData())
        s.setValue("export/label_lang", self.label_lang.currentData())
        s.setValue("export/gap", self.gap.value())
        s.setValue("export/label_size", self.label_size.value())
        s.setValue("export/strip_mode", self.strip_mode.currentData())
        s.setValue("export/out_dir", self.dir_edit.text().strip())      # 记住上次的输出位置
        s.sync()

    def _initial_dir(self) -> Path:
        """输出目录的初始值：上次用过的（还能用）→ 否则默认位置（资源目录旁边的「…_导出」）。

        「还能用」= 这个目录存在，或者它的上一级存在（下次导出时会自动创建它）。
        换了电脑 / 拔掉了移动硬盘时上一级也不在了，就退回默认位置，免得导出到一个不存在的盘。
        """
        saved = self._settings.value("export/out_dir", "", type=str).strip()
        if saved:
            p = Path(saved)
            try:
                if p.exists() or p.parent.exists():
                    return p
            except OSError:
                pass
        return self._default_dir

    # ---------------- 换方向 / 换动作 ----------------
    def _cur_dir(self) -> str:
        return self.dir_combo.currentData() if self.dir_combo is not None else self._dir

    def _fill_actions(self, prefer: str) -> None:
        """动作下拉框：列出当前方向有的动作（模板顺序）；优先选中 prefer，没有就选第一个。"""
        d = self.dir_combo.currentData()
        self.act_combo.blockSignals(True)
        self.act_combo.clear()
        for dd, a in self._combos:
            if dd == d:
                self.act_combo.addItem(a, a)
        _select(self.act_combo, prefer)
        self.act_combo.blockSignals(False)

    def _on_dir_changed(self) -> None:
        self._fill_actions(self._action)                    # 换了方向：尽量保持原来的动作
        self._on_target_changed()

    def _on_target_changed(self) -> None:
        """换了方向或动作：刷新弹窗上方的说明、范围里的数字、合集可勾选的动作、能取的帧数。"""
        d, a = self.dir_combo.currentData(), self.act_combo.currentData()
        if d is None or a is None:
            return
        self._dir, self._action = d, a
        n_frames, layers = 0, ""
        if self._describe is not None:
            try:
                n_frames, layers = self._describe(d, a)
            except Exception:                               # 说明文字取不到不该让弹窗坏掉
                n_frames, layers = 0, ""
        self._sub_lbl.setText(f"{d} · {a} · {n_frames} 帧" if n_frames else f"{d} · {a}")
        if layers:
            self._layer_lbl.setText("本次叠层：" + layers)
        self._scopes = {"direction": sum(1 for dd, _ in self._combos if dd == d),
                        "all": len(self._combos)}
        self._set_showcase_actions([x for dd, x in self._combos if dd == d])
        if n_frames:                                        # 取哪一帧：不超过这个动画的帧数
            self.dirs_frame.setMaximum(max(1, n_frames))
        self._refresh()

    def _set_showcase_actions(self, actions: list[str]) -> None:
        """重建「展示合集」的动作勾选框。保留已经取消勾选的动作（换方向时不丢），第一次用上次记住的。"""
        if self._sc_checks:
            off = {a for a, cb in self._sc_checks.items() if not cb.isChecked()}
        else:
            off = {x for x in self._settings.value("export/showcase_off", "", type=str).split(",") if x}
        for cb in self._sc_checks.values():
            self._sc_grid.removeWidget(cb)
            cb.hide()                                       # 先隐藏再删：不然旧勾选框会留在原地叠影
            cb.deleteLater()
        self._sc_checks = {}
        self._sc_actions = list(actions)
        for i, act in enumerate(actions):
            cb = QCheckBox(act)
            cb.setChecked(act not in off)
            cb.toggled.connect(self._refresh)
            self._sc_checks[act] = cb
            self._sc_grid.addWidget(cb, i // 4, i % 4)      # 一行 4 个，动作多了自动换行

    def _dirs_mode(self) -> bool:
        """横条图 + 「按方向排」。"""
        return self.fmt.currentData() == "strip" and self.strip_mode.currentData() == "dirs"

    def _n_actions(self) -> int:
        """这个资源一共有几个动作（「各方向拼一张」时，整个角色 = 每个动作一张）。"""
        return len({a for _d, a in self._combos}) if self._combos else int(self._scopes.get("all", 0))

    def _apply_scope_texts(self) -> None:
        """范围选项的文字和可用状态：随方向、动作、横条排法变化。

        「按方向排」时：当前动画 = 当前动作的各方向拼 1 张；整个角色 = 每个动作 1 张；
        「当前方向全部动作」「展示合集」对它没有意义，灰掉。
        """
        d, a = self._cur_dir(), self._action
        n_dir = int(self._scopes.get("direction", 0))
        n_all = int(self._scopes.get("all", 0))
        if self._dirs_mode():
            have = [dd for dd, aa in self._combos if aa == a] if self._combos else []
            n_d = len(have)
            n_a = self._n_actions()
            # 这个动作只有部分方向有图（比如 attack / skill 只做了 NW、SE）：写清楚缺哪些，不要等用户看图才发现
            all_dirs = list(dict.fromkeys(dd for dd, _aa in self._combos)) if self._combos else []
            lost = [x for x in all_dirs if x not in have]
            miss = f"；缺 {'、'.join(lost)}" if (lost and have) else ""
            spec = {
                "current": (f"当前动作的各方向（{a}" + (f"，{n_d} 个方向：{'、'.join(have)}{miss}，拼成 1 张图）" if n_d else "，拼成 1 张图）"), True),
                "direction": ("当前方向全部动作（按方向排时不适用）", False),
                "all": (f"整个角色（每个动作 1 张，{n_a} 张图）", n_a > 1),
                "showcase": ("展示合集（按方向排时不适用）", False),
            }
        else:
            spec = {
                "current": (f"当前动画（{d} · {a}）", True),
                "direction": (f"当前方向全部动作（{d}，{n_dir} 个文件）", n_dir > 1),
                "all": (f"整个角色（全部方向×动作，{n_all} 个文件）", n_all > 1),
                "showcase": (f"展示合集（{d} 的 {n_dir} 个动作串成 1 个文件）", n_dir > 1),
            }
        for key, (text, enabled) in spec.items():
            rb = self._scope_radios[key]
            rb.setText(text)
            rb.setEnabled(enabled)
        checked = next((k for k, rb in self._scope_radios.items() if rb.isChecked()), "current")
        if not self._scope_radios[checked].isEnabled():      # 选中的那项被灰掉了：退回「当前动画」
            self._scope_radios["current"].setChecked(True)

    # ---------------- 界面联动 ----------------
    def _refresh(self) -> None:
        """任何选项变了都刷新（带防重入：刷新过程中改控件状态不会再触发一轮刷新）。"""
        if self._busy:
            return
        self._busy = True
        try:
            self._refresh_inner()
        finally:
            self._busy = False

    def _refresh_inner(self) -> None:
        self._apply_scope_texts()
        fmt = self.fmt.currentData()
        transparent = self.bg.currentData() == ""
        is_seq = fmt == "pngseq"
        is_strip = fmt == "strip"
        dirs_mode = self._dirs_mode()
        self._fmt_desc.setText(self.fmt.currentTip())
        self._strip_mode_label.setVisible(is_strip)         # 横条排法：只有横条图用得上
        self.strip_mode.setVisible(is_strip)
        self.dirs_frame.setVisible(dirs_mode)               # 取哪一帧：只有「按方向排」用得上
        self._dirs_frame_label.setVisible(dirs_mode)
        self.sc_label.setText("标出方向名" if dirs_mode else "标出动作名")
        if fmt == "gif" and transparent:
            self.bg_hint.setText("GIF 只有「全透明 / 不透明」两档：影子、发光等半透明边缘会有毛边。"
                                 "需要保留半透明请选 APNG。")
            self.bg_hint.show()
        elif is_seq and not transparent:
            self.bg_hint.setText("PNG 序列一般给后期 / 引擎二次加工用，建议背景选「透明」（现在会铺上背景色）。")
            self.bg_hint.show()
        else:
            self.bg_hint.hide()
        # PNG 序列只有一张张图：没有帧率、没有循环（这两项由后期软件 / 引擎自己设置）
        # 横条图同理：一张静态长图，没有帧率和循环
        no_anim = is_seq or is_strip
        self.fps.setEnabled(not no_anim)
        self.loop.setEnabled(not no_anim)
        self.gap.setVisible(is_strip)                       # 帧间距只有横条图用得上
        self._gap_row_label.setVisible(is_strip)
        on = self.sc_label.isChecked()                      # 标注的位置 / 语言：勾选了标注才能选
        for w in (self.label_pos, self.label_lang, self._label_pos_lbl, self._label_lang_lbl,
                  self.label_size, self._label_size_lbl):
            w.setEnabled(on)
        # 展示合集的内容区：只在选了「展示合集」且传了动作列表时出现
        show_sc = self.scope() == "showcase" and bool(self._sc_checks)
        self._sc_box.setVisible(show_sc)
        self._sc_row_label.setVisible(show_sc)
        if is_seq:
            self.fps_note.setText("PNG 序列没有帧率，每帧一张图")
        elif is_strip:
            self.fps_note.setText("横条图是一张静态图，没有帧率")
        elif fmt == "gif":
            real = actual_fps("gif", self.fps.value())
            self.fps_note.setText(f"实际 ≈ {real:g} fps（GIF 按 10ms 取整）"
                                  if abs(real - self.fps.value()) > 0.05 else "")
        else:
            self.fps_note.setText("")
        self.pad.setEnabled(self.crop.isChecked())
        # 标注盖在留白上：标签（字号 + 底板边距）比留白高时就会盖到角色，给个提醒（不拦着，用户可能就想盖）
        need = round(self.label_size.value() * 1.5)
        if (self.sc_label.isChecked() and self.crop.isChecked() and self.pad.value() < need
                and self.scale.currentData() == 1):
            self.label_warn.setText(f"标注字号 {self.label_size.value()}px 比留白 {self.pad.value()}px 高，"
                                    f"标签会盖到角色上。把留白调到 {need}px 以上，或换个位置 / 把字号调小。")
            self.label_warn.show()
        else:
            self.label_warn.hide()
        scope = self.scope()
        unit = "文件夹" if is_seq else "文件"            # PNG 序列：每个动画是一个文件夹，里面一帧一张图
        if scope == "current":
            self.path_note.setText(f"将保存为{unit}：{self.output_path()}" if is_seq
                                   else f"将保存为：{self.output_path()}")
        else:                                           # 批量：写到「输出目录/资源名/」文件夹里
            n = {"direction": self._scopes.get("direction", 0), "all": self._scopes.get("all", 0),
                 "showcase": 1}[scope]
            if scope == "showcase":
                n = 1
            if dirs_mode and scope == "all":
                n = self._n_actions()                       # 按方向排：每个动作 1 张
            self.path_note.setText(f"将保存到文件夹：{self.output_dir() / self._folder}\n"
                                   f"共 {n} 个{unit}（空帧占位图会自动跳过并在完成后列出）")

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择导出目录", self.dir_edit.text())
        if d:
            self.dir_edit.setText(d)

    def accept(self) -> None:
        if not self.dir_edit.text().strip():
            QMessageBox.warning(self, "导出动画", "请先选择输出目录")
            return
        if self.scope() == "showcase" and self._sc_checks and not self.showcase_actions():
            QMessageBox.warning(self, "导出动画", "展示合集里至少要勾选一个动作")
            return
        self._save()
        super().accept()

    # ---------------- 给调用方取结果 ----------------
    def options(self) -> ExportOptions:
        bg = self.bg.currentData()
        labels = self.sc_label.isChecked()
        lang = self.label_lang.currentData()
        dirs_mode = self._dirs_mode()
        return ExportOptions(
            fmt=self.fmt.currentData(),
            fps=self.fps.value(),
            loop=self.loop.isChecked(),
            background=bg or None,                       # "" → None（透明）
            crop_padding=self.pad.value() if self.crop.isChecked() else None,
            scale=int(self.scale.currentData()),
            gap=self.gap.value(),
            labels=labels,
            label_pos=self.label_pos.currentData(),
            label_lang=lang,
            label_size=self.label_size.value(),
            strip_mode="dirs" if dirs_mode else "frames",
            dirs_frame=self.dirs_frame.value() - 1,
            # 单个导出：标签文字就是当前动作；批量导出时由 run_batch 给每个动画各自生成；
            # 「各方向拼一张」标的是方向名，由 run_dirs_strips 给每一格各自生成
            label_text=(action_label(self._action, lang)
                        if labels and self.scope() == "current" and not dirs_mode else ""),
        )

    def scope(self) -> str:
        """选中的导出范围："current" / "direction" / "all" / "showcase"。"""
        for key, rb in self._scope_radios.items():
            if rb.isChecked():
                return key
        return "current"

    def direction(self) -> str:
        """弹窗里最终选中的方向（没传 combos 时就是传进来的那个）。"""
        return self._cur_dir()

    def action(self) -> str:
        """弹窗里最终选中的动作。"""
        return self._action

    def showcase_actions(self) -> list[str]:
        """展示合集里勾选的动作（按模板顺序）；没传动作列表时返回空（= 不筛选，全部动作）。"""
        return [a for a, cb in self._sc_checks.items() if cb.isChecked()]

    def label_enabled(self) -> bool:
        """是否标出动作名（位置和语言在 options() 里）。"""
        return self.sc_label.isChecked()

    def showcase_label(self) -> bool:
        """旧名字，和 label_enabled() 一样。"""
        return self.sc_label.isChecked()

    def output_dir(self) -> Path:
        return Path(self.dir_edit.text().strip())

    def output_path(self) -> Path:
        """完整输出文件路径 = 输出目录 / 资源名 / 中文名-ID-中文动作[-方向].扩展名"""
        opts = self.options()
        if opts.strip_mode == "dirs" and opts.fmt == "strip":
            return dirs_path(self.output_dir(), self._folder, self._action, opts.dirs_frame + 1, opts.ext)
        # 有 combos 时文件名跟着下拉框走（单方向，不写方向）；没有就用传进来的固定路径
        if self._combos:
            stem = item_stem(self._folder, self._action, tag=opts.tag)
            rel = f"{self._folder}/{safe_name(stem)}"
        else:
            rel = self._rel_path + opts.tag
        return with_ext(self.output_dir() / rel, opts.ext)


def _wrap(layout) -> QWidget:
    """QFormLayout 的一行只能放一个控件，把一组横排控件包成一个。"""
    w = QWidget()
    layout.setContentsMargins(0, 0, 0, 0)
    w.setLayout(layout)
    return w


def _select(combo: QComboBox, data) -> None:
    """按数据值选中下拉项；找不到就保持第一项。"""
    i = combo.findData(data)
    if i >= 0:
        combo.setCurrentIndex(i)
