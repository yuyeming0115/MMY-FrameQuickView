"""M51：角色卡面品质（橙卡 / 红卡）判定与覆写。

数据来源
--------
默认名单照搬 MMY Studio（`MMY-FrameMatrix` 的 `settings_manager.gd`：
`DEFAULT_RED_CARD_IDS` / `DEFAULT_ORANGE_CARD_IDS`）——**只取默认名单**，
不读它那边的 `app_settings.json`；本工具自己的覆写存在本工具的 QSettings
（`rarity/overrides/<res_id>`，由 app 读写，本模块不依赖 Qt）。

值约定
------
- `"red"`    红卡（👑）
- `"orange"` 橙卡（◆）
- `""`       普通 / 无标记

覆写：`overrides` 字典里 `"red"` / `"orange"` / `"normal"`（显式设为普通）三种值。
显式设为「普通」要能和「没有覆写、回退默认」区分开，所以用 `"normal"` 这个哨兵值。
"""
from __future__ import annotations

RARITY_RED = "red"
RARITY_ORANGE = "orange"
RARITY_NORMAL = "normal"           # 覆写里的哨兵：显式设为普通（压过默认名单）

# 默认红卡（8 个）
DEFAULT_RED_IDS: tuple[str, ...] = (
    "502501", "502502", "502503", "502504", "502505",
    "502030", "502042", "504014",
)
# 默认橙卡（21 个）
DEFAULT_ORANGE_IDS: tuple[str, ...] = (
    "502005", "502006", "502013", "502014", "502015", "502016", "502017",
    "502018", "502019", "502020", "502021", "502025", "502026", "502027",
    "502028", "502029", "502031", "502032", "502033", "502034", "502039",
)


def default_rarity(res_id: str) -> str:
    """按默认名单判品质：红卡优先，未命中返回 ""。"""
    cid = (res_id or "").strip()
    if not cid:
        return ""
    for rid in DEFAULT_RED_IDS:
        if cid == rid or cid.startswith(rid + "_"):
            return RARITY_RED
    for oid in DEFAULT_ORANGE_IDS:
        if cid == oid or cid.startswith(oid + "_"):
            return RARITY_ORANGE
    return ""


def resolve_rarity(res_id: str, overrides: dict | None) -> str:
    """生效品质：有覆写用覆写（"normal" → ""），否则回退默认名单。"""
    cid = (res_id or "").strip()
    if not cid:
        return ""
    ov = (overrides or {}).get(cid)
    if ov == RARITY_RED or ov == RARITY_ORANGE:
        return ov
    if ov == RARITY_NORMAL:
        return ""
    return default_rarity(cid)


def override_value(res_id: str, rarity: str) -> str | None:
    """用户选的新品质 → 该存进 overrides 的值；None 表示应删掉覆写（回到默认）。

    - 选的和默认名单一样 → 删覆写
    - 选 ""（普通）且默认也不是普通 → 存哨兵 "normal"
    """
    clean = rarity if rarity in (RARITY_RED, RARITY_ORANGE) else ""
    return None if clean == default_rarity(res_id) else (clean or RARITY_NORMAL)


def rarity_label(rarity: str) -> str:
    """徽章文案（列表/菜单共用）。"""
    if rarity == RARITY_RED:
        return "👑 红卡"
    if rarity == RARITY_ORANGE:
        return "◆ 橙卡"
    return ""
