"""Contracts local integrations rely on when the upstream controller or standalone runtime changes."""
from pathlib import Path
import subprocess
import inspect
import sys
from types import SimpleNamespace

import pytest

from freehand import control, conversation_tree, session, vcs
from freehand.extensions import history, reopen_checkout, rewind
from freehand.extensions.context import interactive_context
from freehand.extensions.scheduled_turn import turn_policy
from freehand.extensions.worktree import WebAgent
from freehand.runtime import agent, providers, toolpairs
from freehand.runtime.calltrace import Trace


def test_standalone_agent_has_no_dependency_on_the_application():
    runtime = Path(agent.__file__).parent
    subprocess.run([sys.executable, '-I', '-c', '''
import sys
sys.path.insert(0, sys.argv[1])
import agent, providers, toolpairs
assert not any(m == 'freehand' or m.startswith('freehand.') for m in sys.modules)
assert providers.Responses.unmatched([]) == (set(), set())
''', str(runtime)], check=True)


def test_history_api_shares_the_same_index_and_errors(tmp_path):
    (tmp_path / 'log').mkdir()
    (tmp_path / 'log/journal.jsonl').write_text('{"kind":"user","text":"test"}\n')
    assert control.history_index(tmp_path) is history.history_index(tmp_path)
    assert control.history_page(tmp_path)['history'] == control.history(tmp_path)
    with pytest.raises(control.ControlError):
        history.tool_detail(tmp_path, 'stale', 0)


def test_interactive_hints_default_on_once_and_do_not_expand_trust(tmp_path, isolated_home, monkeypatch):
    (tmp_path / 'AGENTS.md').write_text('do not load this project file')
    monkeypatch.setattr(vcs, 'workspace', lambda cwd: {'cwd': str(cwd), 'vcs': 'git', 'branch': 'work'})
    target = SimpleNamespace(meta={}, cfg={}, notes=[])
    first = interactive_context(target, tmp_path, fresh=True, project=False, worktree=True)
    assert first.count(conversation_tree.context_hint()) == 1
    assert first.count(session.own_command() + ' worktree current') == 1
    assert 'do not load this project file' not in first
    assert not interactive_context(target, tmp_path, fresh=False, project=False, worktree=True)
    assert not target.notes


def test_web_checkout_bridge_is_scoped_and_ordinary_bash_delegates(tmp_path, monkeypatch):
    web = WebAgent(tmp_path)
    web.meta.update(turn=1, workspace={'vcs': 'git'})
    monkeypatch.setattr(agent.Agent, 'tool_bash', lambda self, args, k: (args, k))
    invocation = {'command': 'echo worktree'}
    with pytest.raises(InterruptedError):
        with web.checkout_scope(None, True, None):
            assert web.worktree_command is not None
            assert web.tool_bash(invocation, 1) == (invocation, 1)
            raise InterruptedError
    assert web.worktree_command is None
    with web.checkout_scope(None, False, None):
        assert web.worktree_command is None


@pytest.mark.parametrize('mismatch', ['instructions', 'agent', 'snapshots'])
def test_reopen_adapter_rejects_inconsistent_live_state_before_rebinding(tmp_path, mismatch):
    source, target = tmp_path / 'source', tmp_path / 'target'
    source.mkdir()
    target.mkdir()
    session._atomic_write_json(tmp_path / 'session.json', {'cwd': str(target)})
    session._atomic_write_json(tmp_path / 'config.json', {'workdir': str(target),
                                                         'project_instructions': mismatch == 'instructions'})
    agent = SimpleNamespace(cfg={'workdir': str(target if mismatch == 'agent' else source),
                                 'project_instructions': False})
    snaps = SimpleNamespace(workdir=target if mismatch == 'snapshots' else source)
    controller = SimpleNamespace(dir=tmp_path, cwd=source, agent=agent, snaps=snaps)
    with pytest.raises(control.ControlError, match='trust' if mismatch == 'instructions' else 'changed'):
        reopen_checkout.resume_workdir(controller, source, target)
    assert controller.cwd == source and session.trust(target) is None


def test_unattended_settings_and_meter_are_restored_after_budget_failure(tmp_path):
    settings = {'workdir': str(tmp_path), 'project_instructions': True, 'request_max_retries': 3}
    trace = object()  # No request method: the budget check must prevent delegation.
    client = SimpleNamespace(agent=SimpleNamespace(cfg=settings, trace=trace))
    with pytest.raises(RuntimeError, match='budget'):
        with turn_policy(client, tmp_path, {'allow': []}, lambda: False) as meter:
            assert client.agent.trace is meter and client.agent.cfg['request_max_retries'] == 0
            meter.request()
    assert client.agent.cfg is settings and client.agent.trace is trace
    assert settings['request_max_retries'] == 3 and 'shell_environment_policy' not in settings
    with pytest.raises(ValueError):
        with turn_policy(client, tmp_path / 'other', {}, lambda: True):
            pytest.fail('ran in the wrong checkout')
    assert client.agent.cfg is settings and client.agent.trace is trace


def test_rewind_never_splits_a_pending_call_and_repair_does_not_create_calls(tmp_path):
    call = {'type': 'function_call', 'call_id': 'a'}
    result = {'type': 'function_call_output', 'call_id': 'a', 'output': 'already ran'}
    message = {'role': 'user', 'content': 'next'}
    client = agent.Agent(tmp_path)
    client.provider = providers.get(providers.RESPONSES)
    client.items = [call, message, result]
    assert rewind.cut_point(client, None, 'next', 0) is None
    assert toolpairs.unmatched([result, call, result, result]) == (set(), {0, 3})
    assert toolpairs.unmatched([call, call, result]) == (set(), {1})
    client.items = [call, result, message]
    assert rewind.cut_point(client, None, 'next', 0) == 2
    assert client.provider.pair_calls(client.items, 'interrupted') == 0
    assert client.items == [call, result, message]


def test_schedule_meter_accepts_native_trace_call_signatures():
    from freehand.extensions.scheduled_turn import RequestMeter
    for name in ('request', 'response', 'note', 'edit'):
        native = inspect.signature(getattr(Trace, name))
        wrapper = inspect.signature(getattr(RequestMeter, name))
        args, keywords = [], {}
        for param in native.parameters.values():
            if param.kind in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD):
                args.append(None)
            elif param.kind == param.KEYWORD_ONLY:
                keywords[param.name] = None
        wrapper.bind(*args, **keywords)
