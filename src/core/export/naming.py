"""导出文件命名（旧版规范）：中文名-ID-中文动作[-方向]。

规则（用户确认的旧版规范）：
- 资源名（文件夹 / 文件名前缀）= `{中文名}-{ID}`，没有中文名时只用 ID / 原名
- 每个动作一个文件：`{资源名}-{中文动作}`，动作英文代号用 label.ACTION_ZH 换成中文
- 方向：该角色本次只导出一个方向时不写方向；多方向并存时再追加 `-{方向}` 避免重名
  （如 `拓跋影「双刀」职业-501521005-攻击-SE.gif`）
- 展示合集：`{资源名}-展示[-{方向}]`；「各方向拼一张」：`{资源名}-{中文动作}-全向-帧N`
"""
from __future__ import annotations

from .label import ACTION_ZH


def action_cn(action: str) -> str:
    """动作代号 → 文件名里的中文名（没收录的动作原样返回；不依赖本机中文字体）。"""
    return ACTION_ZH.get(action, action)


def item_stem(name: str, action: str, direction: str = "", multi_dir: bool = False,
              tag: str = "") -> str:
    """单个动画的文件名（不含扩展名）。"""
    stem = f"{name}-{action_cn(action)}"
    if multi_dir and direction:
        stem = f"{stem}-{direction}"
    return f"{stem}{tag}"


def showcase_stem(name: str, direction: str = "", multi_dir: bool = False,
                  tag: str = "") -> str:
    """展示合集的文件名（不含扩展名）。"""
    stem = f"{name}-展示"
    if multi_dir and direction:
        stem = f"{stem}-{direction}"
    return f"{stem}{tag}"


def dirs_stem(name: str, action: str, frame_no: int, tag: str = "") -> str:
    """「各方向拼一张」的文件名（不含扩展名）。"""
    return f"{name}-{action_cn(action)}-全向-帧{frame_no}{tag}"
