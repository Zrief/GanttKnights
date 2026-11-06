"""双轨退役后的板块解析契约（2026-11-05）：`局部识别` 是唯一时间事实来源。

原文件是"局部识别不影响旧字段"的兼容门禁——旧轨（`_板块时间`/`时间段们`/`关卡各段`）
退役后门禁失去对象，这里改钉仍然成立的边界行为。
"""
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parent / 'fixtures' / '局部识别'


def test_无时间板块不产出且无精确证据不产条目(内核模块):
    module = 内核模块('解析_公告')
    纯说明 = ('==SideStory「新活动」==\n'
              '◆详细活动玩法介绍请参照官方自媒体相关内容\n')
    assert module.抽板块(纯说明, datetime(2026, 11, 1)) == []
    text = ('==SideStory「新活动」==\n'
            '活动关卡将分段开启：\n'
            '◆序章\n'
            '挑战时间：11月01日 12:00 - 11月22日 03:59\n'
            '开放关卡：【甲】')
    表 = module.抽板块(text, datetime(2026, 11, 1))
    assert len(表) == 1 and module.板块条目(表[0], '父') == []


def test_深层章节保留局部证据不越界(内核模块):
    module = 内核模块('解析_公告')
    text = chr(10).join([
        '', '==SideStory「样本」==', '活动时间：11月01日 12:00 - 11月29日 03:59',
        '===子说明===', '【商店甲】', '开放时间：11月01日 12:00 - 11月29日 03:59',
        '兑换说明：消耗代币兑换', '==另一活动==', '活动时间：12月01日 12:00 - 12月10日 03:59'])
    blocks = module.抽板块(text, datetime(2026, 11, 1))
    result = blocks[0].局部识别
    assert any(r.对象 == ('商店甲',) for r in result.局部记录)
    assert not any('12月01日' in e.文本 for r in result.局部记录 for e in r.证据)
    for r in result.局部记录:
        for e in r.证据:
            assert text.splitlines()[e.行 - 1] == e.文本


def test_手工板块构造无需识别字段(内核模块):
    module = 内核模块('解析_公告')
    b = module.板块('标题', ('2026-11-01 12:00:00', '2026-11-22 03:59:00'), 1, False)
    assert b.局部识别 is None
