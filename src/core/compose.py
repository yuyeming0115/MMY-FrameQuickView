"""叠层配方（M45 阶段 A-2）：回答「这个角色、这个方向×动作，要叠哪些层」。

这是什么
--------
输入：选中的资源（一个部件 PartData，或一个组 IdGroup）+ 方向 + 动作 + 穿搭选择
输出：LayerStack —— 从下到上每一层用哪些帧文件、哪些是特效层、特效偏移多少

拿到 LayerStack 后交给 core/render.py 的 SequenceRender 渲染，就得到一串合成好的画面。
预览、导出 GIF、命令行批量导出都走这两步，保证「看到什么就导出什么」。

从哪来的
--------
从 app.py 的 MainWindow 里原样搬过来（_layers_for_current、_display_parts、
穿戴时装/头发/武器/翅膀/特效那一组方法），**判断逻辑和顺序一行没改**，只是：
- 以前直接读界面状态（self.matrix.current()、self._group、self._dressed_xxx、QSettings），
  现在全部改成参数传进来：方向/动作直接传，穿搭打包成 LookConfig，全局资料打包成 ComposeContext
- 本文件不依赖 Qt，可以脱离界面单独使用
- MainWindow 里同名的方法还在，只是变成「收集界面状态 → 调这里」的一两行（测试不用改）

改动前后画面是否完全一致，用 scripts/golden_frames.py check 验证（逐像素比对）。

用法示例
--------
    ctx = ComposeContext(groups=result.groups, tpl=tpl, namemap=namemap,
                         fx_by_key={p.name: p for p in result.fx_library},
                         wing_by_key={p.name: p for p in result.wing_library})
    look = LookConfig(dressed_look={"weapon": "501031001"})   # 给这个角色穿上 501031001 武器
    stack = build_stack(group, "SE", "attack", look, ctx)
    job = SequenceRender(stack.layers, flat_mask=stack.flat_mask,
                         fx_offsets=stack.fx_offsets, canvas_align=True)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from .template import extract_weapon_tag

if TYPE_CHECKING:            # 只给编辑器/类型检查用，运行时不导入，避免循环引用
    from .namemap import NameMap
    from .scanner import IdGroup, PartData
    from .template import Template


# 跨 ID 穿戴的三个槽位（M38）：时装 / 头发 / 武器
LOOK_SLOTS = ("body", "hair", "weapon")

# 骑乘动作：导出/预览时自动叠上默认坐骑（旧版导出规范）
RIDE_ACTIONS = ("ride_idle", "ride_run")

# M55：坐骑相对主角的遮挡顺序随方向变化（美术按视角分层绘制）：
#   S / SE 及默认方向：ride_back 在下、ride_front 在上（模板 layer_order 原样）
#   N / NW：前后对调——ride_front 在下、ride_back 在上（看背影，坐骑后层挡住人物）
#   E：坐骑两层都在人物之下——ride_back → ride_front → body/hair/weapon…
MOUNT_SWAP_DIRECTIONS = ("N", "NW")
MOUNT_BELOW_CHAR_DIRECTIONS = ("E",)


# =====================================================================
# 输入输出的数据结构
# =====================================================================
@dataclass
class ComposeContext:
    """全局资料：加载一个资源目录后就确定了，和「当前选中谁」无关。"""
    groups: list = field(default_factory=list)          # 扫描出的全部组（形象组合 M37、穿戴库 M38 要在里面找）
    tpl: "Template | None" = None                       # 规则模板（layer_order 层序、look_types 类型词）
    namemap: "NameMap | None" = None                    # ID-中文名匹配表（形象配对、武器标签推断要用中文名）
    fx_by_key: dict = field(default_factory=dict)       # 全局特效库 {资源名: PartData}（M26）
    wing_by_key: dict = field(default_factory=dict)     # 全局翅膀库 {资源名: PartData}（M28）


@dataclass
class LookConfig:
    """一个角色的「穿搭快照」。以前这些值散在 MainWindow 的属性和 QSettings 里。

    dressed_look：时装/头发/武器槽位的「记住的选择」{槽位: 组 key}
        - 没有这个槽位的键  → 用户没选过 → 武器槽位走自动推断（M42，按名字里的「剑」「斧」）
        - 值为 ""           → 用户明确选了「无」（脱下），不再自动推断
        - 值为某个组 key    → 穿这个；如果这个组在当前目录里已经不存在，回退自动推断
    wing / fx：穿戴的翅膀 / 特效资源名，"" = 不穿
    mount：M54 坐骑选择——None = 没记住（默认坐骑，旧行为）；"" = 选「无」关闭；
        组 key = 指定坐骑（已失效则回退默认坐骑）。只在骑乘动作生效
    mount_offset：M54b 坐骑整组偏移（dx, dy）——由 app 按「主角组 × 坐骑组」查
        QSettings 后填入；叠加到坐骑全部层（含影子/ride_back/ride_front）
    hidden_parts：显示层里被关掉的部件 key（和 toggle_key() 的结果对应）
    fx_offset_of：查某个特效的手动微调偏移的函数，(资源名) → (dx, dy)
        用函数而不是字典：偏移存在 QSettings 里，用到哪个才读哪个，和原来的行为一致
    layer_scale_of：查某一层的缩放系数的函数，(层 key) → float（M48）
        默认 1.0 = 不缩放。轴心 = 该层原始画布中心，缩放后轴心原地不动。
        只对非特效层生效（特效层按层并集居中，没有画布语义）。
    """
    dressed_look: dict = field(default_factory=dict)
    wing: str = ""
    fx: str = ""
    mount: str | None = None
    mount_offset: tuple = (0, 0)
    hidden_parts: set = field(default_factory=set)
    fx_offset_of: Callable[[str], tuple] = lambda _key: (0, 0)
    layer_scale_of: Callable[[str], float] = lambda _key: 1.0


@dataclass
class LayerStack:
    """一个方向×动作的叠层配方（字段和 SequenceRender / DecodeWorker 的参数一一对应）。"""
    layers: list = field(default_factory=list)          # 每层的帧文件列表，下标 0 = 最底层
    flat_mask: list = field(default_factory=list)       # True = 特效层（按层自身范围居中）
    fx_offsets: dict = field(default_factory=dict)      # {层下标: (dx, dy)}：特效偏移 + M54b 坐骑整组偏移
    part_keys: list = field(default_factory=list)       # 每层的名字，和 layers 严格同序
    fx_layer_indices: set = field(default_factory=set)  # 可以 Ctrl+方向键微调的层（不含穿戴翅膀，M28）
    layer_scales: dict = field(default_factory=dict)    # M48：{层下标: 缩放系数}，只记 != 1.0 的非特效层
    scale_keys: list = field(default_factory=list)      # M48：每层的缩放 key（资源名），和 layers 严格同序
    mount_layer_indices: set = field(default_factory=set)  # M54b：坐骑组各层下标（整组同移）
    mount_offset_token: str = ""                        # M54b：偏移记忆 key（主角组key|坐骑组key）

    def as_tuple(self) -> tuple:
        """旧接口的返回格式 (layers, flat_mask, fx_offsets, part_keys)。

        ⚠ 刻意保持 4 元组：app.py / golden_frames.py / 多个测试都在解包它。
        缩放走 layer_scales 字段，不进这个元组。
        """
        return self.layers, self.flat_mask, self.fx_offsets, self.part_keys


# =====================================================================
# 组里有哪些部件
# =====================================================================
def render_parts(grp: "IdGroup") -> list:
    """M36：组视图参与叠层/渲染/统计的部件。

    worldboss 是独立变体（叠到本体上没有意义）→ 常规排除；
    组内只有 worldboss（该 ID 无主体）时退化为全部渲染，否则组视图无内容。
    """
    core = [p for p in grp.parts if p.part != "worldboss"]
    return core or list(grp.parts)


def look_split(grp: "IdGroup", ctx: ComposeContext) -> tuple | None:
    """M37：组的「形象前缀 + 类型词」（匹配表中文名去尾部类型词）；无命中返回 None。

    例：「天命·男〔剑〕时装」→ ("天命·男〔剑〕", "时装")
    """
    if ctx.namemap is None or ctx.tpl is None or not ctx.tpl.look_types:
        return None
    if grp.is_flat or grp.is_variant or not grp.parts:
        return None
    first = grp.parts[0]
    cn = ctx.namemap.lookup(first.name, grp.res_id)
    if not cn:
        return None
    return ctx.tpl.look_split(cn)


def display_parts(grp: "IdGroup", ctx: ComposeContext) -> list:
    """M37：组视图实际显示的部件 = 本组 + 同「形象」的其他 ID 组部件。

    形象配对：匹配表中文名去掉尾部类型词（模板 look_types）后前缀相同的
    其他组（如 天命·男〔剑〕时装/发/武器）→ 跨 ID 组合出整装预览；
    按 layer_order 排序（影子最底 → body → hair → weapon）。
    特效/世界BOSS变体/套装组不参与；无匹配表或前缀无命中时退化为本组部件。
    """
    core = render_parts(grp)
    split = look_split(grp, ctx)
    if split is None:
        return core
    look_key, _word = split
    out = list(core)
    for g in ctx.groups:
        if g is grp or g.is_outfit or g.is_variant or g.is_flat:
            continue
        s = look_split(g, ctx)
        if s is not None and s[0] == look_key:
            out.extend(render_parts(g))
    if len(out) == len(core):
        return core
    if ctx.tpl is not None:
        out.sort(key=lambda p: ctx.tpl.layer_rank(p.part))
    return out


def toggle_key(p: "PartData", parts: list) -> str:
    """显隐开关的 key：部件名；重名时追加 `·ID`（如两个 shadow → shadow·501031001）。

    M37：判重范围 = 组合后的显示部件列表（跨 ID 形象组合会把多个组的
    shadow/body 等重名部件放进同一面板）。
    """
    base = p.part or p.name
    same = [q for q in parts if (q.part or q.name) == base]
    return base if len(same) == 1 else f"{base}·{p.res_id}"


def is_modular_look(display: list) -> bool:
    """M44.2：显示的部件是不是「模块化角色」（拆成身体/头发/武器部件的主角类资源）。

    显示部件里只要有一个部位是 body / hair / weapon 就算。
    - 主角时装组、头发组、武器组、套装组 → True
    - 纯 ID 整包资源（怪物/NPC/伙伴，part=None）、翅膀、坐骑、特效、世界BOSS变体 → False
    只有 True 时才提供「穿戴时装/头发/武器」，也只有 True 时才把记忆的穿戴叠上去。
    """
    return any(p.part in LOOK_SLOTS for p in display)


# =====================================================================
# 跨 ID 穿戴：时装 / 头发 / 武器（M38、M42）
# =====================================================================
def group_by_key(key: str, ctx: ComposeContext):
    """按组 key 找组；key 为空或找不到返回 None。"""
    if not key:
        return None
    return next((g for g in ctx.groups if g.key == key), None)


def look_group_label(grp: "IdGroup", ctx: ComposeContext) -> str:
    """可穿戴形象组的下拉显示名：匹配表中文名优先，无则组名/ID。"""
    cn = None
    if ctx.namemap is not None and grp.parts:
        cn = ctx.namemap.lookup(grp.parts[0].name, grp.res_id)
    return cn or grp.display_name or grp.res_id


def look_library(slot: str, ctx: ComposeContext) -> list:
    """M38：可穿戴的形象组列表 [(组key, 显示名)]——拥有该部位的常规组。"""
    out: list = []
    for g in ctx.groups:
        if g.is_outfit or g.is_variant or g.is_flat:
            continue
        if not any(p.part == slot for p in g.parts):
            continue
        out.append((g.key, look_group_label(g, ctx)))
    return out


def auto_weapon_key(grp: "IdGroup", ctx: ComposeContext) -> str:
    """M42：按角色名中的武器标签（如「斧」「剑」）自动推断默认 0 阶武器组 key。

    仅作用于带模块化身体/头发部件（body/hair）的常规组，避免纯 ID 整包资源
    （怪物/NPC/伙伴）、独立翅膀、坐骑等误叠加主角武器。
    """
    if not ctx.groups or ctx.namemap is None:
        return ""
    if grp.is_outfit or grp.is_variant or grp.is_flat:
        return ""
    if any(p.part == "weapon" for p in grp.parts):
        return ""
    if not any(p.part in ("body", "hair") for p in grp.parts):
        return ""
    tag = extract_weapon_tag(look_group_label(grp, ctx))
    if not tag:
        return ""
    for w_key, w_label in look_library("weapon", ctx):
        if extract_weapon_tag(w_label) == tag:
            return w_key
    return ""


def resolve_dressed(slot: str, grp: "IdGroup", look: LookConfig, ctx: ComposeContext) -> str:
    """M38/M42：这个组在某个槽位实际生效的穿戴组 key（显式记忆优先，其次自动推断）。"""
    if slot in look.dressed_look:
        val = look.dressed_look[slot]
        # 显式脱下("") 或所选组在当前目录有效时严格遵循记忆；
        # 若记住的旧武器 key 在当前目录已失效，则回退默认推断（不写回配置）
        if val == "" or group_by_key(val, ctx) is not None:
            return val
    if slot == "weapon":
        return auto_weapon_key(grp, ctx)
    return ""


def dressed_look_parts(grp: "IdGroup", display: list, look: LookConfig, ctx: ComposeContext) -> list:
    """M38：组穿戴的时装/头发/武器组的全部渲染部件（叠层与空帧抽样共用）。

    显示部件（含形象组合）已有该部位 → 跳过该槽位，不重复叠加。
    """
    if grp is None:
        return []
    # M44.2：非模块化角色（如怪物）不叠任何穿戴——下拉已隐藏，用户无法脱下，
    # 万一 QSettings 里留着旧的穿戴记忆，也不能再把它叠上去
    if not is_modular_look(display):
        return []
    have = {p.part for p in display}
    out: list = []
    for slot in LOOK_SLOTS:
        if slot in have:
            continue
        g = group_by_key(resolve_dressed(slot, grp, look, ctx), ctx)
        if g is None:
            continue
        out.extend(render_parts(g))
    if out and ctx.tpl is not None:
        out.sort(key=lambda p: ctx.tpl.layer_rank(p.part))
    return out


def scalable_parts(grp: "IdGroup", look: LookConfig, ctx: ComposeContext) -> list:
    """M49：整组缩放 / 按层导出要覆盖的部件（返回 PartData 列表，按资源名去重）。

    范围 = 本组 + 跨ID形象组合（display_parts）+ 穿戴时装/头发/武器（dressed_look_parts）
    + 穿戴的翅膀（look.wing）。主角的不同 ID、坐骑的前后层与影子、伙伴怪物都在一起。

    两个刻意的取舍：
    - **不看 look.hidden_parts**：build_stack 会跳过被关停的层，但缩放是「资源本身的属性」，
      关停只是预览开关——关掉的影子也该跟着缩。
    - **排除特效层（is_flat）**：特效按层并集居中，没有画布语义，不参与缩放。

    与 build_stack 的差别：build_stack 只在某个 (方向,动作) 下取帧，这里不涉及方向动作，
    所以不需要「帧缺失时退回第一个可用组合」那套逻辑。
    """
    if grp is None:
        return []
    display = display_parts(grp, ctx)
    out = list(display) + dressed_look_parts(grp, display, look, ctx)
    wing = ctx.wing_by_key.get(look.wing) if look.wing else None
    if wing is not None and not any(q.name == wing.name for q in grp.parts):
        out.append(wing)
    seen: set = set()
    res: list = []
    for p in out:
        if p.is_flat or p.name in seen:
            continue
        seen.add(p.name)
        res.append(p)
    return res


def _dressed_look_entries(grp, display, direction, action, look, ctx) -> list:
    """M38：穿戴形象组部件的排序条目 `(排序键, 帧列表, 是否特效层, 层名, 缩放 key)`。

    ⚠ 是否特效层必须为 False（普通层语义）：这些部件与主体出自**同一张渲染
    画布**（如 875×875），按原始画布坐标叠加才与手上位置对齐。若走特效层
    语义（flat=True，按层自身并集框居中），武器会被强制挪到画布中心而脱手
    ——实测 2026-09-29（昆仑剑侠武器穿到天命时装，画布对齐开关均无法补救）。
    """
    out: list = []
    for p in dressed_look_parts(grp, display, look, ctx):
        ad = p.action_data(direction, action)
        if ad is None:
            ad = next((a for col in p.matrix.values() for a in col.values()), None)
        if ad is None or not ad.frames:
            continue
        rank = (0, ctx.tpl.layer_rank(p.part)) if ctx.tpl is not None else (0, 0)
        out.append((rank, ad.frames, False, p.name, p.name))
    return out


def _is_mount_group(g) -> bool:
    """M54：是否坐骑组——常规组（非特效/套装/变体）、含 ride_front / ride_back 部件。"""
    if g.is_flat or g.is_outfit or g.is_variant:
        return False
    return any(p.part in ("ride_front", "ride_back") for p in g.parts)


def default_mount_group(ctx: ComposeContext):
    """默认坐骑组：ctx.groups 里第一个坐骑组（按扫描顺序，当前数据为 50302301 开明兽）。

    坐骑组判定只看部件结构（含 ride_front / ride_back），不看 ID 前缀。
    """
    for g in ctx.groups:
        if _is_mount_group(g):
            return g
    return None


def mount_library(ctx: ComposeContext) -> list[tuple[str, str]]:
    """M54：可穿戴的坐骑组列表 [(组key, 显示名)]，供右栏「穿戴坐骑」下拉。"""
    return [(g.key, look_group_label(g, ctx)) for g in ctx.groups if _is_mount_group(g)]


def resolve_mount(grp: "IdGroup", look: LookConfig, ctx: ComposeContext):
    """M54：这个组骑乘时实际要叠的坐骑组；None = 不叠坐骑。

    look.mount 语义：
    - None（没记住）→ 默认坐骑（旧版行为）
    - ""（选「无」）→ 关闭坐骑
    - 组 key → 选中的坐骑（若该组在当前目录已不存在，回退默认坐骑）
    坐骑组自身不叠坐骑。
    """
    val = look.mount
    if val == "":
        return None
    mg = group_by_key(val, ctx) if val else None
    if mg is None or not _is_mount_group(mg):
        mg = default_mount_group(ctx)
    if mg is None or (grp is not None and mg.key == grp.key):
        return None
    return mg


def effective_mount_key(grp: "IdGroup", look: LookConfig, ctx: ComposeContext) -> str:
    """M54：UI 下拉显示用——这个组当前实际生效的坐骑组 key（无则 ""）。

    与 build_stack 同一口径：只有模块化角色（显示部件含 body/hair/weapon）才叠坐骑；
    坐骑组、纯 ID 整包资源、翅膀/特效等非模块化组始终返回 ""。
    """
    if grp is None or not is_modular_look(display_parts(grp, ctx)):
        return ""
    mg = resolve_mount(grp, look, ctx)
    return mg.key if mg is not None else ""


def _mount_layer_rank(part: str, direction: str, tpl) -> int | float:
    """M55：坐骑部件的方向化层序权重（只处理 ride_front / ride_back）。

    默认返回模板 layer_order 的 rank；按方向做相对调整：
    - N / NW：把 ride_front 与 ride_back 的模板层位对调（ride_front 垫到人物下、
      ride_back 盖到人物上）
    - E：两层都放到 body 之下（ride_back 占 body 前一位，ride_front 占 body 前 0.5）
    返回 float 允许插在相邻整数 rank 之间；其余部件仍用 Template.layer_rank。
    """
    if tpl is None:
        return 0
    if part not in ("ride_front", "ride_back"):
        return tpl.layer_rank(part)
    order = tpl.layer_order
    if "ride_front" not in order or "ride_back" not in order:
        return tpl.layer_rank(part)
    d = (direction or "").upper()
    if d in MOUNT_SWAP_DIRECTIONS:
        swapped = "ride_back" if part == "ride_front" else "ride_front"
        return order.index(swapped)
    if d in MOUNT_BELOW_CHAR_DIRECTIONS:
        if "body" in order:
            base = order.index("body") - 1
            return base if part == "ride_back" else base + 0.5
        return tpl.layer_rank(part)
    return tpl.layer_rank(part)


def _mount_entries(grp, display, direction, action, look, ctx, entries) -> tuple[list, str]:
    """M54：骑乘动作叠当前坐骑（默认 / 用户选择的，或选「无」关闭）。

    只在模块化角色（body/hair/weapon）且当前动作确实有角色帧时追加；
    坐骑自己的组（没有 body/hair/weapon）不会再叠坐骑。
    坐骑部件和角色一起按 layer_order 排序，但坐骑前后层相对人物的顺序随方向
    变化（M55：S/SE 默认、N/NW 对调 ride_back/ride_front、E 两层都压在人物下）。
    返回 (entries, 生效坐骑组 key)；没叠坐骑时 key 为空串。
    """
    if action not in RIDE_ACTIONS or ctx.tpl is None:
        return [], ""
    if not is_modular_look(display) or not any(e[1] for e in entries):
        return [], ""
    mg = resolve_mount(grp, look, ctx)
    if mg is None:
        return [], ""
    out: list = []
    tpl = ctx.tpl
    for p in render_parts(mg):
        ad = p.action_data(direction, action)
        if ad is None:
            ad = next((a for col in p.matrix.values() for a in col.values()), None)
        if ad is None or not ad.frames:
            continue
        if p.is_flat:
            rank = (1, len(tpl.layer_order))
        else:
            rank = (0, _mount_layer_rank(p.part, direction, tpl))
        out.append((rank, ad.frames, p.is_flat, p.name, p.name))
    return out, mg.key


# =====================================================================
# 全局穿戴：翅膀 / 特效（M26、M28）
# =====================================================================
def _append_dressed_part(stack: LayerStack, grp, dress_key: str, by_key: dict,
                         direction: str, action: str, look: LookConfig) -> int | None:
    """M26/M28：把「穿戴」的全局资源追加为顶层（原地修改 stack）。

    - dress_key 为空或找不到 → 不追加
    - 该资源若已在本组内（旧目录结构自动并入）→ 跳过，避免重复叠加
    - **取帧方式**：flat 资源（特效）取自身序列；常规资源（翅膀）按当前
      (方向,动作) 取帧，缺失时退回该资源的第一个可用组合
    - 仅 flat 资源（如特效）设置 flat_mask=True 并应用 fx_offsets 居中微调；
      常规穿戴资源（如翅膀）保持 flat_mask=False 按原始画布对齐
    - 偏移按**资源名**存取 → 同一资源调一次偏移，所有套装复用
    - 返回追加到的层下标（未追加返回 None），供调用方标记可微调的特效层
    """
    if not dress_key:
        return None
    p = by_key.get(dress_key)
    if p is None:
        return None
    if any(q.name == p.name for q in grp.parts):
        return None                      # 已在组内，不重复叠加
    if p.is_flat:
        ad = next((a for col in p.matrix.values() for a in col.values()), None)
    else:
        ad = p.action_data(direction, action)
        if ad is None:
            ad = next((a for col in p.matrix.values() for a in col.values()), None)
    if ad is None or not ad.frames:
        return None
    idx = len(stack.layers)
    stack.layers.append(ad.frames)
    stack.flat_mask.append(p.is_flat)
    stack.part_keys.append(p.name)
    stack.scale_keys.append(p.name)
    if p.is_flat:
        stack.fx_offsets[idx] = look.fx_offset_of(p.name)
    return idx


def _fill_layer_scales(stack: LayerStack, look: LookConfig) -> None:
    """M48：给各层填缩放系数（只记 != 1.0 的非特效层）。

    缩放 key 一律用**资源名（PartData.name，如 50302401_shadow）**，不用 part_keys
    里的 toggle_key（如 shadow / shadow·50302401）。原因：缩放是「资源本身的属性」，
    在组视图和单部件视图里都必须生效；而 toggle_key 只在组视图里有意义，
    单部件视图的 part_keys 是资源名——用 toggle_key 会导致「组视图里设了 70%，
    切到单部件视图就不生效」（反之亦然）。

    特效层不参与：它按层并集居中，没有画布语义。
    """
    for idx, key in enumerate(stack.scale_keys):
        if idx < len(stack.flat_mask) and stack.flat_mask[idx]:
            continue
        s = look.layer_scale_of(key)
        if s != 1.0:
            stack.layer_scales[idx] = s


# =====================================================================
# 总入口
# =====================================================================
def build_stack(target, direction: str, action: str,
                look: LookConfig, ctx: ComposeContext) -> LayerStack:
    """target 在 direction×action 下要叠哪些层。

    target：一个部件（PartData，左栏选中组里的某一项）或一个组（IdGroup）。
    调用方负责保证 direction、action 都不为空（原来的 _layers_for_current 也是先判断再进来）。
    """
    stack = LayerStack()

    # ---------------- 单部件视图 ----------------
    # 判断依据：组有 parts 属性，部件没有
    if not hasattr(target, "parts"):
        part = target
        ad = part.action_data(direction, action)
        if ad:
            stack.layers = [ad.frames]
            stack.flat_mask = [part.is_flat]
            stack.part_keys = [part.name]
            stack.scale_keys = [part.name]
            if part.is_flat:
                stack.fx_offsets = {0: look.fx_offset_of(part.name)}
        # M28：单部件视图下，特效自身就是可微调层
        stack.fx_layer_indices = {0} if part.is_flat else set()
        _fill_layer_scales(stack, look)
        return stack

    # ---------------- 组视图 ----------------
    grp = target
    # 显示部件（M37：含同形象跨 ID 组合）与穿戴形象组（M38/M42）
    # 统一按模板 layer_order 排序（全部影子最底 → body → hair → weapon → 组内特效），
    # 避免穿戴武器的影子盖在人物身体之上
    display = display_parts(grp, ctx)
    tpl = ctx.tpl
    entries: list = []
    for p in display:
        key = toggle_key(p, display)
        if key in look.hidden_parts:          # 显示层里被关掉的部件不叠
            continue
        ad = p.action_data(direction, action)
        if ad is None and p.is_flat:          # 特效没有方向/动作：任何组合都叠它自己的序列
            ad = next((a for col in p.matrix.values() for a in col.values()), None)
        if tpl is None:
            rank = (1 if p.is_flat else 0, 0)
        elif p.is_flat:
            rank = (1, len(tpl.layer_order))  # 组内特效排在所有普通部件之上
        else:
            rank = (0, tpl.layer_rank(p.part))
        entries.append((rank, ad.frames if ad else [], p.is_flat, key, p.name))
    entries.extend(_dressed_look_entries(grp, display, direction, action, look, ctx))
    mount_entries, mount_key = _mount_entries(grp, display, direction, action, look, ctx, entries)
    mount_names = {e[4] for e in mount_entries}       # 坐骑部件资源名，区分偏移归属
    entries.extend(mount_entries)
    entries.sort(key=lambda e: e[0])          # 稳定排序：同一排序键保持原先后顺序

    for idx, (_rank, frames, is_flat, key, scale_key) in enumerate(entries):
        stack.layers.append(frames)
        stack.flat_mask.append(is_flat)
        stack.part_keys.append(key)
        stack.scale_keys.append(scale_key)
        if is_flat:
            stack.fx_offsets[idx] = look.fx_offset_of(key)
        if scale_key in mount_names:          # M54b：坐骑整组偏移（含非 flat 层）
            mdx, mdy = look.mount_offset
            if mdx or mdy:
                udx, udy = stack.fx_offsets.get(idx, (0, 0))
                stack.fx_offsets[idx] = (udx + mdx, udy + mdy)
            stack.mount_layer_indices.add(idx)
    if mount_names and mount_key:
        stack.mount_offset_token = f"{grp.key}|{mount_key}"
    # M28：记录「真正的特效层」下标（组内 flat 部件）——穿戴的翅膀虽也是
    # flat 层，但按 (方向,动作) 取帧、对齐本就准确，不参与 Ctrl+方向键微调。
    # M54b：坐骑层即使 flat 也由坐骑偏移管，不当特效微调目标。
    stack.fx_layer_indices = {
        i for i, f in enumerate(stack.flat_mask) if f
    } - stack.mount_layer_indices
    # M28：先追加穿戴的翅膀（在角色之上）→ 再追加穿戴特效（置顶最上层）
    _append_dressed_part(stack, grp, look.wing, ctx.wing_by_key, direction, action, look)
    idx = _append_dressed_part(stack, grp, look.fx, ctx.fx_by_key, direction, action, look)
    if idx is not None:
        stack.fx_layer_indices.add(idx)       # 穿戴的特效可微调
    _fill_layer_scales(stack, look)           # M48：层缩放（part_keys 已全部定稿）
    return stack
