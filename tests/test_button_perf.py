"""The ordinary suite checks report arithmetic only. The browser measurements are opt-in."""
from button_perf import NEW, STOP, report, stats


def test_nearest_rank_excludes_missing_but_keeps_zero():
    assert stats([None, *reversed(range(20))]) == '20 / 9.5 / 18.0 / 19.0'
    assert stats([None, 3]) == '1 / 3.0 / 3.0 / 3.0'
    assert stats([None]) == '0 / — / — / —'


def test_per_button_report_separates_same_frame_missed_feedback_and_incomplete_clicks():
    text = report({
        NEW: [dict(first=5, done=5, error=None)],
        STOP: [dict(first=4, done=4, error=None), dict(first=None, done=8, error=None),
               dict(first=2, done=None, error='未达到完成状态'), dict(first=None, done=None, error='未收到目标点击')],
    })
    assert '| 新建会话 | 1 / 5.0 / 5.0 / 5.0 | 1 / 5.0 / 5.0 / 5.0 | 0/1 | 同一终点 |' in text
    assert '| 停止生成 | 2 / 3.0 / 4.0 / 4.0 | 2 / 6.0 / 8.0 / 8.0 | 2/4 |' in text
    assert '同帧 1，未见独立反馈 1' in text
    assert '停止生成 第 3 轮：未达到完成状态' in text
    assert '停止生成 第 4 轮：未收到目标点击' in text
