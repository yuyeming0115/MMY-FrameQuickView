"""在导出的帧上画文字标签（M45）：标出「这是哪个动作」。

- 位置可选 6 个：左上 / 上中 / 右上 / 左下 / 下中 / 右下
- 语言可选：中文（待机、攻击…）/ English（idle、attack…）
- 深色半透明小底板 + 金色文字，保证在任何背景上都看得清
- 同一个文字只画一次底板图，之后每帧直接贴上去（几十帧也很快）

注意：标签是在「裁剪、放大之后」才画的（见 export_frames），所以它不会把内容范围撑大，
放大 2×/3× 时字也跟着等比变大。标签画在留白里：「按内容裁剪」的留白太小时可能盖到角色，
调大留白，或把标签换到角色没占的那一侧（比如脚下没东西就放下面）即可。
"""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

# 动作名 → 中文（模板里的动作是英文代号；这里是显示用的中文名，没收录的动作原样显示）
ACTION_ZH = {
    "idle": "待机", "run": "跑步", "attack": "攻击", "skill": "技能", "hurt": "受击",
    "block": "格挡", "dead": "死亡", "ride_idle": "骑乘待机", "ride_run": "骑乘跑步",
}

# 方向名 → 中文（罗盘方向；标在「各方向拼一张图」的每一格上）
DIR_ZH = {"E": "东", "SE": "东南", "S": "南", "SW": "西南", "W": "西", "NW": "西北", "N": "北", "NE": "东北"}

# (代号, 界面上显示的名字)；代号的第一个字母 t/b = 上/下，第二个字母 l/c/r = 左/中/右
POSITIONS = (("tl", "左上"), ("tc", "上中"), ("tr", "右上"),
             ("bl", "左下"), ("bc", "下中"), ("br", "右下"))
LANGS = (("zh", "中文"), ("en", "English"))

# 字体：前面几个能显示中文（微软雅黑最常见），后面是只能显示英文的兜底
_CJK_FONTS = ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc", "PingFang.ttc",
              "NotoSansCJK-Regular.ttc", "NotoSansCJKsc-Regular.otf", "wqy-microhei.ttc",
              "DroidSansFallbackFull.ttf")
_LATIN_FONTS = ("arial.ttf", "DejaVuSans.ttf")
_font_cache: dict[int, tuple] = {}


def _find_font(size: int):
    """返回 (字体, 这个字体能不能显示中文)。结果缓存，不重复找。"""
    if size in _font_cache:
        return _font_cache[size]
    found = None
    for name in _CJK_FONTS:
        try:
            found = (ImageFont.truetype(name, size), True)
            break
        except OSError:
            continue
    if found is None:
        for name in _LATIN_FONTS:
            try:
                found = (ImageFont.truetype(name, size), False)
                break
            except OSError:
                continue
    if found is None:
        try:
            found = (ImageFont.load_default(size=size), False)    # Pillow 10.1+ 内置字体，可指定大小
        except TypeError:
            found = (ImageFont.load_default(), False)              # 更老的版本：固定小字号，也能用
    _font_cache[size] = found
    return found


def cjk_font_available() -> bool:
    """这台电脑上有没有能显示中文的字体（没有的话中文标签会变成方块，改用英文）。"""
    return _find_font(12)[1]


def action_label(action: str, lang: str = "zh") -> str:
    """动作名 → 标签文字。lang="zh" 用中文名（没收录或没有中文字体就原样用英文代号），"en" 用英文代号。"""
    if lang == "zh" and cjk_font_available():
        return ACTION_ZH.get(action, action)
    return action


def direction_label(direction: str, lang: str = "zh") -> str:
    """方向名 → 标签文字（和 action_label 一样：没有中文字体 / 没收录就原样用英文代号）。"""
    if lang == "zh" and cjk_font_available():
        return DIR_ZH.get(direction, direction)
    return direction


def _badge(text: str, font, scale: int, px: int) -> Image.Image:
    """一张带文字的小底板（RGBA）。px = 字号（已乘过放大倍数），底板的留白跟着字号一起变大。"""
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    left, top, right, bottom = probe.textbbox((0, 0), text, font=font)
    pad = max(3 * scale, round(px / 4))
    w, h = right - left + 2 * pad, bottom - top + 2 * pad
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=max(3 * scale, pad), fill=(30, 32, 35, 215))
    d.text((pad - left, pad - top), text, font=font, fill=(212, 175, 55, 255))
    return img


def draw_labels(frames: list[Image.Image], labels: list[str], scale: int = 1,
                pos: str = "tl", size: int = 12) -> None:
    """给每一帧贴上对应的文字标签（就地修改 frames）。

    labels 和 frames 一一对应，空字符串 = 这一帧不画。
    pos 是 POSITIONS 里的代号（"tl" 左上 … "br" 右下），不认识的按左上处理。
    size 是字号（像素，1× 时的大小；导出放大 2×/3× 时字会跟着等比变大），默认 12。
    """
    scale = max(1, int(scale))
    if pos not in {p for p, _ in POSITIONS}:
        pos = "tl"
    size = max(6, min(200, int(size)))
    px = size * scale
    font = _find_font(px)[0]
    cache: dict[str, Image.Image] = {}
    margin = 2 * scale
    for frame, text in zip(frames, labels):
        if not text:
            continue
        badge = cache.get(text)
        if badge is None:
            badge = cache[text] = _badge(text, font, scale, px)
        w, h = frame.size
        # 画面比标签还小时只贴放得下的那一部分，不报错
        part = badge.crop((0, 0, min(badge.width, max(0, w - 2 * margin)),
                           min(badge.height, max(0, h - 2 * margin))))
        pw, ph = part.size
        if pw <= 0 or ph <= 0:
            continue
        if pos[1] == "l":
            x = margin
        elif pos[1] == "c":
            x = (w - pw) // 2
        else:
            x = w - pw - margin
        y = margin if pos[0] == "t" else h - ph - margin
        frame.alpha_composite(part, (max(0, x), max(0, y)))
