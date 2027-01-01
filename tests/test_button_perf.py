"""The ordinary suite checks the diagnostic tools only. The browser measurements are opt-in."""
import shutil

import pytest

import button_perf as perf
from button_perf import NEW, STOP, report, stats
from freehand import conversation_branch

chrome_page = perf.chrome_page


def test_tree_probes_use_the_live_fold_and_conversation_controls(tmp_path, monkeypatch, chrome_binary):
    from contextlib import closing
    from browser_ui import click
    from test_web_e2e import CDPPage

    with closing(CDPPage(chrome_binary)) as page, perf.scenario(tmp_path / 'tree', monkeypatch, 3) as scene:
        for button in (perf.FOLD_PROJECT, perf.EXPAND_PROJECT, perf.PLUS, perf.PROJECT_PLUS):
            perf.prepare(page, button, *scene)
            assert not perf.ready_now(page, button)
            click(page, button.selector)
            page.wait_for(f'({perf.PROBE})(null, null, null, {perf.check(button.done)})')
        assert not page.exceptions


@pytest.mark.parametrize('vcs', ['git', 'hg'])
def test_mainline_probe_recognizes_the_live_menu(tmp_path, monkeypatch, chrome_page, vcs):
    if vcs == 'hg' and not shutil.which('hg'):
        pytest.skip('Mercurial not installed')
    root = tmp_path / vcs
    scene = perf.scenario(root, monkeypatch, 3) if vcs == 'git' else perf.server_scene(root, monkeypatch)
    with scene as setup:
        client = setup[0]
        if vcs == 'git':
            perf.prepare(chrome_page, perf.PICKER_TARGETS, *setup)
            assert not perf.measure(chrome_page, perf.PICKER_TARGETS)['error']
            sid, opening, pick = setup[1], perf.TARGETS, perf.PICK_TARGET
            prefs = {'target': 'feature/001'}
        else:
            share, = next(perf.mainline.hg_sizes(client))
            sid = perf.history(client.hub.cwd, 'Source')
            opening, pick = perf.HG_TARGETS, perf.HG_PICK
            prefs = {'hg': dict(path=str(share), branch='default', bookmark='stable')}
        controller = client.hub.controller(sid)
        conversation_branch.save_merge(controller.dir, prefs)
        perf.target_page(chrome_page, client, sid, pick)
        assert not perf.measure(chrome_page, opening, 40000)['error']
        assert not perf.select_target(chrome_page, pick, controller)['error']
        assert not chrome_page.exceptions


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
    assert '| 新建会话 | 1 / 5.0 / 5.0 / 5.0 | 1 / 5.0 / 5.0 / 5.0 | 0/1 | 0 | 同一终点 |' in text
    assert '| 停止生成 | 2 / 3.0 / 4.0 / 4.0 | 2 / 6.0 / 8.0 / 8.0 | 2/4 | 2 |' in text
    assert '同帧 1，未见独立反馈 1' in text
    assert '停止生成 第 3 轮：未达到完成状态' in text
    assert '停止生成 第 4 轮：未收到目标点击' in text


def test_first_failure_keeps_partial_timing_and_all_later_attempts(monkeypatch):
    from types import SimpleNamespace

    page = SimpleNamespace(call=lambda *_: None)
    buttons = [perf.TARGETS, perf.CLOSE, perf.replace(perf.TARGETS, name='再次打开'), perf.PICK_TARGET]
    samples = {b: [] for b in buttons}
    monkeypatch.setattr(perf, 'target_page', lambda *_: None)
    monkeypatch.setattr(perf, 'measure', lambda *_: dict(first=21, done=None, error='未达到完成状态'))
    perf.target_round(page, None, None, buttons, samples, None, perf.nullcontext())
    text = report(samples)
    assert '1 / 21.0 / 21.0 / 21.0 | 0 / — / — / — | 1/1' in text
    assert '1/1 | 1 |' in text and text.count('前置操作未完成') == 3


def test_burst_counts_pending_clicks_not_just_parity():
    from button_mainline import burst_result

    server = dict(received=10, active=0, peak=5)
    b = dict(clicks=[False]*10, sent=10, peak=10, errors=0, pending=0)
    text, ok = burst_result(b, server, True)
    assert not ok and 'fetch 10，峰值 10，服务收到 10，峰值 5' in text
    server.update(received=1, peak=1)
    b.update(sent=1, peak=1)
    assert burst_result(b, server, True)[1]
    assert not burst_result(b, server, False)[1]  # never opened despite the last click requesting an open
    closing = dict(b, clicks=[False, True]*5)
    assert burst_result(closing, server, False)[1]
    assert not burst_result(closing, server, True)[1]
    for changes in (dict(clicks=[]), dict(pending=1), dict(errors=1), dict(sent=11)):
        assert not burst_result({**b, **changes}, server, True)[1]


def test_share_check_records_even_validation_only_and_repeated_queries(tmp_path, monkeypatch):
    import button_mainline as m
    from types import SimpleNamespace

    source, dest, third = [tmp_path / name for name in ('source', 'stable', 'extra')]
    fourth = tmp_path / 'metadata-only'
    access = m.Access(source, [dest, third, fourth])
    monkeypatch.setattr(m.hgshares, 'verified', lambda *_: None)
    monkeypatch.setattr(m.hgflow, 'current', lambda path: m.subprocess.run(['hg', 'log'], cwd=path))
    monkeypatch.setattr(m.subprocess, 'run', lambda *args, **kw: None)

    def read(action, data):
        if data['picker'] == 'hg-mainline-bookmarks':
            (fourth / '.hg/sharedpath').exists()
            return {'refs': []}
        assert action == 'checkout-picker' and data['picker'] == 'targets' and 'summary' not in data
        for path in (source, dest, dest):
            m.hgflow.current(path)
        m.hgshares.verified(source, third, {})
        return {'result': True}

    bench = SimpleNamespace(get=read)
    with access.observe(monkeypatch, bench):
        assert bench.get('checkout-picker', dict(picker='targets'))['result']
        bench.get('checkout-picker', dict(picker='hg-mainline-bookmarks'))
        assert access.unrelated == [third] and access.bookmarks.touched == {fourth}
        # The same path outside the explicit bookmark request still counts as an unrelated visit.
        assert not (fourth / '.hg/sharedpath').exists()
    assert access.requests == 1 and access.unrelated == [third, fourth]
    text = access.describe()
    assert 'stable=0/2/2' in text and 'extra=1/0/0' in text and 'hg 共 3 次。失败' in text
    assert m.slopes([[0, 4], [20], [60]]) == '1→10：2.0，10→30：2.0 ms/Share'
    assert m.slopes([[1], [], [2]]) == '有效样本不足'


def test_invalid_screenshot_destination_is_not_a_click_failure(tmp_path, monkeypatch):
    occupied = tmp_path / 'occupied'
    occupied.touch()
    monkeypatch.setenv('FREEHAND_UI_SCREENSHOTS', str(occupied))
    monkeypatch.setenv('FREEHAND_BUTTON_GROUP', 'mainline')
    with pytest.raises(FileExistsError):
        perf.test_buttons(None, tmp_path, monkeypatch)
