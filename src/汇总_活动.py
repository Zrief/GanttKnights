"""汇总层 — 合并商店、去重排序、活动数据 CSV 增量存储

存储只有**一种格式**（身份CSV存储 的十二列身份格式）：旧六列文件不参与日常合并，
一律提示 `/方舟日程 初始化` 覆盖重建（2026-11-05 退役老式合并路径——它只在
"旧格式文件 + 纯卡池/长期的零身份批次"的退化周才可能触达，且从不迁移身份）。
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import 长期活动
from .日志 import logger
from .公告身份 import 公告条目批次
from .隔离 import 复制批次元数据, 来源被隔离


@dataclass(frozen=True)
class 合并差异:
    """这次合并相对 CSV 里**原有内容**的变化（都放显示名，给用户看）。

    为什么由合并来回答：**合并动作本身就天然知道**哪些键是新来的、哪些被覆盖改了、
    哪些因为过了清理线被删掉——不需要事后再拿两份数据对比（用户 2026-09-14 指出的）。

    ⚠️ 刻意没有"不再列出"：抓取可能受网络、可见API组与局部隔离影响，
    "这次没抓到"不证明来源撤回。不自动删除缺失条目；普通记录按来源结束
    过期清理，隔离来源记录保留，不把隔离误报为撤回。
    """

    新增: tuple[str, ...] = field(default_factory=tuple)
    改动: tuple[str, ...] = field(default_factory=tuple)
    过期清理: int = 0
    原有条数: int = 0

    @property
    def 有变化(self) -> bool:
        return bool(self.新增 or self.改动 or self.过期清理)

    @property
    def 首次(self) -> bool:
        """CSV 原本不存在 → 这不是"变化"，是"初次建立"（别报成几千条新增）"""
        return self.原有条数 == 0


# ---------- 商店合并 ----------

def 合并商店(活动列表: list[dict]) -> list[dict]:
    """合并同一父活动下的多条礼包为一条"""
    groups: dict[str, list[dict]] = {}
    for it in 活动列表:
        key = it.get("_parent", "")
        groups.setdefault(key, []).append(it)

    结果 = []
    for 父名, 组 in groups.items():
        礼包 = [i for i in 组 if i["类型"] == -1]
        其他 = [i for i in 组 if i["类型"] != -1]

        if len(礼包) >= 2 and not any(i.get('_运行时身份') for i in 礼包):
            最早 = min(礼包, key=lambda x: x["开始时间"])
            最晚 = max(礼包, key=lambda x: x["结束时间"])
            结果.append({
                "名称": f"{父名} 礼包" if 父名 else "礼包",
                "开始时间": 最早["开始时间"],
                "结束时间": 最晚["结束时间"],
                "类型": -1,
                "_parent": 父名,
                "_来源板块们": tuple(dict.fromkeys(i['_来源板块'] for i in 礼包 if i.get('_来源板块'))),
            })
            if any('待确认' in i.get('_身份状态', '') for i in 礼包):
                结果[-1]['_身份状态'] = '合并来源身份待确认'
            if any(i.get('_身份问题') for i in 礼包):
                结果[-1]['_身份问题'] = '礼包聚合含来源身份问题'
        else:
            结果.extend(礼包)
        结果.extend(其他)
    return 复制批次元数据(活动列表, 结果)


# ---------- 去重排序 ----------

def _提取干员(名称: str) -> str:
    """从卡池名称中提取 · 后面的干员名，用于卡池去重"""
    if " · " in 名称:
        return 名称.split(" · ", 1)[1]
    return ""


def _身份键(名称: str, 类型: int) -> str:
    """合并与去重共用的**身份**键：卡池用干员名，长期剥掉开头的玩法前缀，其余用原始名。

    长期条目的前缀（玩法名）在数据源里换过写法——公告简写、官方名、还有裸名无前缀
    （`长期活动.py` 的"两副面孔"）——拿原始名当键，改名前后的两行就互相覆盖不到，
    会在 CSV 里**永久并存**、越抓越多（2026-09-24 实测：`默祷圣祠`×2、`重启锚点`×2，
    bootstrap 也清不掉——它们 2027 年才结束，永远不过期）。前缀语义归 `长期活动`
    唯一定义管，这里只认"类型 99 的开头玩法段"，不另起一张表。
    `官方名「对象」`是现行写法（2026-10-29 定）；`【官方名】对象`、`「官方名」对象`
    是旧 CSV 的写法（前者是历史数据，后者是 10-29 当天的中间态）——三种都剥出
    裸对象名，新旧行同键、无缝换岗（全量重抓过一次后旧分支可以删）。

    卡池的干员名单**排序后再当键**：公告里的名单顺序与 卡池一览 不总一致
    （中坚甄选14 公告倒序紧凑分隔、一览正序空格分隔，2026-09-27 实测），
    逐字比较会把同一个池认成两条。排序只影响键，展示仍用原文。
    """
    if 类型 == 0:
        干员 = _提取干员(名称)
        if 干员:
            干员们 = [x.strip() for x in 干员.split(" / ")]
            return " / ".join(sorted(干员们))
    if 类型 == 长期活动.类型值:
        m = re.fullmatch(r"[^「」【】]+「([^「」]+)」", 名称)   # 官方名「对象」→ 对象
        if m:
            return m.group(1)
        for 开, 闭 in (("「", "」"), ("【", "】")):            # 「官方名」对象 / 【官方名】对象 → 对象
            if 名称.startswith(开) and 闭 in 名称:
                return 名称.split(闭, 1)[1]
    return 名称


class 身份冲突(ValueError):
    """身份或旧CSV键有歧义；必须在写盘前失败。"""


def 检查身份写回(活动列表: list[dict]) -> None:
    """批级身份争议的早期拦截（`更新数据` 在抓卡池之前调用，省一次白抓）。

    行级校验不在这里重复第三遍：认领层把争议行就地隔离（`批次隔离`），
    存储层 `_保存身份CSV` 对漏网行整批拒绝——"行有待确认 ⇒ 批次身份问题非空"
    由 `认领与生成` 的输出保证。"""
    if getattr(活动列表, '身份问题', ()):
        raise 身份冲突('本次公告认领存在争议：' + '；'.join(活动列表.身份问题))


def 去重排序(活动列表: list[dict]) -> list[dict]:
    """按身份键+时间去重，按开始时间排序"""
    seen = set()
    去重后 = []
    for a in 活动列表:
        # 登录/签到同样按身份与时间去重；窗口相同不足以证明是同一福利。
        if a.get('_身份状态') or a.get('_来源板块') or '_局部身份依据' in a:
            # 本次生成先保留：同来源重复也不能由去重掩盖身份碰撞。
            去重后.append(a)
            continue
        key = (_身份键(a["名称"], a["类型"]), a["开始时间"], a["结束时间"], a["类型"])
        if key not in seen:
            seen.add(key)
            去重后.append(a)
    去重后.sort(key=lambda e: e["开始时间"])
    return 复制批次元数据(活动列表, 去重后)


# ---------- 增量存储 ----------


def 合并保存CSV(
    新活动列表: list[dict],
    输出路径: str | Path,
    现在时间: str,
    允许大幅清理: bool = False,
    *,
    重建: bool = False,
) -> 合并差异:
    """增量保存：读已有数据 + 新数据覆盖 + 清理过期条目 + 写回；返回本次的**合并差异**

    `重建=True`（初始化 / `cli.py --bootstrap`）：**不读旧文件**，本次输入就是全部内容，
    旧行与旧六列格式一并被新格式覆盖——这就是"重新开始"的语义。
    日常刷新保持默认 `False`（增量合并、未抓到的不删除）。

    store 带"来源"列（条目出自哪个活动公告；卡池和 API 兜底条目为空）。
    来源非空说明该公告解析成功过，主流程据此知道"这组的公告读出过内容"。

    注意 现在时间 不只用于记录，它还推导清理线（`现在时间 - 过期保留天数`），
    因此传错时间会静默丢数据。写回前由 `数据保护.校验写回` 兜一道：
    若本次会把已有数据清空、或清理比例过高，则抛 `数据保护拦截` 且**不写盘**。
    确实需要大清理时显式传 `允许大幅清理=True`。
    """
    from .CSV事务 import CSV写事务
    from .CSV事务 import 身份存储冲突
    路径 = Path(输出路径).resolve()
    try:
        with CSV写事务(路径) as 原始内容:
            return _按格式保存CSV(新活动列表, 路径, 现在时间, 允许大幅清理, 原始内容,
                              重建=重建)
    except 身份存储冲突 as exc:
        raise 身份冲突(str(exc)) from exc


def _按格式保存CSV(新活动列表, 路径, 现在时间, 允许大幅清理, 原始内容, *, 重建=False):
    """身份格式是唯一存储格式：旧六列文件不参与合并，一律提示初始化覆盖重建。"""
    if not 重建 and 路径.exists():
        try:
            with 路径.open(newline='', encoding='utf-8-sig') as f:
                列名 = csv.DictReader(f).fieldnames or []
        except (UnicodeError, csv.Error) as exc:
            raise 身份冲突('CSV编码或解析失败') from exc
        if '身份' not in 列名 and '身份状态' not in 列名:
            raise 身份冲突('现有CSV为旧格式：日常刷新不会按名字自动迁移；请管理员发「/方舟日程 初始化」'
                        '（或 cli.py --bootstrap --force）按本次全量扫描结果覆盖重建为新格式')
    from .身份CSV存储 import _保存身份CSV, 身份存储冲突 as 身份CSV冲突
    try:
        差异 = _保存身份CSV(新活动列表, 路径, 现在时间,
                        允许大幅清理=允许大幅清理, legacy_key=_身份键, _原始字节=原始内容,
                        重建=重建)
    except 身份CSV冲突 as exc:
        raise 身份冲突(str(exc)) from exc
    return 合并差异(新增=差异.新增, 改动=差异.改动,
                  过期清理=差异.过期清理, 原有条数=差异.原有条数)
