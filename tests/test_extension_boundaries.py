"""Contracts local integrations rely on when the upstream controller or standalone runtime changes."""
import ast
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from freehand import control, conversation_tree, session, vcs
from freehand.extensions import history, reopen_checkout, rewind
from freehand.extensions.context import interactive_context
from freehand.runtime import agent, providers


def test_standalone_agent_has_no_dependency_on_the_application():
    runtime = Path(agent.__file__).parent
    subprocess.run([sys.executable, '-I', '-c', '''
import sys
sys.path.insert(0, sys.argv[1])
import agent, providers
assert not any(m == 'freehand' or m.startswith('freehand.') for m in sys.modules)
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


def test_rewind_never_splits_a_pending_call(tmp_path):
    call = {'type': 'function_call', 'call_id': 'a'}
    result = {'type': 'function_call_output', 'call_id': 'a', 'output': 'already ran'}
    message = {'role': 'user', 'content': 'next'}
    client = agent.Agent(tmp_path)
    client.provider = providers.get(providers.RESPONSES)
    client.items = [call, message, result]
    assert rewind.cut_point(client, None, 'next', 0) is None
    client.edited_pending = True
    client._edit_tail = [message, result]
    assert rewind.cut_point(client, None, 'next', 0) is None
    with pytest.raises(ValueError, match='split a tool call'):
        rewind.apply(client, 1)
    client.items = [call, result, message]
    assert rewind.cut_point(client, None, 'next', 0) == 2
    assert client.items == [call, result, message]


def test_rewind_pairs_each_responses_call_only_with_its_own_result():
    call = {'type': 'function_call', 'call_id': 'same'}
    result = {'type': 'function_call_output', 'call_id': 'same', 'output': 'done'}
    message = {'role': 'user', 'content': 'next'}
    client = SimpleNamespace(provider=providers.get(providers.RESPONSES), edited_pending=False)
    for prefix in ([call, result, call], [call, call, result], [result, call, result], [call, result, result],
                   [{'type': 'function_call'}]):
        client.items = [*prefix, message]
        assert rewind.cut_point(client, None, 'next', 0) is None, prefix
        assert client.items == [*prefix, message]
    client.items = [call, result, call, result, message]
    assert rewind.cut_point(client, None, 'next', 0) == 4
