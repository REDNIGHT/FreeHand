"""Interactive history maintenance: no real model requests, user homes, workspaces or credentials."""
import io
import json
from pathlib import Path
import time

from prompt_toolkit.output import DummyOutput
import pytest
from rich.console import Console

from fake_providers import FakeChat
from fakes import FakeResponses, call, say
from freehand import cli, control, export, server, session, ui, usercommands
from freehand.commands import trim
from freehand.extensions import trim_model
from freehand.runtime import providers
from freehand.runtime.agent import Agent
from test_server import Client
from test_web_e2e import CDPPage


def record(d, kind, **data):
    with (d / 'log/journal.jsonl').open('ab') as stream:
        stream.write(trim.line_for(dict(kind=kind, **data)))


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


REPLY = '最早的任务已结束，可以清理这些记录。'
CLEAN = trim.Selection(2, True, True)
ANSWER = {'reason': REPLY, 'remove': 2, 'images': True, 'outputs': True}


def legacy_prompt(arg):
    return f'{trim.REQUEST}\n裁剪意图：{arg}'


@pytest.fixture()
def chat(tmp_path, isolated_home, monkeypatch):
    monkeypatch.setattr(trim_model, 'analyze', lambda *args: ANSWER.copy())
    d = history(tmp_path)
    client = Client(tmp_path / 'project')
    controller = client.hub.controller(d.name)
    try:
        yield controller
    finally:
        client.close()


def propose(c, text='/trim', choice=CLEAN, reply=REPLY):
    answer = {'reason': reply, 'remove': choice.remove if choice else 0,
              'images': bool(choice and choice.images), 'outputs': bool(choice and choice.outputs)}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(trim_model, 'analyze', lambda *_: answer)
        return send(c, text)


def send(c, text, plan=None):
    return trim.web(c, {'text': text, 'plan': plan})


def content(d):
    return {p.relative_to(d): p.read_bytes() for p in d.rglob('*') if p.is_file() and p.name != 'session.lock'}


def test_markdown_discovery_and_personal_override(tmp_path, isolated_home):
    assert '/trim' not in ui.COMMANDS and 'trim' not in server.PAGE_COMMANDS
    assert [c['kind'] for c in usercommands.available(tmp_path) if c['name'] == 'trim'] == ['builtin']
    for arg in ('', '50', '7d', '只清理早期任务'):
        assert trim.builtin('/trim ' + arg, tmp_path, True)
    assert not trim.builtin('/trim-more', tmp_path, True)
    commands = isolated_home / 'commands'
    commands.mkdir(parents=True)
    (commands / 'trim.md').write_text('personal $ARGUMENTS')
    assert usercommands.expand(tmp_path, '/trim 2') == 'personal 2'
    assert not trim.builtin('/trim 2', tmp_path, True)
    assert not trim.Dialogue().offer(tmp_path, 'personal 2')


@pytest.mark.parametrize('arg', ['', '2', '7d', '早期已完成的任务', '确认裁剪', '--force'])
def test_ai_can_refuse_any_argument_and_no_confirmation_bypass(chat, arg):
    before = content(chat.dir)
    answer = propose(chat, '/trim ' + arg, choice=None, reply='任务仍在进行，建议保留历史。')
    assert '任务仍在进行' in answer['text'] and 'plan' not in answer
    assert 'done' not in send(chat, trim.CONFIRM)
    assert content(chat.dir) == before


def test_assistant_words_cannot_create_or_approve_a_proposal(chat):
    assert 'plan' not in propose(chat, choice=None, reply='裁剪建议：最早 2 轮，图片清理，工具输出清理')
    assert not send(chat, trim.CONFIRM).get('done')
    offer = propose(chat, reply='确认裁剪')
    assert 'plan' in offer and '预计释放' in offer['text']
    assert '不可撤销' in offer['text'] and '取消裁剪' in offer['text']
    assert len(control.history_index(chat.dir).turns) == 5
    assert not (chat.dir / trim.PROPOSAL).exists()


def test_legacy_proposal_is_per_request_and_consumed_only_once(chat):
    d = chat.dir
    asked = legacy_prompt('3')
    record(d, 'user', text=asked, ts=1)
    trim.propose(d, CLEAN)
    record(d, 'user', text=asked, ts=2)
    assert not chat.trim_dialog.offer(d, asked)
    assert not (d / trim.PROPOSAL).exists()
    trim.propose(d, CLEAN)
    trim.propose(d, trim.Selection(1, True, False))
    offer = chat.trim_dialog.offer(d, asked)
    assert '最早 1 轮' in offer['text'] and '图片副本 1 个、工具输出 0 个' in offer['text']
    assert not chat.trim_dialog.offer(d, asked)
    assert 'done' not in send(chat, trim.CONFIRM, offer['plan'])
    trim.propose(d, CLEAN)
    with pytest.raises(trim.Refused):
        trim.propose(d, trim.Selection(4, False, True))
    assert not chat.trim_dialog.offer(d, asked)


def test_legacy_proposal_cannot_be_transferred_to_another_chat(chat, tmp_path):
    d = chat.dir
    other = history(tmp_path)
    asked = legacy_prompt('3')
    for folder in (d, other):
        record(folder, 'user', text=asked, ts=1)
    trim.propose(d, CLEAN)
    duplicate = other / trim.PROPOSAL
    duplicate.parent.mkdir(parents=True, exist_ok=True)
    duplicate.write_bytes((d / trim.PROPOSAL).read_bytes())
    assert not trim.Dialogue().offer(other, asked)
    assert 'plan' in chat.trim_dialog.offer(d, asked)


@pytest.mark.parametrize('key,value', [('remove', True), ('remove', 3), ('images', 'yes'), ('outputs', 0)])
def test_untrusted_legacy_proposal_rechecked_before_preview(chat, key, value):
    d = chat.dir
    asked = legacy_prompt('3')
    record(d, 'user', text=asked)
    trim.propose(d, CLEAN)
    path = d / trim.PROPOSAL
    data = json.loads(path.read_text())
    data[key] = value
    path.write_text(json.dumps(data))
    assert 'plan' not in chat.trim_dialog.offer(d, asked)
    assert chat.trim_dialog.pending is None


def test_scope_and_reconfirmation(chat):
    assert 'plan' not in propose(chat, '/trim 4')
    assert 'plan' not in propose(chat, '/trim 25d')
    first = propose(chat, '/trim 15d')
    assert '保留最近 3 轮' in first['text'] and '预计释放' in first['text']
    second = propose(chat, '/trim 2')
    before = content(chat.dir)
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
    plan = propose(c, '/trim 2')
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


def test_existing_rewind_queued_messages_and_file_selection(chat):
    d = chat.dir
    record(d, 'rewind', users=4)
    record(d, 'user', text='replacement', images=1)
    record(d, 'user', text='steering', images=1, queued=True)
    for _ in range(2):
        export.store_image(d, b'\x89PNG\r\n\x1a\n')
    original = export.stored_images(d)
    plan = propose(chat, choice=trim.Selection(2, False, False))
    assert send(chat, trim.CONFIRM, plan['plan'])['done']
    assert export.stored_images(d) == original and (d / 'log/outputs/t000_c1.txt').exists()
    assert [e['pictures'] for e in control.history(d) if e['type'] == 'user'] == [
        ['0003.png'], ['0004.png'], ['0006.png'], ['0007.png']]
    assert control.history_index(d).question(d, 2)['pictures'] == ['0006.png']
    plan = propose(chat, choice=trim.Selection(1, False, False))
    assert send(chat, trim.CONFIRM, plan['plan'])['done']
    assert control.history_index(d).question(d, 0)['pictures'] == ['0004.png']
    assert len(chat.messages()) == 2


def test_reject_stale_plans_and_busy_or_untrusted_paths(chat, tmp_path):
    d = chat.dir
    plan = propose(chat)
    record(d, 'assistant', text='later')
    assert not send(chat, trim.CONFIRM, plan['plan']).get('done')
    plan = propose(chat)
    (d / 'log/outputs/t000_c1.txt').write_text('changed')
    assert not send(chat, trim.CONFIRM, plan['plan']).get('done')
    plan = propose(chat)
    chat.busy = True
    assert not send(chat, trim.CONFIRM, plan['plan']).get('done')
    chat.busy = False
    plan = propose(chat)
    with chat.session_lock():
        with pytest.raises(control.ControlError):
            send(chat, trim.CONFIRM, plan['plan'])
    assert len(control.history_index(d).turns) == 5
    path = tmp_path / 'original'
    path.write_bytes(b'original')
    (d / 'images/0001.png').unlink()
    (d / 'images/0001.png').symlink_to(path)
    assert 'plan' not in propose(chat)
    assert path.read_bytes() == b'original'


def test_rollback_and_no_retry_after_partial_failure(chat, monkeypatch):
    plan = propose(chat)
    before = content(chat.dir)
    replace = trim.os.replace

    def fail(src, dest):
        if Path(src) == chat.dir / 'images/0002.png':
            raise OSError('disk failure')
        replace(src, dest)

    monkeypatch.setattr(trim.os, 'replace', fail)
    assert '已回滚' in send(chat, trim.CONFIRM, plan['plan'])['text']
    assert content(chat.dir) == before and len(control.history_index(chat.dir).turns) == 5
    assert not list(chat.dir.glob('.trim-*'))
    assert 'done' not in send(chat, trim.CONFIRM, plan['plan'])


def test_large_history_uses_bounded_analysis_and_hard_limits(tmp_path, isolated_home):
    d = history(tmp_path)
    for i in range(1000):
        record(d, 'user', text=f'<context>internal instructions</context>task {i} ' + 'x' * 500, ts=time.time())
        record(d, 'assistant', text='y' * 500)
    record(d, 'tool_result', tool='bash', output=str(tmp_path / 't020_c2.txt'))
    prompt, text = trim.review_input(trim.scan(d), '50')
    assert len(prompt.encode()) + len(text.encode()) <= trim_model.INPUT_BYTES
    data = json.loads(text)
    assert data['max_remove'] == 955 and data['turns'] == 1005
    assert {1, 503, 955, 956, 1005} <= {row[0] for row in data['sample']}
    assert 'internal instructions' not in text
    assert data['sample'][-1][-2].startswith('task 999')
    assert 'private tool output' not in str(data)


def test_cli_can_only_inspect_or_propose_for_current_trim_request(tmp_path, isolated_home, monkeypatch, capsys):
    d = history(tmp_path)
    monkeypatch.delenv('FREEHAND_SESSION', raising=False)
    assert cli.main(['trim', 'inspect']) == 1
    monkeypatch.setenv('FREEHAND_SESSION', str(tmp_path))
    assert cli.main(['trim', 'inspect']) == 1
    monkeypatch.setenv('FREEHAND_SESSION', str(d))
    assert cli.main(['trim', 'inspect']) == 1
    record(d, 'user', text=legacy_prompt('7d'))
    before = content(d)
    assert cli.main(['trim', 'inspect']) == 0
    data = json.loads(capsys.readouterr().out)
    assert data['max_remove'] == 3 and data['turns'] == 5 and data['intent'] == '7d'
    with pytest.raises(SystemExit):
        cli.main(['trim', 'confirm'])
    assert content(d) == before
    args = ['trim', 'propose', '--images', 'keep', '--outputs', 'clean']
    with pytest.raises(SystemExit):
        cli.main(args + ['--remove', '2', '--confirm'])
    assert cli.main(args + ['--remove', '4']) == 1
    assert cli.main(args + ['--remove', '0']) == 1
    assert content(d) == before
    assert cli.main(args + ['--remove', '2']) == 0
    assert json.loads(capsys.readouterr().out)['status'] == 'proposed'
    after = content(d)
    selection = json.loads(after.pop(Path(trim.PROPOSAL)))
    assert not selection['images'] and selection['outputs'] and selection['remove'] == 2
    assert before == after


def test_cross_session_reference_created_after_preview_invalidates_plan(chat, tmp_path):
    d = chat.dir
    plan = propose(chat)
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
    plan = trim.prepare(d, trim.scan(d), trim.Selection(5, False, True))
    assert original not in plan.files and shared not in plan.files
    assert len(plan.files) == 4
    trim.commit(d, plan)
    assert original.read_bytes() == b'original' and shared.exists()
    assert len(control.history_index(d).turns) == 1


@pytest.fixture()
def model(isolated_home):
    srv = FakeResponses([[say(json.dumps(ANSWER))], [say(json.dumps(ANSWER))]])
    session.save_setting('api_base', srv.url)
    try:
        yield srv
    finally:
        srv.close()


def assert_isolated_request(request, intent):
    assert request['tools'] == [] and len(request['input']) == 1
    item = request['input'][0]
    assert item['role'] == 'user' and len(item['content']) == 1
    text = item['content'][0]['text']
    assert '只返回一个 JSON 对象' in request['instructions']
    assert len(request['instructions'].encode()) + len(text.encode()) <= trim_model.INPUT_BYTES
    assert 'private tool output' not in text and 'image_url' not in text
    assert 'transcript only' not in text and 'trim inspect' not in text
    data = json.loads(text)
    assert data['turns'] == 5 and data['intent'] == intent and data['sample'][0][-2] == 'Question 0'


def test_terminal_local_confirmation_and_cancellation(tmp_path, isolated_home, model):
    d = history(tmp_path)
    console = Console(file=io.StringIO(), force_terminal=False, width=120)
    app = ui.Interactive(d, tmp_path / 'project', console=console, pt_output=DummyOutput())
    assert '/trim' in app.menu_commands()
    assert len(control.history_index(d).turns) == 5
    original = (d / 'transcript.json').read_bytes()
    before = content(d)
    for text in ('/trim', '/trim 3'):
        app.handle(text)
        assert not app.busy and app.trim_dialog.pending is not None
        if text == '/trim':
            app.handle('取消裁剪')
            app.handle('确认裁剪')
            assert len(control.history_index(d).turns) == 5
    assert content(d) == before
    app.handle('确认裁剪')
    assert len(control.history_index(d).turns) == 3
    assert not app.busy and (d / 'transcript.json').read_bytes() == original
    assert '已裁剪' in console.file.getvalue() and len(model.requests) == 2
    assert_isolated_request(model.requests[0], '')
    assert_isolated_request(model.requests[1], '3')


def test_browser_confirmation_is_inline_and_refreshes_timeline(tmp_path, isolated_home, model, chrome_binary):
    d = history(tmp_path)
    client = Client(tmp_path / 'project')
    page = CDPPage(chrome_binary)
    try:
        page.navigate(server.address(client.httpd, client.hub) + '#' + d.name)
        page.wait_for('log.timelinePage?.total === 5 && Boolean(view.stream)')
        page.wait_for("view.commands.some(c => c.name === 'trim' && c.kind === 'builtin')")
        before = (d / 'transcript.json').read_bytes()
        page.eval("setInput('/trim 2'); void send()")
        page.wait_for("log.innerText.includes('预计释放') && !view.sending && !view.state.busy")
        assert not page.eval("Boolean(document.querySelector('dialog[open]'))")
        assert page.eval("log.querySelector('.trim-offer').innerText.includes('回复「确认裁剪」')")
        assert len(control.history_index(d).turns) == 5
        assert len(model.requests) == 1
        assert_isolated_request(model.requests[0], '2')
        page.eval("setInput('取消裁剪'); void send()")
        page.wait_for("log.innerText.includes('已取消裁剪') && !view.sending")
        page.eval("setInput('/trim'); void send()")
        page.wait_for("Boolean(trimPreview) && !view.sending && !view.state.busy")
        page.eval("setInput('确认裁剪'); void send()")
        page.wait_for("log.innerText.includes('已裁剪最早') && log.timelinePage.total === 3 && !view.sending")
        assert len(model.requests) == 2 and (d / 'transcript.json').read_bytes() == before
        assert not page.exceptions
    finally:
        page.close()
        client.close()


def test_one_request_even_with_large_transcript_and_no_fallback_on_provider_error(tmp_path, isolated_home, model):
    d = history(tmp_path)
    client = Client(tmp_path / 'project')
    try:
        c = client.hub.controller(d.name)
        c.agent.items.append({'role': 'user', 'content': 'transcript only' * 20000})
        c.agent.save_transcript()
        before = content(d)
        model.script[1] = [call('bash', 1, command='echo ignored', description='not a proposal')]
        first = send(c, '/trim 7d')
        assert 'plan' in first and len(model.requests) == 1
        assert_isolated_request(model.requests[0], '7d')
        assert '独立分析失败' in send(c, '/trim')['text']
        assert not send(c, trim.CONFIRM, first['plan']).get('done')
        assert content(d) == before and len(model.requests) == 2
    finally:
        client.close()


def test_other_provider_cannot_inject_extra_messages_or_retry(tmp_path, isolated_home):
    chat = FakeChat([{'content': json.dumps(ANSWER)}, ('error', 500, {'error': 'unavailable'})])
    try:
        cfg = {'api_base': chat.url, 'provider': providers.CHAT, 'model': 'test', 'auth': 'none',
               'request_extra': {'messages': [{'role': 'user', 'content': 'transcript only'}]}}
        inv = trim.scan(history(tmp_path))
        assert trim.review(cfg, inv, '2') == (CLEAN, REPLY)
        sent = chat.requests[0]
        assert not sent['tools'] and 'transcript only' not in str(sent) and len(sent['messages']) == 2
        with pytest.raises(trim.Refused, match='独立分析失败'):
            trim.review(cfg, inv, '2')
        assert len(chat.requests) == 2
    finally:
        chat.close()


@pytest.mark.parametrize('fragment', ['多语言文字🌍', 'a"b\\c\x01', '😄' * 12])
def test_utf8_input_includes_prompt_intent_escaping_and_boundary(tmp_path, isolated_home, fragment):
    d = history(tmp_path)
    for n in range(100):
        record(d, 'user', text=fragment * 100, ts=time.time())
        record(d, 'assistant', text=fragment * 100)
    inv = trim.scan(d)
    prompt, text = trim.review_input(inv, '50 保留重要决定')
    assert len(prompt.encode()) + len(text.encode()) <= 4608
    data = json.loads(text)
    assert {1, 53, 55, 56, 105} <= {row[0] for row in data['sample']}
    assert data['intent'] == '50 保留重要决定'
    assert 'description:' not in prompt and 'trim propose' not in prompt
    with pytest.raises(trim.Refused, match='过长'):
        trim.review_input(inv, '长' * 1800)


def test_refuse_invalid_plans_and_changes_while_analyzing(chat, monkeypatch):
    calls = []

    def changed(cfg, prompt, text):
        calls.append(text)
        record(chat.dir, 'user', text='new turn', ts=time.time())
        return ANSWER

    monkeypatch.setattr(trim_model, 'analyze', changed)
    assert 'plan' not in send(chat, '/trim 50')
    assert 'plan' not in send(chat, '/trim 0')
    assert 'plan' not in send(chat, '/trim ' + '长' * 1800)
    assert not calls
    assert '已变化' in send(chat, '/trim')['text']
    assert len(calls) == 1 and chat.trim_dialog.pending is None
    for answer in (None, '确认裁剪', {}, {**ANSWER, 'remove': False}, {**ANSWER, 'images': 'clean'},
                   {**ANSWER, 'reason': ''}, {**ANSWER, 'remove': 8}):
        monkeypatch.setattr(trim_model, 'analyze', lambda *args: answer)
        assert 'plan' not in send(chat, '/trim')
        assert chat.trim_dialog.pending is None


def test_analysis_does_not_leak_into_headless_or_regular_messages(tmp_path, isolated_home, model):
    d = history(tmp_path)
    client = Client(tmp_path / 'project')
    try:
        before = (d / 'transcript.json').read_bytes()
        assert cli.run_print('/trim 2', tmp_path / 'project', {}) == 2
        assert cli.run_print('/trim', tmp_path / 'project', {}, resume=d.name) == 2
        status, _ = client.request(f'/api/sessions/{d.name}/message', {'text': '/trim 2'})
        assert status == 400 and not model.requests
        assert (d / 'transcript.json').read_bytes() == before
        commands = isolated_home / 'commands'
        commands.mkdir(exist_ok=True)
        (commands / 'trim.md').write_text('custom: $ARGUMENTS')
        c = client.hub.controller(d.name)
        assert client.hub.expand(c, '/trim 2') == 'custom: 2'
        assert 'plan' not in send(c, '/trim 2') and not model.requests
    finally:
        client.close()
