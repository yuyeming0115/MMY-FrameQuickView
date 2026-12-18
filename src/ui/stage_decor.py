"""M50：舞台场景背景 + 阵图（B 区画布的装饰层）。

B 区画布（`anim_view._AnimCanvas`）原来只画角色帧，看不出放进游戏场景里的样子。
这里给舞台加两层可开关的装饰：

1. **场景背景**（场景地图）：等比铺满整块画布（cover、居中裁切），
   上面再叠一层「四周变暗」的径向渐变遮罩（强度 0–100%）。
2. **阵图**（战斗阵图 / 战斗底纹）：半透明的地面图形，居中画在画布上，
   可调 缩放(20–300%) / 透明度(0–100%) / 混合模式。

绘制顺序：**场景 → 遮罩 → 阵图 → 角色帧**（遮罩只压场景，角色保持清晰——
和战斗模拟里的效果一致）。纯预览，不影响 A 区，也不影响导出。

本模块提供：内置资源表（`assets/stage/`，随包发布）、token 解析、
状态默认值、以及右栏 Inspector 里的「场景 / 阵图」区块控件 `StageDecorPanel`。
"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton,
    QSlider, QVBoxLayout, QWidget,
)

BUILTIN_PREFIX = "builtin:"

# 内置场景：token 指向 assets/stage/<文件名>；显示名给人看
SCENE_BUILTINS: list[tuple[str, str]] = [
    (BUILTIN_PREFIX + "scene_valley.png", "内置 · 山谷"),
    (BUILTIN_PREFIX + "scene_arena.png", "内置 · 云台"),
]
# 内置阵图（战斗底纹）
ARRAY_BUILTIN: tuple[str, str] = (BUILTIN_PREFIX + "array_battle.png", "内置 · 战斗底纹")

# 阵图混合模式：键（存 QSettings）→ 显示名 / QPainter 合成模式
BLEND_MODES: list[tuple[str, str, object]] = [
    ("normal", "正常 Normal（推荐透明PNG）", QPainter.CompositionMode_SourceOver),
    ("multiply", "正片叠底 Multiply", QPainter.CompositionMode_Multiply),
    ("screen", "滤色 Screen", QPainter.CompositionMode_Screen),
    ("overlay", "叠加 Overlay", QPainter.CompositionMode_Overlay),
    ("plus", "相加 Plus", QPainter.CompositionMode_Plus),
]
BLEND_MODE_BY_KEY = {k: mode for k, _label, mode in BLEND_MODES}

DEFAULT_STATE: dict = {
    "scene_on": False,                        # 显示背景场景
    "scene": SCENE_BUILTINS[0][0],            # 场景图 token
    "vignette": 85,                           # 四周变暗遮罩强度 0–100
    "array_on": False,                        # 显示阵图
    "array": ARRAY_BUILTIN[0],                # 阵图 token
    "array_scale": 100,                       # 阵图缩放 %（100 = 原像素）
    "array_opacity": 100,                     # 阵图透明度 %
    "array_blend": "normal",                  # 阵图混合模式键
}


def assets_stage_dir() -> Path:
    """内置舞台资源目录：开发态 = 项目根 assets/stage；打包态 = _MEIPASS/assets/stage。"""
    here = Path(__file__).resolve()
    candidates = [here.parents[2] / "assets" / "stage"]
    if hasattr(sys, "_MEIPASS"):
        candidates.append(Path(sys._MEIPASS) / "assets" / "stage")
    for c in candidates:
        if c.is_dir():
            return c
    return candidates[0]


def resolve_asset(token: str | None) -> Path | None:
    """状态里的 token → 实际文件：`builtin:xxx` 走内置目录，其它按绝对路径。

    不存在 / 不是文件 → None（调用方当「没图」处理，不报错）。
    """
    if not token:
        return None
    if token.startswith(BUILTIN_PREFIX):
        p = assets_stage_dir() / token[len(BUILTIN_PREFIX):]
    else:
        p = Path(token)
    try:
        return p if p.is_file() else None
    except OSError:
        return None


def load_pixmap(token: str | None) -> QPixmap | None:
    """token → QPixmap；读不到返回 None。"""
    p = resolve_asset(token)
    if p is None:
        return None
    pm = QPixmap(str(p))
    return None if pm.isNull() else pm


def clamp_int(v, lo: int, hi: int, default: int) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


class StageDecorPanel(QWidget):
    """右栏 Inspector 新区块「场景 / 阵图」里的控件。

    控件一改就发 changed（程序 set_state 时不发）；state() / set_state() 读写
    与 QSettings / _AnimCanvas 同一份 dict（键见 DEFAULT_STATE）。
    """

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        # ---------------- 场景背景 ----------------
        row = QHBoxLayout()
        row.setSpacing(6)
        self._scene_on = QCheckBox("显示背景场景")
        self._scene_on.setStyleSheet("color: #96A1AD;")
        self._scene_on.toggled.connect(self._emit_changed)
        row.addWidget(self._scene_on)
        row.addStretch(1)
        self._scene_import_btn = QPushButton("导入…")
        self._scene_import_btn.setToolTip("导入自己的场景地图（png / jpg / webp / bmp）")
        self._scene_import_btn.setFixedHeight(24)
        self._scene_import_btn.clicked.connect(self._on_import_scene)
        row.addWidget(self._scene_import_btn)
        lay.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self._label("场景"))
        self._scene_combo = QComboBox()
        self._fill_combo(self._scene_combo, SCENE_BUILTINS)
        self._scene_combo.currentIndexChanged.connect(self._emit_changed)
        row.addWidget(self._scene_combo, 1)
        lay.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self._label("四周遮罩"))
        self._vignette = QSlider(Qt.Horizontal)
        self._vignette.setRange(0, 100)
        self._vignette.setValue(int(DEFAULT_STATE["vignette"]))
        self._vignette.valueChanged.connect(self._on_vignette_changed)
        row.addWidget(self._vignette, 1)
        self._vignette_lbl = QLabel("")
        self._vignette_lbl.setStyleSheet("color: #D4AF37; min-width: 34px;")
        self._vignette_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self._vignette_lbl)
        lay.addLayout(row)

        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet("background: #3A3F46; max-height: 1px; border: none;")
        lay.addWidget(sep)

        # ---------------- 阵图 ----------------
        row = QHBoxLayout()
        row.setSpacing(6)
        self._array_on = QCheckBox("显示阵图")
        self._array_on.setStyleSheet("color: #96A1AD;")
        self._array_on.toggled.connect(self._emit_changed)
        row.addWidget(self._array_on)
        row.addStretch(1)
        self._array_import_btn = QPushButton("导入…")
        self._array_import_btn.setToolTip("导入自己的阵图（透明 PNG 推荐）")
        self._array_import_btn.setFixedHeight(24)
        self._array_import_btn.clicked.connect(self._on_import_array)
        row.addWidget(self._array_import_btn)
        lay.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self._label("阵图"))
        self._array_combo = QComboBox()
        self._fill_combo(self._array_combo, [ARRAY_BUILTIN])
        self._array_combo.currentIndexChanged.connect(self._emit_changed)
        row.addWidget(self._array_combo, 1)
        lay.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self._label("缩放"))
        self._array_scale = QSlider(Qt.Horizontal)
        self._array_scale.setRange(20, 300)
        self._array_scale.setSingleStep(5)
        self._array_scale.setPageStep(10)
        self._array_scale.setValue(int(DEFAULT_STATE["array_scale"]))
        self._array_scale.valueChanged.connect(self._on_array_value_changed)
        row.addWidget(self._array_scale, 1)
        self._array_scale_lbl = QLabel("")
        self._array_scale_lbl.setStyleSheet("color: #D4AF37; min-width: 42px;")
        self._array_scale_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self._array_scale_lbl)
        lay.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self._label("透明度"))
        self._array_opacity = QSlider(Qt.Horizontal)
        self._array_opacity.setRange(0, 100)
        self._array_opacity.setValue(int(DEFAULT_STATE["array_opacity"]))
        self._array_opacity.valueChanged.connect(self._on_array_value_changed)
        row.addWidget(self._array_opacity, 1)
        self._array_opacity_lbl = QLabel("")
        self._array_opacity_lbl.setStyleSheet("color: #D4AF37; min-width: 34px;")
        self._array_opacity_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self._array_opacity_lbl)
        lay.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self._label("混合"))
        self._array_blend = QComboBox()
        self._fill_combo(self._array_blend, [(k, lbl) for k, lbl, _m in BLEND_MODES])
        self._array_blend.currentIndexChanged.connect(self._emit_changed)
        row.addWidget(self._array_blend, 1)
        lay.addLayout(row)

        self._refresh_labels()

    # ---------------- 小工具 ----------------
    @staticmethod
    def _label(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet("color: #96A1AD; font-size: 13px;")
        return lbl

    @staticmethod
    def _fill_combo(combo: QComboBox, items: list[tuple[str, str]]) -> None:
        for token, text in items:
            combo.addItem(text, token)
        # 右栏窄：按最少 8 个字宽算尺寸，别把 Inspector 撑出横向滚动
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(8)

    def _refresh_labels(self) -> None:
        self._vignette_lbl.setText(f"{self._vignette.value()}%")
        self._array_scale_lbl.setText(f"{self._array_scale.value()}%")
        self._array_opacity_lbl.setText(f"{self._array_opacity.value()}%")

    def _emit_changed(self, *_args) -> None:
        if not self._loading:
            self.changed.emit()

    def _on_vignette_changed(self, *_args) -> None:
        self._refresh_labels()
        self._emit_changed()

    def _on_array_value_changed(self, *_args) -> None:
        self._refresh_labels()
        self._emit_changed()

    @staticmethod
    def _add_custom(combo: QComboBox, path: str) -> None:
        idx = combo.findData(path)
        if idx < 0:
            combo.addItem("自定义 · " + (Path(path).name or path), path)
            idx = combo.count() - 1
        combo.setCurrentIndex(idx)

    @staticmethod
    def _select_token(combo: QComboBox, token: str) -> None:
        idx = combo.findData(token)
        if idx < 0:
            combo.addItem(Path(token).name or token, token)
            idx = combo.count() - 1
        combo.setCurrentIndex(idx)

    # ---------------- 导入 ----------------
    def _pick_image(self, title: str) -> str:
        path, _ = QFileDialog.getOpenFileName(
            self, title, "", "图片 (*.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*)")
        return path

    def _on_import_scene(self) -> None:
        path = self._pick_image("选择场景地图")
        if not path:
            return
        self._loading = True
        try:
            self._add_custom(self._scene_combo, path)
            self._scene_on.setChecked(True)
        finally:
            self._loading = False
        self._refresh_labels()
        self.changed.emit()

    def _on_import_array(self) -> None:
        path = self._pick_image("选择阵图")
        if not path:
            return
        self._loading = True
        try:
            self._add_custom(self._array_combo, path)
            self._array_on.setChecked(True)
        finally:
            self._loading = False
        self._refresh_labels()
        self.changed.emit()

    # ---------------- 状态 ----------------
    def state(self) -> dict:
        """当前控件值 → dict（键同 DEFAULT_STATE）。"""
        return {
            "scene_on": bool(self._scene_on.isChecked()),
            "scene": str(self._scene_combo.currentData() or DEFAULT_STATE["scene"]),
            "vignette": int(self._vignette.value()),
            "array_on": bool(self._array_on.isChecked()),
            "array": str(self._array_combo.currentData() or DEFAULT_STATE["array"]),
            "array_scale": int(self._array_scale.value()),
            "array_opacity": int(self._array_opacity.value()),
            "array_blend": str(self._array_blend.currentData() or "normal"),
        }

    def set_state(self, st: dict | None) -> None:
        """程序设置控件值（不触发 changed）。不认识的键 / 越界值一律回退默认。"""
        s = dict(DEFAULT_STATE)
        if st:
            s.update(st)
        self._loading = True
        try:
            self._scene_on.setChecked(bool(s["scene_on"]))
            self._select_token(self._scene_combo, str(s["scene"] or ""))
            self._vignette.setValue(
                clamp_int(s["vignette"], 0, 100, int(DEFAULT_STATE["vignette"])))
            self._array_on.setChecked(bool(s["array_on"]))
            self._select_token(self._array_combo, str(s["array"] or ""))
            self._array_scale.setValue(
                clamp_int(s["array_scale"], 20, 300, int(DEFAULT_STATE["array_scale"])))
            self._array_opacity.setValue(
                clamp_int(s["array_opacity"], 0, 100, int(DEFAULT_STATE["array_opacity"])))
            blend = str(s["array_blend"] or "normal")
            idx = self._array_blend.findData(blend)
            self._array_blend.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self._loading = False
        self._refresh_labels()
