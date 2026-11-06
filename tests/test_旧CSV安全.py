"""旧格式 CSV 的安全处置：不参与日常合并、字节不动、一句人话指路初始化。

（2026-11-05 起老式六列合并路径退役——它只在"旧格式文件 + 纯卡池/长期的零身份批次"
的退化周才可能触达，且从不迁移身份；此前钉旧合并语义的测试随之退役。）
"""
import pytest

from src import 汇总_活动 as store

NOW = '2026-11-01 12:00:00'


def _身份行(名='甲'):
    return dict(名称=名, 开始时间='2026-11-01 12:00:00', 结束时间='2026-11-22 03:59:00',
                类型=1, _parent='公告甲', _运行时身份=f'id-{名}', _身份状态='来源内可对应')


def test_旧六列文件拒绝日常合并并保留字节(tmp_path):
    path = tmp_path / 'old.csv'
    original = ('名称,开始时间,结束时间,类型,子类型,来源\r\n'
                '甲,2026-11-01 12:00:00,2026-11-22 03:59:00,1,,公告甲\r\n').encode('utf-8-sig')
    path.write_bytes(original)
    with pytest.raises(store.身份冲突, match='旧格式'):
        store.合并保存CSV([_身份行()], path, NOW)
    assert path.read_bytes() == original


def test_无表头杂物同样按旧格式拒绝(tmp_path):
    path = tmp_path / 'old.csv'
    path.write_text('原始内容', encoding='utf-8')
    with pytest.raises(store.身份冲突, match='旧格式'):
        store.合并保存CSV([_身份行()], path, NOW)
    assert path.read_text(encoding='utf-8') == '原始内容'


def test_重建不受旧格式拦截直接覆盖(tmp_path):
    """初始化（重建）跳过旧格式探测：全量扫描结果覆盖重建为新格式。"""
    path = tmp_path / 'old.csv'
    path.write_text('旧六列内容', encoding='utf-8')
    diff = store.合并保存CSV([_身份行('重建后')], path, NOW, 重建=True)
    assert diff.首次
    assert '身份' in path.read_text(encoding='utf-8-sig')
