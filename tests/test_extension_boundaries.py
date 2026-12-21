"""Contracts local integrations rely on when the upstream controller or standalone runtime changes."""
import ast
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


def test_runtime_does_not_import_application_code():
    # Standalone startup does not exercise deferred imports inside providers and tool handlers.
    runtime = Path(agent.__file__).parent
    for path in runtime.rglob('*.py'):
        source = path.read_text(encoding='utf-8')
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level > len(path.relative_to(runtime).parts):
                    # The upstream package reads its version when installed, with a standalone fallback.
                    assert (path.name, node.level, node.module, [a.name for a in node.names]) == (
                        'auth.py', 2, None, ['__version__']), f'{path}:{node.lineno}'
                modules = [node.module or ''] if not node.level else []
            else:
                continue
            assert not any(name.split('.')[0] == 'freehand' for name in modules), f'{path}:{node.lineno}'


def test_history_api_shares_the_same_index_and_errors(tmp_path):
    (tmp_path / 'log').mkdir()
    (tmp_path / 'log/journal.jsonl').write_text('{"kind":"user","text":"test"}\n')
    assert control.history_index is history.history_index
    assert control.history_index(tmp_path) == history.history_index(tmp_path)
    assert control.history_page(tmp_path)['history'] == control.history(tmp_path)
    with pytest.raises(control.ControlError):
        history.tool_detail(tmp_path, 'stale', 0)


def test_interactive_hints_default_on_once_and_do_not_expand_trust(tmp_path, isolated_home, monkeypatch):
    (tmp_path / 'AGENTS.md').write_text('do not load this project file')
    monkeypatch.setattr(vcs, 'workspace', lambda cwd: {'cwd': str(cwd), 'vcs': 'git', 'branch': 'work'})
    workdir = tmp_path / 'checkout'
    target = SimpleNamespace(meta={}, cfg={'workdir': str(workdir)}, notes=[])
    monkeypatch.setattr(session, 'environment', lambda cwd: f'cwd: {cwd}')
    first = interactive_context(target, tmp_path, fresh=True, project=False, mcp_names=[])
    assert first == (f'<context>\n<environment>\ncwd: {workdir}\n</environment>\n'
                     f'{conversation_tree.context_hint()}\n</context>\n\n')
    assert 'worktree current' not in first and 'branch: work' not in first
    assert not interactive_context(target, tmp_path, fresh=False, project=False)
    assert not target.notes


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
