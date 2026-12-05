"""常态事务解析 — 读 关卡一览/常态事务 页的 wikitext，得到剿灭作战与保全派驻的排期。

这两个玩法的排期不走 ask 与活动公告那条链路：SMW 查不到（`分类:剿灭`、`分类:保全`
是空的，剿灭轮换页是关卡页），保全派驻连公告都没有。排期只写在 `关卡一览/常态事务`
一页上，人工维护、没有结构化数据，只能解析 wikitext（日期写法不统一，取值要容错）。

页面只写每期的**结束时间**，条目这样定（剿灭、保全各自按自己的期表算，互不相接）：

- 还没结束的期里最早的一期是当期：开始不封口（`长期活动.开放开始`），画到它的结束时间；
- 之后的每一期（下一期会提前写在页面上）：从上一期的结束时刻画到自己的结束时刻，
  结束还没写的留占位（`长期活动.开放结束`）。

已经结束的期还挂在页面上时（"当期指针"挪动滞后 4 小时~70 天）不生成。
"""

from __future__ import annotations

import re
from datetime import datetime

from . import 长期活动
from .获取_prts import 获取页面wikitext
from .日志 import logger

常态事务页名 = "关卡一览/常态事务"

# 字段值取到 `|`、换行或模板结束符为止——最后一个字段后面可能直接贴着 `}}`
_委托_RE = re.compile(r"\|\s*委托(\d+)\s*=\s*([^|\n}]*)")
_轮换委托_RE = re.compile(r"\|\s*轮换委托(\d+)\s*=\s*(\d+)")
_轮换结束_RE = re.compile(r"\|\s*轮换委托(\d+)\s*结束时间\s*=\s*([^|\n}]*)")
_派驻周期名_RE = re.compile(r"\|\s*派驻周期名\s*=\s*([^|\n}]*)")
_派驻刷新_RE = re.compile(r"\|\s*派驻周期刷新时间\s*=\s*([^|\n}]*)")
_时刻_RE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?")


def _净(值: str) -> str:
    return re.sub(r"<!--.*?-->", "", 值).strip()


def _时刻(值: str) -> str | None:
    """字段里的时刻 → 'YYYY-MM-DD HH:MM:SS'；没写、或是占位日期（`2026-00-00 03:59:59`）→ None"""
    m = _时刻_RE.search(值)
    if not m:
        return None
    年, 月, 日, 时, 分, 秒 = m.groups()
    try:
        return datetime(int(年), int(月), int(日), int(时), int(分), int(秒 or 0)).strftime(
            "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _委托对象(值: str) -> str:
    """`区域 委托名` → 委托名；没有区域前缀就整段当名字"""
    段们 = 值.split(maxsplit=1)
    return 段们[1] if len(段们) == 2 else 值


def _成条(期们: list[tuple[str, str | None]], 现在: str) -> list[dict]:
    """一个玩法的期表 → 条目：还没结束的期里最早的一期从图左边画起，后面逐期相接"""
    未结束 = sorted((期 for 期 in 期们 if 期[1] is None or 期[1] > 现在),
                    key=lambda 期: (期[1] is None, 期[1] or ""))
    条目们 = []
    已出名: set[str] = set()
    上止 = 长期活动.开放开始
    for 名, 止 in 未结束:
        if 名 in 已出名 or (止 is not None and 止 <= 上止):
            continue        # 重名、结束时间不递增：页面写乱了，这一条宁可不出
        已出名.add(名)
        条目们.append({"名称": 名, "开始时间": 上止, "结束时间": 止 or 长期活动.开放结束,
                       "类型": 长期活动.类型值, "_parent": ""})
        if 止 is None:
            break           # 结束还没写的期后面接不上
        上止 = 止
    return 条目们


def 解析常态事务(wikitext: str, 现在: str) -> list[dict]:
    """页面 wikitext → 长期条目列表（纯函数；规则见模块 docstring，`现在` 用来剔除已结束的期）"""
    委托名们 = {int(m.group(1)): _净(m.group(2)) for m in _委托_RE.finditer(wikitext)}
    结束们 = {int(m.group(1)): _时刻(m.group(2)) for m in _轮换结束_RE.finditer(wikitext)}
    剿灭期们: list[tuple[str, str | None]] = []
    for m in _轮换委托_RE.finditer(wikitext):
        if 对象 := _委托对象(委托名们.get(int(m.group(2)), "")):
            剿灭期们.append((f"剿灭作战「{对象}」", 结束们.get(int(m.group(1)))))
    周期名 = next((_净(m.group(1)) for m in _派驻周期名_RE.finditer(wikitext)), "")
    保全期们 = [(f"保全派驻「{周期名}」",
                 next((_时刻(m.group(1)) for m in _派驻刷新_RE.finditer(wikitext)), None))
                ] if 周期名 else []
    return _成条(剿灭期们, 现在) + _成条(保全期们, 现在)


def 抓取常态事务(现在: str) -> list[dict]:
    """请求 关卡一览/常态事务 的 wikitext 并解析；读不到返回空表（库里已有的行照旧保留）"""
    wikitext = 获取页面wikitext(常态事务页名)
    if not wikitext:
        logger.warning("常态事务页读取失败")
        return []
    return 解析常态事务(wikitext, 现在)
