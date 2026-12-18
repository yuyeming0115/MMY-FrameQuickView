"""批量导出多个角色（M46 阶段 1）：一次导出一批角色的横条图 / 动画。

这个文件只做「循环」：
    对每个角色 → 用它的默认叠层 → 调用已有的 run_batch / run_dirs_strips → 把各角色的报告合成一份

真正「叠层 / 渲染 / 写文件」的代码一行没改，都在 compose / render / batch / export 里。
本文件不依赖 Qt；进度通过回调汇报、「要不要停」通过 should_stop 传进来（和 batch.py 一样）。

默认叠层 = compose.LookConfig() 的默认值：
    - 角色自己的部件 + 同形象跨 ID 组合带出的部件（M37）+ 影子
    - 武器没手动指定时按名字自动推断（M42，如「剑」「斧」）
    - 不带预览里手动关掉的显示层，不带手动穿戴的翅膀 / 特效
所以批量导出的每个角色都是「刚选中它时预览里看到的样子」，不受你正在调试的哪个角色影响。
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .. import compose
from . import ExportOptions, safe_name
from .batch import (BatchReport, dirs_path, item_path, plan_dirs_groups, run_batch,
                    run_dirs_strips, showcase_path)


@dataclass
class MultiTarget:
    """一个要导出的角色（左栏里的一个资源组）。"""
    key: str                                   # 组 key（左栏 GRP:xxx 去掉前缀）
    target: object                             # IdGroup（或单个 PartData）
    name: str                                  # 导出名，如「501521005_女侠客」（文件夹 / 文件名用）
    short: str = ""                            # 只用 ID 的短名，如「501521005」
    label: str = ""                            # 在清单 / 报告里显示的名字
    combos: list = field(default_factory=list)  # 能导出的 [(方向, 动作)]（按模板顺序）


def default_look() -> "compose.LookConfig":
    """默认叠层（见文件开头）。"""
    return compose.LookConfig()


# =====================================================================
# 命名
# =====================================================================
def resolved_names(targets: list[MultiTarget], short: bool = False) -> list[str]:
    """每个角色用在文件名里的名字；重名的自动加 _2、_3…（不同组可能有相同的 ID）。"""
    seen: dict[str, int] = {}
    out: list[str] = []
    for t in targets:
        base = safe_name((t.short or t.name) if short else t.name)
        n = seen.get(base, 0) + 1
        seen[base] = n
        out.append(base if n == 1 else f"{base}_{n}")
    return out


# =====================================================================
# 导出计划：每个角色拆成几个「调用单元」
# =====================================================================
def filter_combos(combos: list, dirs: set | None, actions: set | None) -> list:
    """只保留勾选的方向和动作（None / 空集 = 不限制）。"""
    return [(d, a) for d, a in combos
            if (not dirs or d in dirs) and (not actions or a in actions)]


def plan_units(mt: MultiTarget, opts: ExportOptions, scope: str,
               dirs: set | None = None, actions: set | None = None) -> list[tuple[str, list, int]]:
    """这个角色要做哪些「调用」：[(种类, items, 产出文件数)]。

    种类：
        "dirs"     各方向拼一张（横条图按方向排）：每个动作 1 张
        "showcase" 展示合集：每个方向 1 个文件（run_batch 的展示合集要求同一个方向）
        "each"     每个方向×动作各 1 个文件
    """
    items = filter_combos(mt.combos, dirs, actions)
    if not items:
        return []
    if opts.fmt == "strip" and opts.strip_mode == "dirs":
        return [("dirs", items, len(plan_dirs_groups(items)))]
    if scope == "showcase":
        order: list[str] = []
        by_dir: dict[str, list] = {}
        for d, a in items:
            if d not in by_dir:
                by_dir[d] = []
                order.append(d)
            by_dir[d].append((d, a))
        return [("showcase", by_dir[d], 1) for d in order]
    return [("each", items, len(items))]


def count_outputs(targets: list[MultiTarget], opts: ExportOptions, scope: str,
                  dirs: set | None = None, actions: set | None = None) -> int:
    """一共会导出多少个文件（弹窗里显示「预计 N 个」用）。"""
    return sum(n for t in targets for _k, _items, n in plan_units(t, opts, scope, dirs, actions))


def planned_outputs(targets: list[MultiTarget], opts: ExportOptions, scope: str, out_dir: Path,
                    dirs: set | None = None, actions: set | None = None, flat: bool = True,
                    short: bool = False) -> list[Path]:
    """会写出哪些文件 / 文件夹（导出前检查「已存在」用）。和 run_multi 用同一套路径函数。"""
    names = resolved_names(targets, short)
    paths: list[Path] = []
    for t, name in zip(targets, names):
        all_items = filter_combos(t.combos, dirs, actions)
        multi_dir = len({d for d, _ in all_items}) > 1
        for kind, items, _n in plan_units(t, opts, scope, dirs, actions):
            if kind == "dirs":
                paths += [dirs_path(out_dir, name, a, max(0, opts.dirs_frame) + 1, "png", flat)
                          for a, _ds in plan_dirs_groups(items)]
            elif kind == "showcase":
                paths.append(showcase_path(out_dir, name, items[0][0], opts.ext, opts.tag, flat, multi_dir))
            else:
                paths += [item_path(out_dir, name, d, a, opts.ext, opts.tag, flat, multi_dir) for d, a in items]
    return paths


# =====================================================================
# 批量执行
# =====================================================================
def run_multi(targets: list[MultiTarget], ctx: "compose.ComposeContext", opts: ExportOptions,
              out_dir: Path, *, scope: str = "all", dirs: set | None = None, actions: set | None = None,
              flat: bool = True, short: bool = False, skip_existing: bool = False,
              canvas_align: bool = True, labels: bool = False,
              look_for: Callable[[MultiTarget], "compose.LookConfig"] | None = None,
              progress: Callable[[int, int, str], None] | None = None,
              should_stop: Callable[[], bool] | None = None) -> BatchReport:
    """批量导出多个角色，返回合并后的一份报告（BatchReport，和单个角色的批量导出一样用法）。

    scope：          "all" 每个方向×动作各 1 个文件 / "showcase" 每个方向 1 个展示合集
                     （opts 是「各方向拼一张」时不看 scope，每个动作出 1 张）
    dirs / actions： 只导出勾选的方向 / 动作（None = 全部）
    flat：           True = 所有文件放在 out_dir 里、文件名带角色名；False = 每个角色一个文件夹
    short：          文件名只用 ID，不带中文名
    skip_existing：  已存在的文件直接跳过（中断后接着做）
    look_for：       给每个角色决定叠层；不传 = 默认叠层
    progress(已完成, 总数, 正在做什么)：「总数」是全部角色合起来的文件数
    取消：遇到 should_stop() 为 True 就在下一步开始前停下；已经写好的文件保留，不留半截文件。
    """
    out_dir = Path(out_dir)
    rep = BatchReport(folder=out_dir)
    names = resolved_names(targets, short)
    plans = [plan_units(t, opts, scope, dirs, actions) for t in targets]
    grand = sum(n for p in plans for _k, _i, n in p)
    done = 0

    def stopped() -> bool:
        return should_stop is not None and should_stop()

    for t, name, units in zip(targets, names, plans):
        if stopped():
            rep.cancelled = True
            return rep
        who = t.label or t.name
        if not units:
            rep.skipped.append((who, "没有可导出的方向×动作（被筛选掉了，或者资源里没有）"))
            continue
        all_items = filter_combos(t.combos, dirs, actions)
        multi_dir = len({d for d, _ in all_items}) > 1
        try:
            look = look_for(t) if look_for is not None else default_look()
        except Exception as e:                                   # 这个角色的叠层都拿不到：记下，继续下一个
            rep.failed.append((who, f"{type(e).__name__}: {e}"))
            done += sum(n for _k, _i, n in units)
            continue
        for kind, items, n in units:
            if stopped():
                rep.cancelled = True
                return rep

            def sub_progress(i: int, _total: int, label: str, _base=done, _who=who) -> None:
                if progress is not None:
                    progress(min(_base + i, grand), grand, f"{_who} · {label}")

            try:
                if kind == "dirs":
                    sub = run_dirs_strips(t.target, items, look, ctx, opts, out_dir, name,
                                          canvas_align=canvas_align, labels=labels, flat=flat,
                                          skip_existing=skip_existing,
                                          progress=sub_progress, should_stop=should_stop)
                else:
                    sub = run_batch(t.target, items, look, ctx, opts, out_dir, name,
                                    canvas_align=canvas_align, showcase=(kind == "showcase"),
                                    labels=labels, flat=flat, skip_existing=skip_existing,
                                    multi_dir=multi_dir,
                                    progress=sub_progress, should_stop=should_stop)
            except Exception as e:                               # 单个角色出错不拖累后面的
                rep.failed.append((who, f"{type(e).__name__}: {e}"))
                done += n
                continue
            rep.ok += [(f"{who} · {label}", path, info) for label, path, info in sub.ok]
            rep.skipped += [(f"{who} · {label}", why) for label, why in sub.skipped]
            rep.failed += [(f"{who} · {label}", why) for label, why in sub.failed]
            rep.notes += [(f"{who} · {label}", why) for label, why in sub.notes]
            done += n
            if sub.cancelled:
                rep.cancelled = True
                return rep
    if progress is not None:
        progress(grand, grand, "完成")
    return rep
