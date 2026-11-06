"""隔离纯函数验收，不联网、不修改生产数据。只钉仍在生产链路上的两个入口：
`旧行标识`（六列 canonical 哈希）与 `预检旧行映射`（候选/阻止分级——
`身份CSV存储` 据阻止身份拒绝隐式更新/新增）。"""
from copy import deepcopy
from hashlib import sha256
import json
import pytest


@pytest.fixture
def store(内核模块):
    return 内核模块('身份存储试验')


def row(name='甲', key=None, **changes):
    result = dict(名称=name, 开始时间='2026-11-01 12:00:00',
                  结束时间='2026-11-15 03:59:00', 类型=1, 子类型='', 来源='公告甲')
    if key is not None:
        result.update(_运行时身份=key, _身份状态='来源内可对应')
    result.update(changes)
    return result


def test_六列canonical哈希不含序号或runtime(store):
    a = row()
    b = dict(reversed(list(a.items())))
    b.update(类型='1', _运行时身份='任意', 身份='别的身份')
    payload = json.dumps([str(a[k]) for k in store.旧列], ensure_ascii=False, separators=(',', ':'))
    assert store.旧行标识(a) == sha256(payload.encode('utf-8')).hexdigest()
    assert store.旧行标识(a) == store.旧行标识(b)
    assert store.旧行标识(a) != store.旧行标识(row('乙'))


def test_同名同类型同来源同日期仍只是候选并列为阻止(store):
    report, = store.预检旧行映射([row()], [row(key='id-a')])
    assert report['状态'] == '待确认'
    assert report['候选身份'] == ('id-a',)
    assert report['阻止身份'] == ('id-a',)   # 生产据此拒绝隐式更新（身份CSV存储）
    assert isinstance(report['候选原因'], tuple)


def test_一旧总览对多新阶段全部列为阻止身份(store):
    old = row('总览', 结束时间='2026-11-30 00:00:00')
    new = [row('阶段甲', 'a', 结束时间='2026-11-10 00:00:00'),
           row('阶段乙', 'b', 开始时间='2026-11-12 00:00:00')]
    report, = store.预检旧行映射([old], new)
    assert report['阻止身份'] == ('a', 'b')


def test_重复payload同标识只报状态不消歧(store):
    reports = store.预检旧行映射([row(), row()], [])
    assert reports[0]['行标识'] == reports[1]['行标识']
    assert all(r['状态'] == '重复旧行标识' for r in reports)


def test_新输入问题直接拒绝(store):
    class Batch(list):
        身份问题 = ('认领争议',)
    for new, text in [([row()], '_运行时身份'),
                      ([row(key='a', _身份状态='阶段身份待确认')], '待确认'),
                      ([row(key='a'), row('另一个', 'a')], '新identity碰撞'),
                      (Batch(), '批次身份问题')]:
        with pytest.raises(store.身份存储冲突, match=text):
            store.预检旧行映射([], new)


def test_已身份旧行只看同key(store):
    old = [row(身份='a'), row('乙', 身份='b')]
    reports = store.预检旧行映射(old, [row('乙新', 'b')])
    assert [r['状态'] for r in reports] == ['已有身份未出现', '明确同key']


def test_低置信同parent同类型不阻止独立窗口新增(store):
    new = row('独立活动', 'a', 开始时间='2027-01-01 00:00:00',
              结束时间='2027-01-02 00:00:00')
    report, = store.预检旧行映射([row()], [new])
    assert report['状态'] == '低置信候选'
    assert report['候选身份'] == ('a',) and report['阻止身份'] == ()
    # parent 明确矛盾或不同类型连候选都不列。
    for other in [row(key='a', 来源='公告乙'), row(key='a', 类型=2)]:
        assert store.预检旧行映射([row()], [other])[0]['候选身份'] == ()


def test_无来源卡池长期legacy不迁移(store):
    old = [row('普通卡池', 类型=0, 来源=''), row('长期', 类型=99, 来源='')]
    new = [row('普通卡池', 'a', 类型=0, 来源='')]
    assert all(r['状态'] == 'legacy保留不迁移' for r in store.预检旧行映射(old, new))


def test_明确来源_parent同候选依据仍列为阻止(store):
    old = row(来源='显示来源甲', 来源_parent='公告稳定parent')
    new = row('改名', 'a', 来源='显示来源乙', 来源_parent='公告稳定parent')
    assert store.预检旧行映射([old], [new])[0]['阻止身份'] == ('a',)


def test_预检不修改输入(store):
    old, new = [row()], [row(key='a')]
    before = deepcopy((old, new))
    store.预检旧行映射(old, new)
    assert (old, new) == before
