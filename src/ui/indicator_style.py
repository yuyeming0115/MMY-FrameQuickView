"""深色界面里「勾选框 / 单选框」的清晰样式（M45 导出弹窗用）。

为什么要有它
------------
系统默认的勾选框、单选框在深色界面里几乎看不见：没选中的圆圈颜色和背景几乎一样，
选中的勾（✓）也没有底色衬着，只能看到一个孤零零的勾——用户根本分不清选了哪个。

这里的做法：
- 没选中：深色底 + 灰色边框（看得见「这里有个框」）
- 鼠标放上去：边框变金色
- 选中：勾选框 = 金色实心底 + 深色勾；单选框 = 金色边框 + 中间一个金色圆点
- 不可用：整体变暗

「勾」和「圆点」没法用纯样式表画，所以第一次用时用 Qt 画成小图片存到系统临时目录，样式表引用它们。
用法： widget.setStyleSheet(indicator_qss())  （只对这个控件里面的勾选框/单选框生效）
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF

GOLD = "#D4AF37"
_SIZE = 14                       # 图标尺寸（和下面样式表里指示器内部的宽高一致）
_cache: str | None = None


def _canvas() -> tuple[QImage, QPainter]:
    img = QImage(_SIZE, _SIZE, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    return img, p


def _draw_check(path: Path, color: str) -> None:
    """画一个勾。"""
    img, p = _canvas()
    pen = QPen(QColor(color))
    pen.setWidthF(2.2)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.drawPolyline(QPolygonF([QPointF(3.2, 7.4), QPointF(6.0, 10.2), QPointF(10.8, 3.8)]))
    p.end()
    img.save(str(path), "PNG")


def _draw_dot(path: Path, color: str) -> None:
    """画一个实心圆点。"""
    img, p = _canvas()
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(QPointF(_SIZE / 2, _SIZE / 2), 3.6, 3.6)
    p.end()
    img.save(str(path), "PNG")


def _icons() -> dict[str, str]:
    """生成（或复用）图标文件，返回 {名字: 路径（正斜杠，可直接写进样式表）}。"""
    folder = Path(tempfile.gettempdir()) / "fqv_ui_icons"
    folder.mkdir(parents=True, exist_ok=True)
    spec = {
        "check": (_draw_check, "#1E2023"),
        "check_off": (_draw_check, "#3A3F46"),            # 不可用时的勾：很暗，和金色可用态拉开差距
        "dot": (_draw_dot, GOLD),
        "dot_off": (_draw_dot, "#5A616A"),
    }
    out = {}
    for name, (fn, color) in spec.items():
        path = folder / f"{name}_{color.lstrip('#')}.png"        # 颜色写进文件名：改颜色不会读到旧图
        if not path.exists():
            fn(path, color)
        out[name] = path.as_posix()
    return out


def indicator_qss() -> str:
    """返回勾选框 / 单选框的样式表（第一次调用时会生成图标文件）。"""
    global _cache
    if _cache is None:
        ic = _icons()
        _cache = f"""
QCheckBox::indicator, QRadioButton::indicator {{
    width: 14px; height: 14px; border: 2px solid #96A1AD; background: #1E2023;
}}
QCheckBox::indicator {{ border-radius: 4px; }}
QRadioButton::indicator {{ border-radius: 9px; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {GOLD}; }}
QCheckBox::indicator:checked {{
    background: {GOLD}; border-color: {GOLD}; image: url("{ic['check']}");
}}
QRadioButton::indicator:checked {{
    border-color: {GOLD}; image: url("{ic['dot']}");
}}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{
    border-color: #4A4F56; background: #2A2E33;
}}
QCheckBox::indicator:checked:disabled {{
    background: #4A4628; border-color: #4A4628; image: url("{ic['check_off']}");
}}
QRadioButton::indicator:checked:disabled {{
    border-color: #5A616A; image: url("{ic['dot_off']}");
}}
QCheckBox:disabled, QRadioButton:disabled {{ color: #5A616A; }}
QListView::indicator {{
    width: 14px; height: 14px; border: 2px solid #96A1AD; border-radius: 4px; background: #1E2023;
}}
QListView::indicator:hover {{ border-color: {GOLD}; }}
QListView::indicator:checked {{
    background: {GOLD}; border-color: {GOLD}; image: url("{ic['check']}");
}}
"""
    return _cache
