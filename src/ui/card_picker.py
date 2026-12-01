"""卡片式单选（M45 导出弹窗用）：一排大按钮，直接点一个就选中，不用先展开下拉列表。

为什么要有它
------------
导出格式有 5 种，以前是下拉框：先点开、再从一长串带括号说明的文字里挑，慢。
改成一排卡片，选项一眼全看见，点一下就选中。

接口刻意做得和 QComboBox 一样（addItem / currentData / currentIndex / setCurrentIndex /
findData / itemText / count / currentIndexChanged），原来写给下拉框的代码和测试都不用改。

样式：没选中 = 深色卡片 + 灰边；鼠标放上去 = 浅灰边；选中 = 金色边框 + 淡金底 + 金色标题。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

_GOLD = "#D4AF37"

_CARD_QSS = f"""
QPushButton#fmtCard {{
    background: #2A2E33; border: 2px solid #3A3F46; border-radius: 8px; padding: 0;
}}
QPushButton#fmtCard:hover {{ border-color: #96A1AD; }}
QPushButton#fmtCard[sel="true"] {{ background: rgba(212,175,55,0.14); border-color: {_GOLD}; }}
QPushButton#fmtCard:focus {{ border-color: #E8E4D9; }}
QPushButton#fmtCard[sel="true"]:focus {{ border-color: {_GOLD}; }}
"""


class _Card(QPushButton):
    """一张卡片：上面标题，下面一行小字说明。"""

    def __init__(self, title: str, desc: str, parent=None):
        super().__init__(parent)
        self.setObjectName("fmtCard")
        self.setCheckable(False)                     # 选中状态由 CardPicker 管，不用按钮自己的「按下」
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(54)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(1)
        self._title = QLabel(title)
        self._title.setAlignment(Qt.AlignCenter)
        self._desc = QLabel(desc)
        self._desc.setAlignment(Qt.AlignCenter)
        for lbl in (self._title, self._desc):
            lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)   # 点击穿过文字，落到卡片上
        lay.addWidget(self._title)
        lay.addWidget(self._desc)
        self.set_selected(False)

    def set_selected(self, sel: bool) -> None:
        self.setProperty("sel", "true" if sel else "false")
        self.style().unpolish(self)                  # 属性变了要重新套一遍样式才会生效
        self.style().polish(self)
        self._title.setStyleSheet(
            f"background: transparent; font-size: 14px; font-weight: 600; "
            f"color: {_GOLD if sel else '#E8E4D9'};")
        self._desc.setStyleSheet(
            f"background: transparent; font-size: 13px; color: {'#C9B56A' if sel else '#96A1AD'};")


class CardPicker(QWidget):
    """一排卡片，单选。用法见文件开头。"""

    currentIndexChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(_CARD_QSS)
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(6)
        self._cards: list[_Card] = []
        self._data: list = []
        self._text: list[str] = []
        self._tips: list[str] = []
        self._index = -1

    # ---------------- 和 QComboBox 同名的接口 ----------------
    def addItem(self, text: str, data=None, desc: str = "", tip: str = "") -> None:
        """加一张卡片。text = 标题，desc = 标题下面的一行小字，tip = 鼠标放上去的完整说明。"""
        card = _Card(text, desc)
        card.setToolTip(tip or desc)
        i = len(self._cards)
        card.clicked.connect(lambda _=False, k=i: self.setCurrentIndex(k))
        self._lay.addWidget(card, 1)                  # 每张卡片平分宽度
        self._cards.append(card)
        self._data.append(data)
        self._text.append(text)
        self._tips.append(tip or desc)
        if self._index < 0:                           # 第一张自动选中（和下拉框一样）
            self._index = 0
            card.set_selected(True)

    def count(self) -> int:
        return len(self._cards)

    def currentIndex(self) -> int:
        return self._index

    def setCurrentIndex(self, i: int) -> None:
        if not (0 <= i < len(self._cards)) or i == self._index:
            return
        if 0 <= self._index < len(self._cards):
            self._cards[self._index].set_selected(False)
        self._index = i
        self._cards[i].set_selected(True)
        self.currentIndexChanged.emit(i)

    def currentData(self):
        return self._data[self._index] if 0 <= self._index < len(self._data) else None

    def currentText(self) -> str:
        return self._text[self._index] if 0 <= self._index < len(self._text) else ""

    def currentTip(self) -> str:
        """当前选中那张卡片的完整说明（弹窗里显示在卡片下面一行）。"""
        return self._tips[self._index] if 0 <= self._index < len(self._tips) else ""

    def findData(self, data) -> int:
        for i, d in enumerate(self._data):
            if d == data:
                return i
        return -1

    def itemText(self, i: int) -> str:
        return self._text[i]

    def itemData(self, i: int):
        return self._data[i]

    def card(self, i: int) -> QPushButton:
        """第 i 张卡片（测试里模拟点击用）。"""
        return self._cards[i]
