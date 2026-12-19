"""Interactive history maintenance: no real model requests, user homes, workspaces or credentials."""
import io
import json
from pathlib import Path
import time

from prompt_toolkit.output import DummyOutput
import pytest
from rich.console import Console

from freehand import control, export, server, session, ui
from freehand.commands import trim, trim_history as storage
from freehand.extensions import trim_model
from freehand.runtime.agent import Agent
from test_server import Client
from test_web_e2e import CDPPage


def record(d, kind, **data):
    with (d / 'log/journal.jsonl').open('ab') as stream:
        stream.write(storage.line_for(dict(kind=kind, **data)))


def history(tmp_path):
    root = tmp_path / 'project'
    root.mkdir(exist_ok=True)
    d = session.create(root, interactive=True, web=True)
    session.set_title(d, 'Trim test')
    (d / 'log/outputs').mkdir(parents=True, exist_ok=True)
    items, rows = [], []
    for n, days in enumerate([30, 20, 10, 3, 0]):
        ts = time.time() - days * 86400
        text = f'Question {n}'
        rows.append({'text': text, 'time': ts, 'items': len(items), 'commit': None})
        items.append({'role': 'user', 'content': text})
        record(d, 'user', text=text, images=1, ts=ts)
        export.store_image(d, b'\x89PNG\r\n\x1a\n' + bytes([n]))
        path = d / f'log/outputs/t{n:03}_c1.txt'
        path.write_text('$ cmd\nprivate tool output', encoding='utf-8')
        record(d, 'tool_call', tool='bash', args=json.dumps({'command': 'cmd'}))
        record(d, 'tool_result', tool='bash', output=str(path), exit_code=0)
        record(d, 'assistant', text=f'Reply {n}', ts=ts)
        items.append({'role': 'assistant', 'content': f'Reply {n}'})
    session._atomic_write_json(d / 'messages.json', rows)
    agent = Agent(d)
    agent.log_to_stderr = False
    agent.start()
    agent.items = items
    agent.save_transcript()
    agent.save_meta()
    return d


@pytest.fixture()
def answer(monkeypatch):
    response = {'reason': '最早任务已结束', 'remove': 2, 'outputs': True, 'images': True}
    monkeypatch.setattr(trim_model, 'analyze', lambda cfg, request: response)
    return response


@pytest.fixture()
def chat(tmp_path, isolated_home, answer):
    d = history(tmp_path)
    client = Client(tmp_path / 'project')
    controller = client.hub.controller(d.name)
    try:
        yield controller
    finally:
        client.close()


def send(c, text, plan=None):
    return trim.web(c, {'text': text, 'plan': plan})


def content(d):
    return {p.relative_to(d): p.read_bytes() for p in d.rglob('*') if p.is_file() and p.name != 'session.lock'}


def test_scope_and_no_confirmation_bypass(chat, answer):
    before = content(chat.dir)
    for text in ['/trim', '/trim 2', '/trim 7d', '/trim 早期已完成的任务', '/trim 确认裁剪', '/trim --force']:
        answer.update(remove=0, reason='任务仍在进行')
        assert '任务仍在进行' in send(chat, text)['text']
        assert 'done' not in send(chat, trim.CONFIRM)
    answer.update(remove=3)
    assert 'plan' not in send(chat, '/trim 3')
    assert 'plan' not in send(chat, '/trim 15d')
    answer.update(remove=2)
    first = send(chat, '/trim 15d')
    assert '保留最近 3 轮' in first['text'] and '预计释放' in first['text']
    second = send(chat, '/trim 2')
    assert 'done' not in send(chat, trim.CONFIRM, first['plan'])
    assert '已取消' in send(chat, trim.CANCEL, second['plan'])['text']
    assert 'done' not in send(chat, trim.CONFIRM, second['plan'])
    assert content(chat.dir) == before


def test_commit_preserves_transcript_references_forks_and_pictures(chat, tmp_path):
    c, d = chat, chat.dir
    other = session.create(tmp_path / 'project', interactive=True)
    (other / 'log').mkdir(exist_ok=True)
    shared = d / 'log/outputs/t000_c1.txt'
    record(other, 'tool_result', tool='bash', output=str(shared))
    external = tmp_path / 't098_c1.txt'
    external.write_bytes(b'original')
    c.agent.items.append({'role': 'user', 'content': str(d / 'images/0001.png')})
    c.agent.save_transcript()
    old = (d / 'transcript.json').read_bytes()
    archive = d / 'log/outputs/compaction-0002-test.json'
    archive.write_text('{}')
    before = content(other)
    assert len(control.history_index(d).turns) == 5
    plan = send(c, '/trim 2')
    assert '图片副本 1 个、工具输出 1 个' in plan['text']
    result = send(c, trim.CONFIRM, plan['plan'])
    assert result['done'] and '释放' in result['text']
    assert not send(c, trim.CONFIRM, plan['plan']).get('done')
    assert len(control.history_index(d).turns) == 3
    assert (d / 'transcript.json').read_bytes() == old and content(other) == before
    assert [r['items'] for r in c.messages()] == [4, 6, 8]
    assert external.read_bytes() == b'original' and shared.exists() and archive.exists()
    assert not (d / 'log/outputs/t001_c1.txt').exists()
    assert (d / 'images/0001.png').exists() and not (d / 'images/0002.png').exists()
    assert [e['pictures'] for e in control.history(d) if e['type'] == 'user'] == [
        ['0003.png'], ['0004.png'], ['0005.png']]
    assert control.history_index(d).question(d, 0)['pictures'] == ['0003.png']
    assert c.buffer[-1]['trimmed'] and c.buffer[-1]['total'] == 3
    assert not list(d.glob('.trim-*'))
    branch = c.branch(0)
    assert [e['text'] for e in control.history(branch) if e['type'] == 'user'] == ['Question 2']
    assert c.rewind(1, 'conversation')['text'] == 'Question 3'
    assert len(c.agent.items) == 6


def test_existing_rewind_queued_messages_and_file_selection(chat, answer):
    d = chat.dir
    answer.update(images=False, outputs=False)
    record(d, 'rewind', users=4)
    record(d, 'user', text='replacement', images=1)
    record(d, 'user', text='steering', images=1, queued=True)
    for _ in range(2):
        export.store_image(d, b'\x89PNG\r\n\x1a\n')
    original = export.stored_images(d)
    plan = send(chat, '/trim')
    assert send(chat, trim.CONFIRM, plan['plan'])['done']
    assert export.stored_images(d) == original and (d / 'log/outputs/t000_c1.txt').exists()
    assert [e['pictures'] for e in control.history(d) if e['type'] == 'user'] == [
        ['0003.png'], ['0004.png'], ['0006.png'], ['0007.png']]
    assert control.history_index(d).question(d, 2)['pictures'] == ['0006.png']
    answer.update(remove=1)
    plan = send(chat, '/trim')
    assert send(chat, trim.CONFIRM, plan['plan'])['done']
    assert control.history_index(d).question(d, 0)['pictures'] == ['0004.png']
    assert len(chat.messages()) == 2


def test_reject_stale_plans_and_busy_or_untrusted_paths(chat, tmp_path):
    d = chat.dir
    plan = send(chat, '/trim')
    record(d, 'assistant', text='later')
    assert not send(chat, trim.CONFIRM, plan['plan']).get('done')
    plan = send(chat, '/trim')
    (d / 'log/outputs/t000_c1.txt').write_text('changed')
    assert not send(chat, trim.CONFIRM, plan['plan']).get('done')
    plan = send(chat, '/trim')
    chat.busy = True
    assert not send(chat, trim.CONFIRM, plan['plan']).get('done')
    chat.busy = False
    with chat.session_lock():
        with pytest.raises(control.ControlError):
            send(chat, '/trim')
    assert len(control.history_index(d).turns) == 5
    path = tmp_path / 'original'
    path.write_bytes(b'original')
    (d / 'images/0001.png').unlink()
    (d / 'images/0001.png').symlink_to(path)
    assert 'plan' not in send(chat, '/trim')
    assert path.read_bytes() == b'original'


def test_rollback_and_no_retry_after_partial_failure(chat, monkeypatch):
    plan = send(chat, '/trim')
    before = content(chat.dir)
    replace = storage.os.replace

    def fail(src, dest):
        if Path(src) == chat.dir / 'images/0002.png':
            raise OSError('disk failure')
        replace(src, dest)

    monkeypatch.setattr(storage.os, 'replace', fail)
    assert '已回滚' in send(chat, trim.CONFIRM, plan['plan'])['text']
    assert content(chat.dir) == before and len(control.history_index(chat.dir).turns) == 5
    assert not list(chat.dir.glob('.trim-*'))
    assert 'done' not in send(chat, trim.CONFIRM, plan['plan'])


def test_large_history_uses_bounded_analysis_and_hard_limits(tmp_path, isolated_home, monkeypatch):
    d = history(tmp_path)
    for i in range(1000):
        record(d, 'user', text=f'<context>internal instructions</context>task {i} ' + 'x' * 500, ts=time.time())
        record(d, 'assistant', text='y' * 500)
    record(d, 'tool_result', tool='bash', output=str(tmp_path / 't020_c2.txt'))
    inv = storage.scan(d)
    reviews = []

    def review(cfg, data):
        reviews.append(data)
        return {'reason': '任务完成', 'remove': 956, 'images': False, 'outputs': False}

    monkeypatch.setattr(trim_model, 'analyze', review)
    for arg in ('50', '7d', '2000'):
        with pytest.raises(storage.Refused):
            trim.assess({}, arg, inv)
    assert [req['max_remove'] for req in reviews] == [955, 3, 0]
    for req in reviews:
        assert len(req['sample']) <= 54 and 'internal instructions' not in str(req)
        assert req['sample'][-1]['question'].startswith('task 999')
    selection, _ = trim.assess({}, '保留最后的任务', inv)
    assert selection.remove == 956


def test_cross_session_reference_created_after_preview_invalidates_plan(chat, tmp_path):
    d = chat.dir
    plan = send(chat, '/trim')
    other = session.create(tmp_path / 'project', interactive=True)
    (other / 'log').mkdir(exist_ok=True)
    record(other, 'tool_result', tool='bash', output=str(d / 'log/outputs/t000_c1.txt'))
    before = content(d)
    assert '已变化' in send(chat, trim.CONFIRM, plan['plan'])['text']
    assert content(d) == before


def test_external_and_retained_tool_output_paths_are_not_deletion_authority(tmp_path, isolated_home):
    d = history(tmp_path)
    original = tmp_path / 't020_c3.txt'
    original.write_bytes(b'original')
    record(d, 'tool_result', tool='bash', output=str(original))
    record(d, 'user', text='newest')
    shared = d / 'log/outputs/t000_c1.txt'
    record(d, 'tool_result', tool='bash', output=str(shared))
    plan = storage.prepare(d, storage.scan(d), storage.Selection(5, False, True))
    assert original not in plan.files and shared not in plan.files
    assert len(plan.files) == 4
    storage.commit(d, plan)
    assert original.read_bytes() == b'original' and shared.exists()
    assert len(control.history_index(d).turns) == 1


def test_terminal_local_confirmation_and_cancellation(tmp_path, isolated_home, answer):
    d = history(tmp_path)
    console = Console(file=io.StringIO(), force_terminal=False, width=120)
    app = ui.Interactive(d, tmp_path / 'project', console=console, pt_output=DummyOutput())
    assert '/trim' in app.menu_commands()
    original = (d / 'transcript.json').read_bytes()
    for text in ('/trim', '取消裁剪', '确认裁剪', '/trim 3'):
        app.handle(text)
        assert len(control.history_index(d).turns) == 5
    app.handle('确认裁剪')
    assert len(control.history_index(d).turns) == 3
    assert not app.busy and (d / 'transcript.json').read_bytes() == original
    assert '已裁剪' in console.file.getvalue()


def test_isolated_model_request_and_invalid_response(tmp_path, isolated_home, monkeypatch):
    d = history(tmp_path)
    cfg = json.loads((d / 'config.json').read_text())
    monkeypatch.setattr(Agent, 'credentials', lambda self: (None, 'none'))

    def fake(agent, *args):
        req = agent._summary_request
        assert not req.tools and agent.h != d
        assert 'Question 0' in str(req.items) and 'private tool output' not in str(req.items)
        return {'status': 'completed', 'output': [{'type': 'message', 'role': 'assistant', 'content': [
            {'type': 'output_text', 'text': json.dumps({'remove': 0, 'reason': '保持连续性'})}]}]}

    monkeypatch.setattr(Agent, '_send_once', fake)
    inventory = storage.scan(d)
    with pytest.raises(storage.Refused, match='保持连续性'):
        trim.assess(cfg, '3', inventory)
    monkeypatch.setattr(Agent, '_send_once', lambda *a: {'status': 'incomplete', 'output': []})
    with pytest.raises(storage.Refused, match='分析失败'):
        trim.assess(cfg, '', inventory)


def test_browser_confirmation_is_inline_and_refreshes_timeline(tmp_path, isolated_home, answer, chrome_binary):
    d = history(tmp_path)
    client = Client(tmp_path / 'project')
    page = CDPPage(chrome_binary)
    try:
        page.navigate(server.address(client.httpd, client.hub) + '#' + d.name)
        page.wait_for('log.timelinePage?.total === 5 && Boolean(view.stream)')
        page.eval("setInput('/trim 2'); void send()")
        page.wait_for("log.innerText.includes('预计释放') && !view.sending")
        assert not page.eval("Boolean(document.querySelector('dialog[open]'))")
        assert len(control.history_index(d).turns) == 5
        page.eval("setInput('取消裁剪'); void send()")
        page.wait_for("log.innerText.includes('已取消裁剪') && !view.sending")
        page.eval("setInput('/trim'); void send()")
        page.wait_for("Boolean(trimPreview) && !view.sending")
        page.eval("setInput('确认裁剪'); void send()")
        page.wait_for("log.innerText.includes('已裁剪最早') && log.timelinePage.total === 3 && !view.sending")
        assert page.eval("log.querySelector('.you').dataset.n") == '0'
        assert not page.exceptions
    finally:
        page.close()
        client.close()
