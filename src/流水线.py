"""流水线 — CLI 与 AstrBot 插件共用的渲染入口。

设计约束（决定这里放什么、不放什么）：

1. **单一入口**：`render_once()` 完成"数据 → 图片 + 警告"，参数显式传入，
   不读 argparse、不自己决定"今天要不要爬"这类**策略**（策略属于入口层）。
2. **不认识 AstrBot**：本模块不 import astrbot，也不知道插件/命令/会话。
3. **路径全部走 settings**：可被构造参数或 GK_* 环境变量覆盖，
   入口层想换数据位置不必改这里。

数据获取（爬取 / 合并 CSV / 新增预告）与"今天是否已爬过"的判断，
以独立函数形式导出，由 CLI 与插件各自按自己的节奏调用——
两边都用 `今天写过()` 判断新鲜度：CLI 每次跑就是一次，插件则由 `渲染服务`
对活动数据（CSV）与首页预告（`新增预告.json`）各判一次。

## 关于重依赖的延迟导入（重要）

本模块**故意不在顶层 import 会拖入 matplotlib 的子模块**（绘图_图表 / 绘图_主题 /
绘图_排版 / 字体）。原因：同步 `import matplotlib` 实测会让 AstrBot 事件循环
停顿 0.5s 以上（见 docs/插件化.md「起点」），而插件加载期是同步执行的。

顶层只保留"轻"依赖（config / 获取_prts / 汇总_活动 / 解析_* / 生成_提醒）；
matplotlib 相关一律在 `render_once()` 内部按需导入——而 render_once 由入口层放进
`asyncio.to_thread` 执行，导入开销落在工作线程，不阻塞事件循环。
代价是首次渲染多花约 1s（一次性），之后走 sys.modules 缓存。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .config import settings
from .获取_prts import 下载图片, 获取事件列表, 获取首页
from .汇总_活动 import 合并保存CSV, 合并商店, 去重排序, 身份冲突, 检查身份写回
from .解析_API活动 import API转活动列表
from .生成_提醒 import 开始偏移默认, 结束偏移默认, 生成提醒
from .筛选_活动 import preprocess_data
from .日志 import logger

_DEFAULT_TITLE = "近期活动一览"
无提醒文案 = "博士，罗德岛当前所有行动均在正常排期内，无需提醒。"
"""没有任何节点命中时的回落文案。

单独拿出来是为了让调用方判得出"这句话有没有信息量"——每日推送只在**真有事**时才附文字
（`渲染结果.有提醒`），否则每天固定发一句废话（docs「两次自我推翻」）。"""


@dataclass(frozen=True)
class 渲染结果:
    """render_once() 的产出：产物路径 + 可播报的提醒 + 今天的日差"""

    图片路径: Path
    提醒: str
    条目数: int
    变化: str = ""
    """今天的日差（`较 09-14：🆕 甲、乙｜🧹 清理 3`）；没有变化/首次记录时为空串。

    只在日志、`/方舟日程 状态`（日期）与 `/方舟日程 初始化` 的回显里用；**不进每日推送**（2026-09-15 定）。"""

    有提醒: bool = False
    更新提示: str = ""
    """`提醒` 是否言之有物（不是"无需提醒"那句回落）——推送据此决定要不要发文字。"""


# ============================ 数据获取（入口层按需调用）============================

def _记状态(数据目录, 现在字符串: str, 问题=(), *, 成功=True) -> None:
    """更新状态落盘（模块级显式传参；原为 更新数据 内的闭包）。"""
    from .更新状态 import 记录更新状态
    记录更新状态(数据目录, 现在字符串, 问题, 成功=成功)


def 更新数据(现在字符串: str, 回溯已结束: bool = False) -> "数据变化 | None":
    """爬取 + 解析 + 合并 + 保存活动数据（不含首页新增预告）

    返回**本次合并相对原有数据的变化**（`src/数据变化.py` 的 `数据变化`）——
    "今天和昨天比变了什么"就是由合并动作本身回答的，不需要事后对比两份数据。
    首页新增预告（凭证/时装/模组）不在活动数据里，由 更新增预告() 单独按天刷新。

    初始化（`回溯已结束=True`）＝全量扫描后**覆盖重建**：本次扫描结果直接替换旧数据，
    旧行与旧六列格式都不保留；重建不会跳过身份校验，网络/解析/校验失败时旧文件必须原样保留。
    日常刷新是增量合并，不删除本次没抓到的行。
    """

    if 回溯已结束:
        logger.info("初始化扫描：全量扫描后**覆盖重建**（旧数据与旧格式都不保留）")
    try:
        api原始 = 获取事件列表(settings.api_limit)
    except Exception:
        logger.exception("获取事件列表失败（网络可能断开了）")
        _记状态(settings.数据目录, 现在字符串, ('获取事件列表失败，请查看日志',), 成功=False)
        return None
    if not api原始:
        logger.warning("API 未返回数据")
        _记状态(settings.数据目录, 现在字符串, ('API 未返回数据',), 成功=False)
        return None

    try:
        活动列表 = API转活动列表(api原始, 现在字符串, 回溯已结束=回溯已结束)
    except Exception:
        logger.exception('活动解析失败，已保留原文件')
        _记状态(settings.数据目录, 现在字符串, ('活动解析失败，请查看日志',), 成功=False)
        return None
    问题 = list(getattr(活动列表, '更新问题', ()))
    if getattr(活动列表, '身份问题', ()):
        try:
            检查身份写回(活动列表)
        except 身份冲突 as exc:
            logger.error("活动数据未写回，已保留原文件：%s", exc)
            _记状态(settings.数据目录, 现在字符串, (*问题, str(exc)), 成功=False)
            return None
    活动列表 = 合并商店(活动列表)

    # 卡池数据
    try:
        from .解析_卡池 import 抓取卡池一览

        活动列表.extend(抓取卡池一览())
    except Exception:
        logger.exception("获取卡池数据失败")
        问题.append('卡池一览获取失败，保留已有卡池记录')

    # 常态事务（剿灭作战 / 保全派驻）：排期只写在 关卡一览/常态事务 一页上，
    # 不走 ask 与公告那条链路；每轮更新只读这一页
    try:
        from .解析_常态事务 import 抓取常态事务

        活动列表.extend(抓取常态事务(现在字符串))
    except Exception:
        logger.exception("获取常态事务失败")
        问题.append('常态事务获取失败，保留已有剿灭/保全记录')

    活动列表 = 去重排序(活动列表)
    from .隔离 import 隔离批次冲突
    活动列表 = 隔离批次冲突(活动列表)
    问题 = list(dict.fromkeys((*问题, *活动列表.更新问题)))

    if 活动列表 or (Path(settings.all_data_path).exists() and getattr(活动列表, '隔离来源', ())):
        from .数据保护 import 数据保护拦截

        try:
            差异 = 合并保存CSV(活动列表, settings.all_data_path, 现在字符串, 重建=回溯已结束)
        except (数据保护拦截, 身份冲突, OSError) as exc:
            logger.error("活动数据未写回，已保留原文件：%s", exc)
            _记状态(settings.数据目录, 现在字符串, (*问题, str(exc)), 成功=False)
            return None
        _记状态(settings.数据目录, 现在字符串, 问题)
        logger.info("数据更新完成，共 %d 条活动%s", len(活动列表), '（部分来源已隔离）' if 问题 else '')
        # 合并的差异直接写成"今天的日差"（同一天第二次合并不改写），供推送/状态页稍后读取
        from .数据变化 import 记下并取, 默认路径

        return 记下并取(默认路径(settings.数据目录), 差异, 现在字符串[:10])

    logger.warning("未获取到有效活动")
    _记状态(settings.数据目录, 现在字符串, (*问题, '本次没有可安全保存的活动条目'), 成功=False)
    return None


def _写新增预告(新增: dict, 现在字符串: str) -> None:
    Path(settings.new_items_path).write_text(
        json.dumps(新增, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _清理图标缓存(缓存目录: Path, 引用名们: set[str]) -> None:
    """删除不再被当前预告引用的孤儿图标"""
    删了 = 0
    for f in 缓存目录.iterdir():
        if f.is_file() and f.name not in 引用名们:
            f.unlink()
            删了 += 1
    if 删了:
        logger.debug("  清理孤儿图标 %d 个", 删了)


def 更新增预告(现在时间: datetime, 现在字符串: str) -> dict:
    """抓首页新增时装/模组/凭证，图标缓存到 数据/图片缓存/，写 新增预告.json"""
    from .获取_prts import 获取页面wikitext
    from .解析_首页 import 解析数据子页, 解析新增内容, 自算凭证, 预告键

    首页 = 获取首页()
    if 首页 is None:
        logger.warning("首页获取失败，沿用上次预告数据")
        return {}
    新增 = 解析新增内容(首页)
    取法 = "旧版"
    if not any(新增.values()):
        # 三栏整块缺席 = 旧版首页没了（PRTS 皮肤迁移删掉 /旧版 页之后的常态）：
        # 备用取法直读与新版共用的两个数据子页 + 凭证自算，输出结构与上面同构
        时装页 = 获取页面wikitext("首页/亮点干员/新增皮肤/数据")
        模组页 = 获取页面wikitext("首页/亮点干员/新增模组/数据")
        新增 = 解析数据子页(时装页 or "", 模组页 or "")
        新增["凭证"] = 自算凭证(现在时间)
        取法 = "备用"
    if not any(新增.values()):
        # 覆盖为带时间戳的空预告：底栏三区看到"这块为空"就不再画（不会长期挂着早已结束的上新）
        logger.warning("首页未解析到新增内容，预告清空")
        新增 = {键: [] for 键 in 预告键}
        新增["更新时间"] = 现在字符串
        新增["取法"] = 取法
        _写新增预告(新增, 现在字符串)
        return 新增
    if 取法 == "备用":
        # 提醒维护者：旧版 HTML 解析已经可以删了（删掉后备用取法升为主路径）
        logger.error("旧版首页三栏已失效，数据子页备用取法已顶上——旧解析方法可以删了")

    缓存目录 = Path(settings.icon_cache_dir)
    缓存目录.mkdir(parents=True, exist_ok=True)
    for 条目们 in 新增.values():
        for 条目 in 条目们:
            目标 = 缓存目录 / 条目["图标文件名"]
            if 下载图片(条目["图标"], 目标):
                条目["图标文件"] = 条目["图标文件名"]

    新增["更新时间"] = 现在字符串
    新增["取法"] = 取法
    _写新增预告(新增, 现在字符串)
    引用名们 = {t["图标文件名"] for ts in 新增.values() if isinstance(ts, list) for t in ts}
    _清理图标缓存(缓存目录, 引用名们)
    logger.debug(
        "新增预告: " + " / ".join(f"{键} {len(新增[键])}" for 键 in 预告键) + "，图标缓存于 %s",
        缓存目录,
    )
    return 新增


def 今天写过(路径: Path, 现在时间: datetime) -> bool:
    """文件存在且是今天写的 —— 用于"每天只做一次"的新鲜度检查

    现在时间 必须由调用方传入：作为长驻进程（AstrBot 插件）运行时，
    "今天"要按每次调用的实际时间算，不能是模块导入时刻。
    """
    return 路径.exists() and datetime.fromtimestamp(路径.stat().st_mtime).date() == 现在时间.date()


# ============================ 渲染 ============================

class 背景图缺失(RuntimeError):
    """渲染必需的背景图缺失：`bg_dir` 为空，且没有显式指定用哪张。

    内核抛**普通异常**而不是 `SystemExit`：后者不是 `Exception` 子类，
    会穿透 `asyncio.to_thread` 杀掉宿主（插件）的任务链，入口层的 `except Exception` 也拦不住。
    退出码由 CLI 入口翻译（见 `cli.py` 的 `__main__`）。
    """


def 挑选背景图(背景路径: str | Path | None = None, *,
               背景目录: str | Path | None = None,
               现在时间: datetime | None = None) -> str:
    """未指定背景时按日期顺序轮换（同一天同一张、换天切下一张）；目录为空抛 `背景图缺失`

    CLI 与插件共用的唯一实现（2026-11-05 收敛；此前 CLI 每次随机，同一天两次出图
    配色会跳变）。只认常见图片后缀、按文件名排序后以"自 1970-01-01 起的天数"取模轮换。
    `背景目录` 缺省读 settings.bg_dir（插件侧注入自己的数据目录约定）。
    """
    if 背景路径:
        return str(背景路径)
    目录 = Path(背景目录 or settings.bg_dir)
    后缀 = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
    候选 = sorted(p for p in 目录.glob("*") if p.is_file() and p.suffix.lower() in 后缀)
    if not 候选:
        raise 背景图缺失(f"背景图目录为空: {目录}")
    天数 = ((现在时间 or datetime.now()).date() - datetime(1970, 1, 1).date()).days
    return str(候选[天数 % len(候选)])


def 读取新增内容() -> dict:
    """读 数据/新增预告.json；缺失或损坏时按空预告处理（底栏上新区留空）"""
    路径 = Path(settings.new_items_path)
    if not 路径.exists():
        logger.warning("新增预告不存在，底栏上新区留空: %s", 路径)
        return {}
    try:
        return json.loads(路径.read_text(encoding="utf-8"))
    except Exception:
        logger.exception("新增预告解析失败，底栏上新区留空")
        return {}


def 筛选底栏分区(新增内容: dict, 底栏分区: tuple[str, ...] | None) -> dict:
    """只保留要展示的底栏分区：未选中的板块置空 → 底栏不画它。

    参数用 绘图_排版.区名表 里的名字（"凭证兑换" / "新增时装" / "新增模组"）；
    None = 三个都要，原样返回（默认路径行为不变）。
    置空（而不是删键）是为了让 `建分区()` 的"空板块"处理照旧生效。
    """
    if 底栏分区 is None:
        return 新增内容
    from .绘图_排版 import 新增键, 区名表

    保留 = {新增键[名] for 名 in 区名表 if 名 in 底栏分区}
    return {**新增内容, **{键: [] for 键 in 新增键.values() if 键 not in 保留}}


def 布置头像(分区: list[tuple[str, list[dict]]]) -> None:
    """底栏条目的头像补齐到 数据/图片缓存/（已存在的跳过），失败只记数不中断"""
    缓存目录 = Path(settings.icon_cache_dir)
    缓存目录.mkdir(parents=True, exist_ok=True)
    失败 = 0
    for _, 条目们 in 分区:
        for 条目 in 条目们:
            url, 文件名 = 条目.get("图标"), 条目.get("图标文件名")
            if not url or not 文件名:
                continue
            if not 下载图片(url, 缓存目录 / 文件名):
                失败 += 1
    if 失败:
        logger.warning("%d 个头像下载失败，渲染时会跳过", 失败)


def render_once(
    现在时间: datetime | None = None,
    强制刷新: bool = False,
    回溯已结束: bool = False,
    输出路径: str | Path | None = None,
    背景路径: str | Path | None = None,
    标题: str = _DEFAULT_TITLE,
    结束偏移们: tuple[int, ...] = 结束偏移默认,
    开始偏移们: tuple[int, ...] = 开始偏移默认,
    底栏分区: tuple[str, ...] | None = None,
    控制台打印提醒: bool = True,
) -> 渲染结果:
    """数据 → 图片 + 节点提醒。不碰 argparse，也不判断"今天要不要爬"。

    参数:
        现在时间      : 渲染基准时间；None 时取当前时间
        强制刷新      : True 时先重新爬取活动数据与首页新增预告
        回溯已结束    : 传给爬虫：True 时连更老的已结束活动的公告一起扫（初始化用）
        输出路径      : None 时用 settings.output_path
        背景路径      : None 时从 settings.bg_dir 随机取一张
        标题          : 图片主标题
        结束偏移们    : 距结束几天时提醒（空元组 = 这类不提醒）
        开始偏移们    : 距开始几天时提醒（空元组 = 这类不提醒）
        底栏分区      : 要展示的底栏分区（"凭证兑换"/"新增时装"/"新增模组"）；
                        None = 三个都展示（默认）。未选中的区不画。
        控制台打印提醒: 是否把提醒同时打到 stdout（CLI 用；插件应关掉）
    """
    现在时间 = 现在时间 or datetime.now()
    现在字符串 = 现在时间.strftime("%Y-%m-%d %H:%M:%S")
    输出 = Path(输出路径 or settings.output_path)

    # 重依赖按需导入：matplotlib 只在这里被拖进来，而 render_once 由入口层
    # 放进 asyncio.to_thread 执行，因此这 1s 左右的导入不会卡住事件循环。
    from .绘图_排版 import 建分区, 绘制甘特图, 新增键
    from .绘图_主题 import 建主题

    # 可选的数据刷新（策略由调用方决定，这里只执行）
    if 强制刷新:
        更新数据(现在字符串, 回溯已结束=回溯已结束)
        try:
            更新增预告(现在时间, 现在字符串)
        except Exception:
            logger.exception("新增预告获取失败")

    # 数据日差：由上面 `更新数据()` 里的合并动作产生并落盘（同一天第二次合并不改写）。
    # 这里只负责读出来随结果带走——CLI / 推送 / 状态页都用它。没跑过合并（数据本来就是今天的）
    # 或今天还没合并过，就是空串，调用方据此不附文字。
    变化 = ""
    try:
        from .数据变化 import 读, 默认路径

        记录 = 读(默认路径(settings.数据目录), 现在时间.strftime("%Y-%m-%d"))
        变化 = 记录.文本() if 记录 is not None else ""
    except Exception:
        logger.exception("读取数据日差失败（不影响出图）")

    # 按时间窗口过滤
    今天 = 现在时间.replace(hour=0, minute=0, second=0, microsecond=0)
    左边界 = 今天 - timedelta(days=settings.left_offset_days)
    右边界 = 今天 + timedelta(days=settings.right_offset_days - 今天.weekday())

    记录 = preprocess_data(
        all_data_path=settings.all_data_path,
        now=今天,
        left_border=左边界,
        right_border=右边界,
    )
    if not 记录:
        logger.warning("没有即将开始或进行中的活动，请更新数据源。")

    # 背景图 → 整套配色由这一张图推导
    背景 = 挑选背景图(背景路径, 现在时间=现在时间)
    主题 = 建主题(背景)

    # 底栏上新区（凭证/时装/模组）——按调用方的开关裁剪
    新增内容 = 筛选底栏分区(读取新增内容(), 底栏分区)
    分区 = 建分区(新增内容)
    try:
        布置头像(分区)
    except Exception:
        logger.exception("头像补下载失败，缺图标的条目按无图渲染")

    概况 = ""
    try:
        # 页眉"更新于"报**数据的**更新时刻（CSV 落盘时间），不是这次作图的时刻：
        # 同一天里出多少次图数据都是同一份，用户要看的是"数据新鲜不新鲜"
        数据文件 = Path(settings.all_data_path)
        数据时间 = (datetime.fromtimestamp(数据文件.stat().st_mtime)
                    if 数据文件.exists() else None)
        概况 = 绘制甘特图(
            输出, 分区, 记录, 主题, 左边界, 右边界, 背景, 现在时间,
            标题=标题, 数据时间=数据时间,
        )
        logger.info("图表已保存至 %s（%s）", 输出, 概况)
    except Exception:
        logger.exception("绘制图表失败")

    # 节点提醒（只在配置的天数节点上说话；同一天里渲染多少次都是同一份文案）
    from .更新状态 import 读取更新提示
    更新提示 = 读取更新提示(settings.数据目录)
    if not 记录:
        空数据提示 = '⚠ 当前没有可用活动记录，图中仅有底栏；不能据此判断没有活动。'
        更新提示 = '\n'.join(filter(None, (更新提示, 空数据提示)))
    节点命中 = False
    提醒 = ""
    try:
        提醒 = 生成提醒(记录, 现在时间=现在时间,
                        结束偏移们=结束偏移们, 开始偏移们=开始偏移们)
        节点命中 = bool(提醒)
        if not 提醒:
            提醒 = ('当前可用记录没有命中节点提醒；部分数据未更新，不能判断排期完整。'
                    if 更新提示 else 无提醒文案)
        if 控制台打印提醒:
            print("\n" + "=" * 54)
            print('\n'.join(filter(None, (更新提示, 提醒))))
            print("=" * 54)
        Path(settings.warning_path).write_text('\n'.join(filter(None, (更新提示, 提醒))), encoding="utf-8")
        logger.debug("今日提醒已保存至 %s", settings.warning_path)
    except Exception:
        logger.exception("生成提醒失败")

    return 渲染结果(
        图片路径=输出,
        提醒=提醒,
        条目数=len(记录),
        变化=变化,
        有提醒=节点命中,
        更新提示=更新提示,
    )
