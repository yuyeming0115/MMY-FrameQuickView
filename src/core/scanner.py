"""文件夹扫描 + 模板匹配 + 缺漏检测 + 同ID分组。

设计要点（v0.3 定稿）：
- 帧号跨动作连续编号（idle 0001-0008, attack 0017-0024），
  断档检测只要求「动作内 min→max 区间连续」，不要求从 0001 开始。
- 文件夹命名兼容纯 ID（505026）与 {id}_{part}（50104101_shadow）。
- 扫描阶段只读文件名，不解码图像，保证毫秒级响应。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .template import Template


@dataclass
class ActionData:
    """单个 方向×动作 的帧数据。"""
    _frames: list = field(default_factory=list)        # 按帧号排序
    numbers: list[int] = field(default_factory=list)
    gaps: list[int] = field(default_factory=list)      # min→max 内缺失的帧号
    plist_path: Path | None = None                     # 图集模式下的 plist 路径（惰性加载帧）

    def __init__(
        self,
        frames: list | None = None,
        numbers: list[int] | None = None,
        gaps: list[int] | None = None,
        plist_path: Path | None = None,
    ):
        self._frames = list(frames) if frames else []
        self.numbers = list(numbers) if numbers else []
        self.gaps = list(gaps) if gaps else []
        self.plist_path = plist_path

    @property
    def frames(self) -> list:
        if self.plist_path is not None and not self._frames:
            from .atlas import parse_plist_frames
            self._frames = parse_plist_frames(self.plist_path)
            # 同步更新 numbers 与 gaps，保证断档检测与 HUD 账目有效
            nums = []
            for f in self._frames:
                m = re.search(r"(\d+)", getattr(f, "stem", str(f)))
                if m:
                    nums.append(int(m.group(1)))
            self.numbers = sorted(nums)
            if self.numbers:
                present = set(self.numbers)
                self.gaps = [n for n in range(self.numbers[0], self.numbers[-1] + 1) if n not in present]
            else:
                self.gaps = []
        return self._frames

    @frames.setter
    def frames(self, val: list) -> None:
        self._frames = list(val)

    @property
    def count(self) -> int:
        return len(self.frames)

    @property
    def continuous(self) -> bool:
        return not self.gaps


@dataclass
class PartData:
    """一个部件文件夹的完整扫描结果。"""
    folder: Path
    res_id: str
    part: str | None                       # None = 纯ID整体资源
    matrix: dict[str, dict[str, ActionData]] = field(default_factory=dict)
    character_type: str = ""               # protagonist / non_protagonist（归一化后）
    effective_type: str = ""               # 查漏实际使用的类型（覆盖 wings/mount/npc/空）
    missing_directions: list[str] = field(default_factory=list)
    # 模板无期望动作、资源也没有的方向（如 worldboss 变体的 E/N/NW/S）→ 不适用（UI 灰显）
    unexpected_directions: list[str] = field(default_factory=list)
    # 方向存在但「约定动作」缺失: {direction: [action, ...]}（按角色类型+方向基准）
    missing_actions: dict[str, list[str]] = field(default_factory=list)
    # 模板外多余动作: {direction: [action, ...]}（如旧工程的 catch/sprint）
    extra_actions: dict[str, list[str]] = field(default_factory=dict)
    # 警告级缺漏（如 fills 缺失）：不进红色 missing，只在左栏/状态栏橙色提示
    warning_directions: list[str] = field(default_factory=list)
    warning_actions: dict[str, list[str]] = field(default_factory=dict)
    # 扁平结构资源（特效类）：无方向/动作层级，matrix key 为虚拟方向（如「特效」）
    is_flat: bool = False
    # M53：进阶/等级后缀（`_lv1` / `_lv2` …）；空 = 基础装
    level: str = ""

    @property
    def name(self) -> str:
        return self.folder.name

    @property
    def has_issues(self) -> bool:
        if self.missing_directions or self.missing_actions or self.extra_actions:
            return True
        return any(not ad.continuous for d in self.matrix.values() for ad in d.values())

    @property
    def has_warnings(self) -> bool:
        return bool(self.warning_directions or self.warning_actions)

    def action_data(self, direction: str, action: str) -> ActionData | None:
        return self.matrix.get(direction, {}).get(action)

    def available_directions(self) -> list[str]:
        return list(self.matrix.keys())

    def available_actions(self, direction: str) -> list[str]:
        return list(self.matrix.get(direction, {}).keys())


@dataclass
class IdGroup:
    """部件分组（叠层配套校验的基本单位）。

    - ID 组：同 res_id 部件；key = res_id；组头显示由 part_list 查匹配表拼接
    - 套装组（M23）：同一父文件夹下跨 ID 部件；key = 父文件夹完整路径；
      display_name = 文件夹名去 `_部件` 后缀；res_id = body 部件的 ID
    - 变体组（M36.1）：worldboss 变体独立成组（左栏主项）；key = 变体文件夹路径；
      display_name = `{res_id}_世界BOSS`；组内仅 1 个 worldboss 部件
    """
    res_id: str
    parts: list[PartData] = field(default_factory=list)
    key: str = ""                             # 组唯一键（左栏选择/红点刷新/组查找用）
    is_outfit: bool = False                   # 是否套装组
    is_variant: bool = False                  # M36.1：是否 worldboss 变体组（左栏主项）
    display_name: str = ""                    # 套装/变体组头显示名（ID 组为空）
    level: str = ""                           # M53：等级后缀（lv1/lv2/lv3），空 = 基础装
    # 配套异常：某部位缺失而组内其他部件拥有的 (direction, action)
    pairing_issues: list[str] = field(default_factory=list)
    # 按角色类型+方向基准的缺漏（组视图按钮矩阵/状态栏用）
    character_type: str = ""
    effective_type: str = ""               # 查漏实际使用的类型（覆盖 wings/mount/npc）
    missing_directions: list[str] = field(default_factory=list)
    # 模板无期望动作、组内也没有的方向（worldboss 组专用）→ 不适用（UI 灰显）
    unexpected_directions: list[str] = field(default_factory=list)
    missing_actions: dict[str, list[str]] = field(default_factory=dict)
    # 模板外多余动作（组内并集）: {direction: [action, ...]}
    extra_actions: dict[str, list[str]] = field(default_factory=dict)
    # 警告级缺漏（如 fills 缺失）：组内非 fills 部件存在、但整组没有 fills
    missing_fills: list[str] = field(default_factory=list)   # 缺的方向
    # 组内 fills 部件的警告级缺漏
    fills_warning_directions: list[str] = field(default_factory=list)
    fills_warning_actions: dict[str, list[str]] = field(default_factory=dict)
    # 资源分类（模板 categories 规则匹配：主角/伙伴/怪物/BOSS/NPC/坐骑/翅膀/特效）
    category: str = ""
    # 组内全部为扁平结构资源（特效类）→ 跳过方向/动作查漏
    is_flat: bool = False

    @property
    def has_issues(self) -> bool:
        if self.pairing_issues or self.missing_directions or self.missing_actions or self.extra_actions:
            return True
        return any(p.has_issues for p in self.parts)

    @property
    def has_warnings(self) -> bool:
        if self.missing_fills or self.fills_warning_directions or self.fills_warning_actions:
            return True
        return any(p.has_warnings for p in self.parts)


@dataclass
class ScanResult:
    root: Path
    parts: list[PartData] = field(default_factory=list)
    groups: list[IdGroup] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)   # 不匹配模板的子文件夹名
    # 全局特效库（M26）：所有 is_flat 特效，无论物理位置（套装目录内 / 最外层
    # 独立文件夹 / 任意深度），统一收集，供任意套装"穿戴"选择。
    # 特效是通用资源，不应要求复制到每个套装目录。
    fx_library: list[PartData] = field(default_factory=list)
    # 全局翅膀库（M28）：所有 wings 部件，无论物理位置，供任意套装穿戴。
    # 与特效的差异：翅膀是常规部件（有方向/动作层级），穿戴时按当前 (方向,动作)
    # 取帧；特效是扁平结构，取自身序列。
    wing_library: list[PartData] = field(default_factory=list)


def _scan_action_folder(action_dir: Path, tpl: Template) -> ActionData:
    """读取动作文件夹内的帧文件，提取帧号并检测断档。"""
    rx = tpl.frame_regex()
    exts = tpl.ext_set()
    pairs: list[tuple[int, Path]] = []
    for fp in action_dir.iterdir():
        if not fp.is_file() or fp.suffix.lower() not in exts:
            continue
        m = rx.match(fp.name)
        if m:
            pairs.append((int(m.group(1)), fp))
    pairs.sort(key=lambda x: x[0])
    numbers = [n for n, _ in pairs]
    gaps: list[int] = []
    if numbers:
        present = set(numbers)
        gaps = [n for n in range(numbers[0], numbers[-1] + 1) if n not in present]
    return ActionData(frames=[p for _, p in pairs], numbers=numbers, gaps=gaps)


def _scan_flat_folder(folder: Path, tpl: Template, rule: dict) -> dict[str, dict[str, ActionData]]:
    """扁平结构扫描（特效类）：文件直接放在部件根目录，命名 `前缀_序号.ext`。

    按文件名前缀分组为多个帧序列，映射为 {虚拟方向: {前缀: ActionData}}，
    帧号断档检测与常规序列一致（min→max 区间连续，不要求从 1 开始）。
    frame_pattern 匹配去扩展名的 stem：group(1)=前缀（动作名），group(2)=帧号。
    """
    rx = re.compile(rule.get("frame_pattern", r"^(.+?)_(\d+)$"), re.IGNORECASE)
    exts = tpl.ext_set()
    virtual_dir = rule.get("virtual_direction", "特效")
    seqs: dict[str, list[tuple[int, Path]]] = {}
    try:
        entries = list(folder.iterdir())
    except OSError:
        return {}
    for fp in entries:
        if not fp.is_file() or fp.suffix.lower() not in exts:
            continue
        m = rx.match(fp.stem)
        if m:
            seqs.setdefault(m.group(1), []).append((int(m.group(2)), fp))
    matrix: dict[str, dict[str, ActionData]] = {}
    for prefix, pairs in seqs.items():
        pairs.sort(key=lambda x: x[0])
        numbers = [n for n, _ in pairs]
        gaps = [n for n in range(numbers[0], numbers[-1] + 1)
                if n not in set(numbers)] if numbers else []
        matrix.setdefault(virtual_dir, {})[prefix] = ActionData(
            frames=[p for _, p in pairs], numbers=numbers, gaps=gaps)
    return matrix


def _is_flat_folder(folder: Path, tpl: Template) -> bool:
    """判定 folder 是否为扁平结构资源：名字解析为纯 ID 且命中模板 flat 规则。"""
    parsed = tpl.parse_folder_name(folder.name)
    if parsed is None or parsed[1] is not None:
        return False
    return tpl.flat_rule(parsed[0]) is not None


def _looks_like_part_folder(folder: Path, tpl: Template) -> bool:
    """结构检测兜底：folder 子目录中有 ≥2 个是模板已知 direction/action。

    用于识别 parse_folder_name 无法命中的整体资源（如新工程的 503026_神龙，
    命名为 {id}_{中文名}，既非 {id}_{part} 也非纯 ID）。靠实际子目录结构
    判定，避免误把分类文件夹（如 504004_黑龙王，其下是 Render_Output）当资源。
    """
    try:
        children = [c.name for c in folder.iterdir() if c.is_dir()]
    except OSError:
        return False
    known = set(tpl.directions) | set(tpl.actions)
    hits = sum(1 for name in children if name in known)
    return hits >= 2


def _is_leaf_part_folder(folder: Path, tpl: Template) -> bool:
    """判定 folder 是否为「叶子部件文件夹」：直接子目录含 ≥1 个 direction。

    用于区分真部件文件夹（内层直接是 E/N/NW/S/SE 方向）与「ID 壳 / 分类文件夹」：
    如 怪物/503006/503006_body，503006 名字是纯 ID 但内层是 503006_body 等部件壳，
    不是部件文件夹，需继续下钻。而 503026_神龙（整体资源）内层直接是 direction，
    是叶子部件文件夹。名字解析交给 scan_part 内的 _parse_folder_or_struct。
    """
    try:
        children = [c.name for c in folder.iterdir() if c.is_dir()]
    except OSError:
        return False
    dirs = set(tpl.directions)
    return any(name in dirs for name in children)


def _parse_folder_or_struct(folder: Path, tpl: Template) -> tuple[str, str | None, str] | None:
    """先按名字解析，失败时用子目录结构兜底（整体资源）。返回 (res_id, part, level)。

    - 名字命中 {id}_{part} 或纯 ID → 直接返回（尾置 `_lvN` 会作为 level 剥离）
    - 名字不命中但子目录结构像部件 → 视为整体资源，res_id 取文件夹名的数字前缀
      （如 503026_神龙 → res_id=503026）；无数字前缀则用整个文件夹名
    - 都不命中 → 返回 None（交给上层继续递归）
    """
    parsed = tpl.parse_folder_name_ex(folder.name)
    if parsed is not None:
        return parsed
    if _looks_like_part_folder(folder, tpl):
        m = re.match(r"^(\d+)", folder.name)
        res_id = m.group(1) if m else folder.name
        return res_id, None, ""
    return None



def level_label(level: str) -> str:
    """M53：等级后缀的显示名（lv1 → 1阶，lv2 → 2阶…；无法识别的原样返回）。"""
    if not level:
        return ""
    m = re.fullmatch(r"lv(\d+)", level, re.IGNORECASE)
    if m:
        return f"{int(m.group(1))}阶"
    return level


def scan_part(folder: Path, tpl: Template, char_type_of=None) -> PartData | None:
    """扫描单个部件文件夹。folder_pattern 不匹配或内部无有效结构时返回 None。

    char_type_of: 可选 Callable[res_id] -> str|None，返回匹配表中的原始类型字段；
                  内部的角色类型归一化交给 tpl.resolve_char_type。
    """
    parsed = _parse_folder_or_struct(folder, tpl)
    if parsed is None:
        return None
    res_id, part, level = parsed
    raw_type = char_type_of(res_id) if char_type_of else None
    if raw_type:
        char_type = tpl.resolve_char_type(raw_type)
    else:
        # 匹配表未标注类型 → 按模板分类规则推断（如 501 前缀 → 主角）；仍未命中用默认类型
        char_type = tpl.infer_char_type(res_id, [part]) or tpl.default_character_type

    matrix: dict[str, dict[str, ActionData]] = {}
    # hierarchy: ["direction","action"]（默认）或 ["action","direction"]
    first, second = tpl.hierarchy[0], tpl.hierarchy[1]
    first_list = tpl.directions if first == "direction" else tpl.actions
    second_list = tpl.actions if second == "action" else tpl.directions

    for first_name in first_list:
        first_dir = folder / first_name
        if not first_dir.is_dir():
            continue
        col: dict[str, ActionData] = {}
        for second_name in second_list:
            second_dir = first_dir / second_name
            if not second_dir.is_dir():
                continue
            ad = _scan_action_folder(second_dir, tpl)
            if ad.count > 0:
                col[second_name] = ad
        if col:
            matrix[first_name] = col

    if not matrix:
        # 常规方向/动作结构无有效内容 → 尝试扁平结构（特效类，仅纯 ID 整体资源）。
        # 带 _part 后缀的文件夹不做扁平兜底，防止把常规部件误判成特效。
        if part is not None:
            return None
        rule = tpl.flat_rule(res_id)
        if rule is None:
            return None
        matrix = _scan_flat_folder(folder, tpl, rule)
        if not matrix:
            return None
        # 扁平资源无方向/动作约定 → 不做查漏，仅帧号断档检测（ActionData.gaps）
        return PartData(
            folder=folder, res_id=res_id, part=None, matrix=matrix,
            character_type=char_type, effective_type="flat", is_flat=True,
            level=level,
        )

    # matrix 的 key 统一为 (direction, action) 语义
    if first != "direction":
        matrix = _transpose(matrix)

    # 检测模板外多余动作：遍历各方向实际子目录，不在 tpl.actions 但有有效帧的
    known_actions = set(tpl.actions)
    extra_actions: dict[str, list[str]] = {}
    for d in matrix:
        dir_path = folder / d
        if not dir_path.is_dir():
            continue
        try:
            children = [c for c in dir_path.iterdir() if c.is_dir()]
        except OSError:
            continue
        extras: list[str] = []
        for c in children:
            if c.name in known_actions:
                continue
            ad = _scan_action_folder(c, tpl)
            if ad.count > 0:
                extras.append(c.name)
        if extras:
            extra_actions[d] = extras

    missing_directions = [d for d in tpl.directions if d not in matrix]
    missing_actions: dict[str, list[str]] = {}
    # shadow 是配套部件（影子），动作跟随主体，不单独查漏。
    # fills 参与查漏，但作为「警告级」：缺失写入 warning_* 字段（左栏橙点/状态栏橙字），
    # 不进红色 missing（不打红按钮矩阵）。其漏检基准 = 本角色类型×方向约定动作。
    # 翅膀部件用 wings 规则；坐骑部件用 mount 规则；其他按角色类型。
    # NPC 兜底：匹配表未标类型（default non_protagonist）且实际无任何
    # attack/skill/hurt/block/dead/ride_* 动作 → 按 npc 规则（5方向仅 idle/run）。
    if level:
        # M53：进阶/等级变体（如 _lv1）只按自身拥有的动作播放，不套主角查漏基准
        part_type = "level"
    elif part == "shadow":
        part_type = ""  # 空 → expected_actions 返回 [] → 不查漏
    elif part == "wings":
        part_type = "wings"
    elif part in ("ride_front", "ride_back"):
        part_type = "mount"
    elif part == "worldboss":
        # M36：worldboss 变体独立约定（模板 worldboss 规则，默认仅 SE×idle/attack/skill）
        part_type = "worldboss"
    else:
        part_type = char_type
        if char_type == tpl.default_character_type:
            # 收集该部件实际拥有的所有动作
            owned_actions: set[str] = set()
            for col in matrix.values():
                owned_actions.update(col.keys())
            combat = {"attack", "skill", "hurt", "block", "dead"}
            ride = {"ride_idle", "ride_run"}
            # 无战斗动作也无坐骑动作 → NPC（只有 idle/run）
            if not (owned_actions & combat) and not (owned_actions & ride):
                part_type = "npc"
    # fills 的查漏基准：与主体一致（按角色类型），但结果记入警告级
    if level:
        missing_directions = []
        unexpected_directions = []
    missing_directions_ = missing_directions
    missing_actions_ = missing_actions
    for d in (matrix if part != "fills" else set(tpl.directions)):
        if part == "fills" and d not in matrix:
            missing_actions_.setdefault(d, list(tpl.expected_actions(part_type, d)))
            continue
        expected = tpl.expected_actions(part_type, d)
        miss = [a for a in expected if a not in matrix[d]]
        if miss:
            missing_actions_[d] = miss

    # M36：worldboss 变体只对「模板有期望动作的方向」查漏；其余方向缺失 = 不适用
    # （灰显），不算红色缺失；变体意外拥有某方向则正常显示、不标任何状态。
    unexpected_directions: list[str] = []
    if part_type == "worldboss":
        expected_dirs = [d for d in tpl.directions if tpl.expected_actions("worldboss", d)]
        missing_directions = [d for d in expected_dirs if d not in matrix]
        unexpected_directions = [d for d in tpl.directions
                                 if d not in expected_dirs and d not in matrix]

    if part == "fills":
        warning_directions = [d for d in tpl.directions if d not in matrix]
        warning_actions = {d: a for d, a in missing_actions_.items() if a}
        return PartData(
            folder=folder, res_id=res_id, part=part, matrix=matrix,
            character_type=char_type, effective_type=part_type,
            missing_directions=[], missing_actions={},
            extra_actions=extra_actions,
            warning_directions=warning_directions, warning_actions=warning_actions,
            level=level,
        )

    return PartData(
        folder=folder, res_id=res_id, part=part, matrix=matrix,
        character_type=char_type, effective_type=part_type,
        missing_directions=missing_directions,
        unexpected_directions=unexpected_directions,
        missing_actions=missing_actions,
        extra_actions=extra_actions,
        level=level,
    )


def _transpose(matrix: dict[str, dict[str, ActionData]]) -> dict[str, dict[str, ActionData]]:
    """action→direction 层级时，转置为 direction→action。"""
    out: dict[str, dict[str, ActionData]] = {}
    for action, col in matrix.items():
        for direction, ad in col.items():
            out.setdefault(direction, {})[action] = ad
    return out


def scan_root(root: Path, tpl: Template, char_type_of=None, max_depth: int = 6) -> ScanResult:
    """扫描入口：支持多级目录，递归找到任意深度的部件文件夹。

    - 拖入部件文件夹：单部件（root 记为父目录）。
    - 拖入角色文件夹（如 拓跋影(双刀)）：递归一层找到其下部件。
    - 拖入根目录（如 新ID）：递归找到 角色/部件 全部。
    - 拖入套装父文件夹（如 …_部件 / 新ID\天命女(琴)）：跨 ID 部件合并为一个套装组（M23）。
    - 拖入 TexturePacker 平铺图集目录（M40）：直接走 scan_atlas_root 秒级解析。

    关键：scan_part 一律用「真实完整路径」调用，绝不用 root/部件名 重新拼接，
    避免把 角色/部件 错拼成 根/部件（导致后台解码时文件不存在）。
    """
    root = Path(root)
    from .atlas import is_atlas_root
    if is_atlas_root(root):
        return scan_atlas_root(root, tpl, char_type_of)
    # 情况1：拖入的本身就是部件文件夹
    single = scan_part(root, tpl, char_type_of)
    if single is not None:
        result = ScanResult(root=root.parent, parts=[single])
        result.groups = _group_parts(result.parts, tpl, char_type_of)
        # 拖入的本身是特效 / 翅膀 → 也进全局库（M26 / M28）
        result.fx_library = [p for p in result.parts if p.is_flat]
        result.wing_library = [p for p in result.parts if p.part == "wings"]
        return result

    # 情况2：父级 / 多级目录 → 递归收集部件单元（散件 / 套装）
    result = ScanResult(root=root)
    if not root.is_dir():
        return result
    outfit_by_parent: dict[Path, list[PartData]] = {}
    for parent, folders in _find_part_units(root, tpl, max_depth):
        for pf in folders:
            pd = scan_part(pf, tpl, char_type_of)
            if pd is not None:
                result.parts.append(pd)
                if parent is not None:
                    outfit_by_parent.setdefault(parent, []).append(pd)
            else:
                result.ignored.append(pf.name)
    result.groups = _group_parts(result.parts, tpl, char_type_of, outfit_by_parent)
    # 全局可穿戴库（M26 特效 / M28 翅膀）：扫到的所有 flat 特效与 wings 部件，
    # 无论物理位置。套装目录内的照常被自动并入套装组，同时也进库供其他套装穿戴。
    result.fx_library = [p for p in result.parts if p.is_flat]
    result.wing_library = [p for p in result.parts if p.part == "wings"]
    return result


def _find_part_units(root: Path, tpl: Template, max_depth: int) -> list[tuple[Path | None, list[Path]]]:
    """BFS 收集部件单元：返回 (套装父文件夹 | None, 部件文件夹列表)。

    - 叶子部件文件夹：收集，且**不再下钻**（其下是 方向/动作，不是部件）。
    - 非叶子目录（角色名/分类文件夹/ID壳）：继续向下递归，直到 max_depth。
    - 套装判定（M23）：某文件夹直接子项里的叶子部件 ≥2 个、跨 ≥2 个资源 ID、
      总数 ≤ tpl.outfit_merge_max → 这些部件归属一个套装单元（parent = 该文件夹）；
      超阈值（如 角色输出图 221 件）→ 降级为散件（parent=None，按 ID 分组）。
    - 特效层（M25）：同文件夹下的扁平特效文件夹并入套装单元（part=None →
      layer_rank 最大 → 渲染置顶）；无套装（散件/超阈值）时特效维持独立散件。
    """
    units: list[tuple[Path | None, list[Path]]] = []
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        d, depth = stack.pop()
        if depth >= max_depth:
            continue
        try:
            children = sorted(d.iterdir(), key=lambda p: p.name)
        except (PermissionError, OSError):
            continue
        leaves: list[Path] = []
        flats: list[Path] = []
        for c in children:
            if not c.is_dir():
                continue
            if _is_leaf_part_folder(c, tpl):
                leaves.append(c)                # 叶子部件文件夹：收集，不继续下钻
            elif _is_flat_folder(c, tpl):
                flats.append(c)                 # 特效扁平资源：候选套装置顶层
            else:
                stack.append((c, depth + 1))    # 角色/分类/ID壳文件夹：继续递归
        if leaves:
            ids = set()
            cats = set()
            for c in leaves:
                parsed = tpl.parse_folder_name(c.name)
                if parsed:
                    ids.add(parsed[0])
                    cats.add(tpl.classify(parsed[0], [parsed[1]]))
            # 套装判定：≥2 部件、跨 ≥2 ID、≤阈值（含特效层）、全部同一资源类别（如全主角）。
            # 「同类别」排除混放堆（翅膀+坐骑+主角…不同角色的部件扔一个文件夹），
            # 也排除大库（角色输出图 跨 190+ ID 混多类别）；名字解析失败的部件不参与判定。
            # M28：单一部位的文件夹不是套装（如「翅膀库」里全是 wings、「影子库」
            # 里全是 shadow）——它们是通用素材库，应各自按 ID 独立成组，否则会被
            # 硬拼成一个把所有翅膀叠一起的假套装。真套装必然含 ≥2 种部位
            #（body/hair/weapon/shadow…）。纯 ID 文件夹（part=None）不参与部位判定。
            part_types = {p[1] for p in (tpl.parse_folder_name(c.name) for c in leaves)
                          if p and p[1]}
            has_level = any((tpl.parse_folder_name_ex(c.name) or (None, None, ""))[2]
                            for c in leaves)
            if (len(leaves) >= 2 and len(ids) >= 2
                    and not has_level
                    and len(leaves) + len(flats) <= tpl.outfit_merge_max
                    and len(cats) == 1 and "" not in cats
                    and len(part_types) >= 2):
                units.append((d, leaves + flats))   # 套装单元 + 特效置顶层
            else:
                units.append((None, leaves))    # 散件：维持按 ID 分组
                for f in flats:
                    units.append((None, [f]))   # 特效未并入套装 → 独立散件
        else:
            for f in flats:
                units.append((None, [f]))       # 无套装部件：特效独立散件
    return units


def _group_parts(parts: list[PartData], tpl: Template, char_type_of=None,
                 outfit_by_parent: dict[Path, list[PartData]] | None = None) -> list[IdGroup]:
    """分组：套装单元优先（M23），worldboss 变体独立成组（M36.1），其余按 res_id 分组。

    变体组（M36.1）：worldboss 不并入同 ID 组当子项，而是各自成为左栏主项
    （组头 `{id}_世界BOSS · 中文名`），查漏按 worldboss 规则独立进行。
    """
    outfit_members = {id(pd) for members in (outfit_by_parent or {}).values() for pd in members}
    by_id: dict[tuple[str, str], list[PartData]] = {}
    wb_singles: list[PartData] = []
    for p in parts:
        if id(p) in outfit_members:
            continue    # 套装组部件不重复进 ID 组
        if p.part == "worldboss":
            wb_singles.append(p)    # M36.1：变体独立成组，不进同 ID 组
            continue
        level = getattr(p, "level", "")
        by_id.setdefault((p.res_id, level), []).append(p)

    groups: list[IdGroup] = []
    dropped: set[int] = set()
    for (res_id, level), members in by_id.items():
        # M53：同 ID 下按等级拆成独立组（基础装 / lv1 / lv2 / lv3）；整装层
        # （如 `501121001_lv1`，part=None）与同等级的分件（`..._body_lv1` 等）同时存在时，
        # 分件叠层已经能还原整装画面（实测逐像素一致），丢弃整装层避免重复叠加。
        if level:
            partful = [p for p in members if p.part is not None]
            if partful:
                dropped.update(id(p) for p in members if p.part is None)
                members = partful
        # 组内排序：layer_order 越靠前（越底层）排越前
        members.sort(key=lambda p: tpl.layer_rank(p.part))
        member_parts = [p.part for p in members]
        raw_type = char_type_of(res_id) if char_type_of else None
        if raw_type:
            char_type = tpl.resolve_char_type(raw_type)
        else:
            # 匹配表未标注类型 → 按模板分类规则推断（与 scan_part 一致）
            char_type = tpl.infer_char_type(res_id, member_parts) or tpl.default_character_type
        grp = IdGroup(res_id=res_id, parts=members, character_type=char_type, level=level)
        grp.key = f"{res_id}_{level}" if level else res_id
        # 资源分类标注（左栏 chips 过滤用）：部件特征优先于 ID 前缀
        grp.category = tpl.classify(res_id, member_parts)
        _finalize_group(grp, tpl)
        groups.append(grp)
    if dropped:
        parts[:] = [p for p in parts if id(p) not in dropped]

    for parent, members in (outfit_by_parent or {}).items():
        groups.append(_build_outfit_group(parent, members, tpl))

    for p in wb_singles:
        grp = IdGroup(res_id=p.res_id, parts=[p])
        raw_type = char_type_of(p.res_id) if char_type_of else None
        grp.character_type = (tpl.resolve_char_type(raw_type) if raw_type
                              else (tpl.infer_char_type(p.res_id, [p.part])
                                    or tpl.default_character_type))
        grp.key = str(p.folder)
        grp.is_variant = True
        grp.display_name = f"{p.res_id}_世界BOSS"
        grp.category = tpl.classify(p.res_id, [p.part])
        _finalize_group(grp, tpl)
        groups.append(grp)

    groups.sort(key=lambda g: g.display_name or g.key)
    return groups


def _build_outfit_group(parent: Path, members: list[PartData], tpl: Template) -> IdGroup:
    """套装组（M23）：同一父文件夹下的跨 ID 部件。

    - res_id / character_type 取 body 部件（缺 body 取首个非 shadow/fills 部件）
    - key = 父文件夹完整路径（保证唯一）；display_name = 文件夹名去 `_部件` 后缀
    - 查漏 / 配套校验 / fills 警告与 ID 组共用 _finalize_group（并集规则）
    """
    members.sort(key=lambda p: tpl.layer_rank(p.part))
    primary = (next((p for p in members if p.part == "body"), None)
               or next((p for p in members if p.part not in ("shadow", "fills", None)), None)
               or (members[0] if members else None))
    grp = IdGroup(
        res_id=primary.res_id if primary else "",
        parts=members,
        character_type=primary.character_type if primary else tpl.default_character_type,
    )
    grp.key = str(parent)
    grp.is_outfit = True
    name = parent.name
    grp.display_name = name[:-len("_部件")] if name.endswith("_部件") else name
    grp.category = tpl.classify(grp.res_id, [p.part for p in members])
    _finalize_group(grp, tpl)
    return grp


def _finalize_group(grp: IdGroup, tpl: Template) -> None:
    """组级查漏 / 配套校验 / fills 警告（ID 组与套装组共用，并集规则）。"""
    members = grp.parts
    # 扁平资源组（特效类）：无方向/动作约定，跳过全部查漏，仅保留帧号断档检测
    grp.is_flat = bool(members) and all(p.is_flat for p in members)
    if grp.is_flat:
        grp.effective_type = "flat"
        return
    # M53：进阶/等级组（lv1/lv2/lv3）只按自身拥有的动作播放，不套主角查漏基准
    if getattr(grp, "level", ""):
        grp.effective_type = "level"
        grp.missing_directions = []
        grp.unexpected_directions = []
        grp.missing_actions = {}
        grp.extra_actions = {}
        grp.missing_fills = []
        grp.fills_warning_directions = []
        grp.fills_warning_actions = {}
        grp.pairing_issues = []
        return
    # M36：worldboss 是独立变体（不是 shadow 那类叠层配套件），不参与组级并集/
    # 查漏/类型判定——否则其 SE 动作会掩盖主体的组级查漏、纯 ID 组会被误报异常。
    # 组内只有 worldboss（该 ID 无主体）时，才以 worldboss 为查漏主体。
    core_members = [p for p in members if p.part != "worldboss"]
    members_eff = core_members or members
    # 组级方向/动作缺漏：以「查漏主体部件并集拥有」为参照，对照类型×方向基准
    owned_dirs: set[str] = set()
    owned_per_dir: dict[str, set[str]] = {}
    for p in members_eff:
        for d, col in p.matrix.items():
            owned_dirs.add(d)
            owned_per_dir.setdefault(d, set()).update(col.keys())
    grp.missing_directions = [d for d in tpl.directions if d not in owned_dirs]
    # 判定组级查漏类型：排除 shadow/fills/worldboss（配套部件与独立变体，不参与类型判定）
    # 非 shadow/fills 部件全 wings → wings；全 ride_* → mount；全 worldboss → worldboss；
    # 否则用 char_type，但若 char_type=default 且组内无任何战斗/坐骑动作 → NPC 兜底。
    type_parts = [p.part for p in members_eff if p.part not in ("shadow", "fills", None)]
    if type_parts and all(pt == "wings" for pt in type_parts):
        group_type = "wings"
    elif type_parts and all(pt in ("ride_front", "ride_back") for pt in type_parts):
        group_type = "mount"
    elif type_parts and all(pt == "worldboss" for pt in type_parts):
        group_type = "worldboss"
    else:
        group_type = grp.character_type
        if grp.character_type == tpl.default_character_type:
            owned_all: set[str] = set()
            for acts in owned_per_dir.values():
                owned_all |= acts
            combat = {"attack", "skill", "hurt", "block", "dead"}
            ride = {"ride_idle", "ride_run"}
            if not (owned_all & combat) and not (owned_all & ride):
                group_type = "npc"
    grp.effective_type = group_type
    # M36：worldboss 组——模板无期望动作、组内也没有的方向 → 不适用（灰显）非红缺失
    grp.unexpected_directions = []
    if group_type == "worldboss":
        expected_dirs = [d for d in tpl.directions if tpl.expected_actions("worldboss", d)]
        grp.missing_directions = [d for d in expected_dirs if d not in owned_dirs]
        grp.unexpected_directions = [d for d in tpl.directions
                                     if d not in expected_dirs and d not in owned_dirs]
    grp.missing_actions = {}
    for d in tpl.directions:
        if d in grp.missing_directions:
            continue
        expected = tpl.expected_actions(group_type, d)
        miss = [a for a in expected if a not in owned_per_dir.get(d, set())]
        if miss:
            grp.missing_actions[d] = miss
    # 组级多余动作：查漏主体各部件 extra_actions 的并集（worldboss 变体不计入）
    grp.extra_actions = {}
    extra_per_dir: dict[str, set[str]] = {}
    for p in members_eff:
        for d, acts in p.extra_actions.items():
            extra_per_dir.setdefault(d, set()).update(acts)
    for d, acts in extra_per_dir.items():
        grp.extra_actions[d] = sorted(acts)
    # 组级 fills 警告：组内存在主体部件，但整组无 fills → 缺 fills（警告级）
    # 特效层（flat）与 worldboss 变体不进基准（无 fills 惯例）。
    non_fill_parts = [p for p in members_eff
                      if p.part != "fills" and not p.is_flat and p.part != "worldboss"]
    fills_parts = [p for p in members if p.part == "fills"]
    if non_fill_parts and not fills_parts:
        nf_dirs: set[str] = set()
        for p in non_fill_parts:
            nf_dirs |= set(p.available_directions())
        grp.missing_fills = sorted(nf_dirs)
    # 有 fills 部件时，合并其自身警告级缺失到组级
    for p in fills_parts:
        grp.fills_warning_directions = sorted(set(grp.fills_warning_directions) | set(p.warning_directions))
        for d, acts in p.warning_actions.items():
            cur = set(grp.fills_warning_actions.get(d, []))
            cur.update(acts)
            grp.fills_warning_actions[d] = sorted(cur)
    if len(members) > 1:
        grp.pairing_issues = _check_pairing(members)


def _check_pairing(members: list[PartData]) -> list[str]:
    """同 ID 配套校验：主体部件拥有的 (方向,动作)，shadow 等底层部件是否也具备。

    特效层（flat）跳过：其虚拟方向/动作与套装部件无关，不进并集参照，
    否则会把全组误报成配套异常。
    """
    issues: list[str] = []
    # worldboss 变体（M36）不参与配套：它是独立渲染变体，不要求与主体动作对齐
    members = [p for p in members if not p.is_flat and p.part != "worldboss"]
    if len(members) < 2:
        return issues
    # 以组内所有部件的并集为参照
    union: set[tuple[str, str]] = set()
    for p in members:
        for d, col in p.matrix.items():
            for a in col:
                union.add((d, a))
    for p in members:
        own = {(d, a) for d, col in p.matrix.items() for a in col}
        missing = union - own
        if missing:
            label = p.part or p.name
            sample = sorted(missing)[:3]
            issues.append(
                f"{label} 缺 {len(missing)} 组配套: " +
                ", ".join(f"{d}/{a}" for d, a in sample) +
                (" …" if len(missing) > 3 else "")
            )
    return issues


def scan_atlas_root(root: Path, tpl: Template, char_type_of=None) -> ScanResult:
    """平铺图集目录专用扫描器（Cocos2d-x / local-role 等结构）。

    毫秒级极速扫描：仅依据文件名正则匹配聚合成 PartData，扫描阶段绝不解析任何 plist 文件。
    """
    root = Path(root)
    result = ScanResult(root=root)
    if not root.is_dir():
        return result

    from .atlas import parse_atlas_filename

    dir_actions_by_part: dict[tuple[str, str | None], dict[str, dict[str, Path]]] = {}
    flat_by_part: dict[tuple[str, str | None], list[Path]] = {}

    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        return result

    for entry in entries:
        if not entry.is_file() or entry.suffix.lower() != ".plist":
            continue
        parsed = parse_atlas_filename(entry.name)
        if parsed is None:
            continue
        res_id, part, direction, action, _ext = parsed
        key = (res_id, part)
        if direction is not None and action is not None:
            dir_actions_by_part.setdefault(key, {}).setdefault(direction, {})[action] = entry
        else:
            flat_by_part.setdefault(key, []).append(entry)

    # 1. 常规方向/动作部件
    for (res_id, part), dirs in dir_actions_by_part.items():
        folder_name = f"{res_id}_{part}" if part else res_id
        folder = root / folder_name

        matrix: dict[str, dict[str, ActionData]] = {}
        for d, acts in dirs.items():
            for a, plist_p in acts.items():
                matrix.setdefault(d, {})[a] = ActionData(plist_path=plist_p)

        raw_type = char_type_of(res_id) if char_type_of else None
        if raw_type:
            char_type = tpl.resolve_char_type(raw_type)
        else:
            char_type = tpl.infer_char_type(res_id, [part]) or tpl.default_character_type

        # fills 警告级特殊处理（对齐 scan_part）
        if part == "fills":
            warning_dirs = [d for d in tpl.directions if d not in matrix]
            warning_acts = {}
            for d in tpl.directions:
                if d in matrix:
                    act_names = set(matrix[d].keys())
                    expected = tpl.expected_actions(char_type, d)
                    miss = [a for a in expected if a not in act_names]
                    if miss:
                        warning_acts[d] = miss
            pd = PartData(
                folder=folder,
                res_id=res_id,
                part=part,
                matrix=matrix,
                character_type=char_type,
                effective_type=char_type,
                missing_directions=[],
                missing_actions={},
                extra_actions={},
                warning_directions=warning_dirs,
                warning_actions=warning_acts,
            )
            result.parts.append(pd)
            continue

        if part in ("shadow", "fills"):
            part_type = ""
        elif part == "wings":
            part_type = "wings"
        elif part in ("ride_front", "ride_back"):
            part_type = "mount"
        elif part == "worldboss":
            part_type = "worldboss"
        else:
            part_type = char_type
            if char_type == tpl.default_character_type:
                owned_actions: set[str] = set()
                for col in matrix.values():
                    owned_actions.update(col.keys())
                combat = {"attack", "skill", "hurt", "block", "dead"}
                ride = {"ride_idle", "ride_run"}
                if not (owned_actions & combat) and not (owned_actions & ride):
                    part_type = "npc" 

        missing_directions: list[str] = []
        unexpected_directions: list[str] = []
        if part_type == "worldboss":
            expected_dirs = [d for d in tpl.directions if tpl.expected_actions("worldboss", d)]
            missing_directions = [d for d in expected_dirs if d not in matrix]
            unexpected_directions = [d for d in tpl.directions if d not in expected_dirs and d not in matrix]
        else:
            missing_directions = [d for d in tpl.directions if d not in matrix]

        missing_actions: dict[str, list[str]] = {}
        extra_actions: dict[str, list[str]] = {}
        for d in tpl.directions:
            if d not in matrix:
                continue
            act_names = set(matrix[d].keys())
            expected = tpl.expected_actions(part_type, d)
            missing = [a for a in expected if a not in act_names]
            if missing:
                missing_actions[d] = missing
            extras = [a for a in act_names if a not in expected and a not in tpl.actions]
            if extras:
                extra_actions[d] = extras

        pd = PartData(
            folder=folder,
            res_id=res_id,
            part=part,
            matrix=matrix,
            character_type=char_type,
            effective_type=part_type,
            missing_directions=missing_directions,
            unexpected_directions=unexpected_directions,
            missing_actions=missing_actions,
            extra_actions=extra_actions,
        )
        result.parts.append(pd)

    # 2. 扁平特效部件
    for (res_id, part), plists in flat_by_part.items():
        folder_name = f"{res_id}_{part}" if part else res_id
        folder = root / folder_name
        matrix: dict[str, dict[str, ActionData]] = {}
        virtual_dir = "特效"
        for plist_p in plists:
            stem = plist_p.stem
            matrix.setdefault(virtual_dir, {})[stem] = ActionData(plist_path=plist_p)

        pd = PartData(
            folder=folder,
            res_id=res_id,
            part=part,
            matrix=matrix,
            character_type="",
            effective_type="",
            is_flat=True,
        )
        result.parts.append(pd)

    result.groups = _group_parts(result.parts, tpl, char_type_of)
    result.fx_library = [p for p in result.parts if p.is_flat]
    result.wing_library = [p for p in result.parts if p.part == "wings"]
    return result
