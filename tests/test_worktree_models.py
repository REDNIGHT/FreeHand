"""Per-handoff model choices: local profile data and the existing fake delivery service only."""
import io
import json
import sys

import pytest

from freehand import cli, connections, session, ui, workbench
from freehand.runtime import providers
import test_worktree as handoff

main, repo, run, service = handoff.main, handoff.repo, handoff.run, handoff.service


@pytest.fixture
def config(monkeypatch, isolated_home):
    monkeypatch.delenv('FREEHAND_SESSION', raising=False)
    monkeypatch.setattr(ui, '_fetch_models', lambda *_: pytest.fail('unexpected model discovery'))
    options = {'small': {'context_window': 8192, 'max_output_tokens': 450},
               'large': {'context_window': 90000, 'reasoning_effort': 'high'}}
    profile = dict(provider='openai-chat', api_base='https://local.example/v1', model='small', auth='none',
                   reasoning_effort='low', model_options=options, max_output_tokens=4096)
    other = dict(provider='anthropic', model='other', api_base='https://other.example/v1',
                 reasoning_effort='max', request_extra={'temperature': 0.2})
    settings = session.load_settings()
    settings.update(**profile, active_connection='first', connections={
        'first': dict(name='First', config=profile, models=['small', 'large', 'fixed', 'unknown']),
        'second': dict(name='Second', config=other, models=['other'])})
    session.write_settings(settings)
    session._atomic_write_json(isolated_home / 'models.json', {
        'models': {'unrelated': {'context_window': 4096}, 'large': {
            'context_window': 120000, 'reasoning': True, 'pricing': {'input': 0.000001, 'output': 0.000004}}},
        'efforts': {'local.example': {'small': 'low medium', 'large': 'medium high', 'fixed': ''}}})


def sender(root, monkeypatch):
    parent = session.create(root, interactive=True, overrides={'reasoning_effort': 'medium'})
    monkeypatch.setenv('FREEHAND_SESSION', str(parent))
    settings = session.read_settings()
    connections.activate(settings, 'second')
    session.write_settings(settings)
    return parent


def query(capsys):
    assert cli.main(['models', '--json']) == 0
    out, err = capsys.readouterr()
    assert not err
    return json.loads(out)


def test_local_choices_are_private_offline_and_connection_scoped(main, config, monkeypatch, capsys):
    assert query(capsys)['current']['effort'] == 'low'
    parent = sender(main, monkeypatch)
    before = session.settings_path().read_bytes()
    data = query(capsys)
    assert data['current'] == {'connection': 'first', 'model': 'small', 'effort': 'medium'}
    rows = {row['model']: row for row in data['models']}
    assert set(rows) == {'small', 'large', 'fixed', 'unknown'}
    assert rows['large']['efforts'] == ['medium', 'high'] and rows['large']['efforts_known']
    assert rows['small']['context_window'] == 8192 and rows['small']['max_output_tokens'] == 450
    assert rows['large']['estimated_usd_per_million'] == {'input': 1, 'output': 4}
    assert rows['large']['max_output_tokens'] == 4096
    assert rows['large']['reasoning'] and rows['large']['context_window'] == 90000
    assert rows['fixed']['efforts'] == [] and not rows['unknown']['efforts_known']
    assert not any(k in str(data) for k in ('api_base', '.example', 'api_key_env', 'request_extra', str(parent)))
    assert session.settings_path().read_bytes() == before
    for flag in (['--sync'], ['--provider', 'anthropic'], ['--catalog-url', 'https://catalog.example']):
        assert cli.main(['models', '--json', *flag]) == 2


@pytest.mark.parametrize('vcs', ['git', 'hg'])
def test_child_first_message_uses_chosen_model_without_mutating_defaults(
        request, vcs, config, monkeypatch, service, run, isolated_home):
    root = request.getfixturevalue('main' if vcs == 'git' else 'repo')
    monkeypatch.setenv('FREEHAND_HOME', str(isolated_home))
    session.set_trust(root, True)
    monkeypatch.chdir(root)
    parent = sender(root, monkeypatch)
    before = session.settings_path().read_bytes(), (parent / 'config.json').read_bytes()
    job = run('start', 'child', '--model', 'large', '--effort', 'medium')
    assert job['model'] == 'large' and job['effort'] == 'medium'
    (child, text), = service
    assert text == handoff.MESSAGE
    cfg = workbench.read_json(child / 'config.json')
    assert (cfg['connection_id'], cfg['provider']) == ('first', 'openai-chat')
    assert cfg['api_base'] == 'https://local.example/v1'
    assert cfg['model'] == 'large' and cfg['reasoning_effort'] == 'medium'
    assert cfg['context_window'] == 90000 and cfg['max_output_tokens'] == 4096
    assert not cfg.get('request_extra') and cfg['workdir'] == job['tree'] != str(root)
    assert session.info(child)['tree_parent'] == parent.name
    assert (session.settings_path().read_bytes(), (parent / 'config.json').read_bytes()) == before
    status = run('status', job['id'])
    assert (status['model'], status['effort']) == ('large', 'medium')


def test_unavailable_or_unsupported_selection_stops_before_creating_anything(main, config, service, run, isolated_home):
    for options in (['--model', 'other'], ['--model', 'unrelated'], ['--model', 'large', '--effort', 'low'],
                    ['--effort', 'max'], ['--model', 'fixed', '--effort', 'high'], ['--effort', 'bogus']):
        run('start', 'choose', *options, success=False)
    assert not service and not (isolated_home / 'worktree-tasks').exists()
    assert not (isolated_home / 'worktrees').exists() and not list(session.sessions_dir().glob('*'))


def test_inherit_current_or_only_adjust_effort_or_apply_model_default(main, config, service, run, monkeypatch):
    sender(main, monkeypatch)
    inherited = run('start', 'inherit')
    assert (inherited['model'], inherited['effort']) == ('small', 'medium')
    effort = run('start', 'economy', '--effort', 'low')
    assert (effort['model'], effort['effort']) == ('small', 'low')
    chosen = run('start', 'complex', '--model', 'large')
    assert (chosen['model'], chosen['effort']) == ('large', 'high')
    fixed = run('start', 'fixed', '--model', 'fixed')
    assert fixed['effort'] is None


def test_missing_or_edited_profile_does_not_grant_model_access(main, config, monkeypatch, service, run, capsys):
    parent = sender(main, monkeypatch)
    settings = session.read_settings()
    settings['connections']['first']['config']['api_base'] = 'https://replaced.example/v1'
    session.write_settings(settings)
    assert [r['model'] for r in query(capsys)['models']] == ['small']
    run('start', 'forbidden', '--model', 'large', success=False)
    assert run('start', 'inherit')['model'] == 'small'
    cfg = workbench.read_json(service[0][0] / 'config.json')
    assert cfg['api_base'] == 'https://local.example/v1'
    monkeypatch.setenv('FREEHAND_SESSION', str(parent.parent.parent))
    assert cli.main(['models', '--json']) == 1


def test_gateway_effort_lookup_uses_destination_route(main, config, service, run, monkeypatch, isolated_home, capsys):
    gw = {'api_base': 'https://local.example/v1', 'anthropic_api_base': 'https://messages.example'}
    session.save_setting('gateway', gw)
    settings = session.read_settings()
    settings['connections']['first']['models'].append('claude-test')
    session.write_settings(settings)
    session._atomic_write_json(isolated_home / 'models.json', {
        'efforts': {'local.example': {'claude-test': 'low'}, 'messages.example': {'claude-test': 'medium high'}}})
    sender(main, monkeypatch)
    rows = {r['model']: r for r in query(capsys)['models']}
    assert rows['claude-test']['efforts'] == ['medium', 'high']
    job = run('start', 'gateway', '--model', 'claude-test', '--effort', 'high')
    cfg = workbench.read_json(service[0][0] / 'config.json')
    assert cfg['gateway'] == gw and cfg['provider'] == providers.ANTHROPIC
    assert cfg['api_base'] == gw['anthropic_api_base'] and job['effort'] == 'high'


def test_no_child_refuses_selection_and_preserves_session(main, config, monkeypatch, run, isolated_home):
    parent = sender(main, monkeypatch)
    before = (parent / 'config.json').read_bytes()
    for option in (['--model', 'large'], ['--manual-model', 'custom'], ['--effort', 'low']):
        run('start', 'reuse', '--no-child', *option, success=False)
    assert (parent / 'config.json').read_bytes() == before and not (isolated_home / 'worktrees').exists()


def test_no_saved_candidates_never_promotes_catalog_or_model_options(main, config, capsys):
    data = session.read_settings()
    data['connections']['first'].pop('models')
    session.write_settings(data)
    session.save_setting('model', 'fixed')
    info = query(capsys)
    assert info['current']['effort'] is None
    assert [row['model'] for row in info['models']] == ['fixed']
    assert info['models'][0]['efforts'] == []


def test_user_can_name_an_unlisted_model_without_browsing_or_changing_connection(
        main, config, service, run, monkeypatch, capsys):
    sender(main, monkeypatch)
    run('start', 'custom', '--model', 'custom-code', success=False)
    run('start', 'custom', '--manual-model', '  ', success=False)
    monkeypatch.setattr(sys, 'stdin', io.StringIO(handoff.MESSAGE))
    assert cli.main(['worktree', 'start', 'custom', '--manual-model', 'custom-code']) == 0
    out, err = capsys.readouterr()
    assert 'unverified' in err and json.loads(out)['model'] == 'custom-code'
    child = workbench.read_json(service[0][0] / 'config.json')
    assert child['connection_id'] == 'first' and child['api_base'] == 'https://local.example/v1'
    assert session.read_settings()['active_connection'] == 'second'


def test_keep_current_model_does_not_list_candidates(main, config, service, run, monkeypatch):
    sender(main, monkeypatch)
    monkeypatch.setattr(connections, 'saved_models', lambda *_: pytest.fail('unexpected model list'))
    job = run('start', 'keep')
    assert (job['model'], job['effort']) == ('small', 'medium')
