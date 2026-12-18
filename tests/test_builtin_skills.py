"""Built-ins use the existing skill and slash-command paths, not new model tools."""
from pathlib import Path

from freehand import builtin_skills, cli, session, usercommands
from test_workbench import client as workbench_client, get, post

client = workbench_client
NAME = 'worktree-task'


def file(root, text):
    path = root / 'skills' / 'another-folder' / 'SKILL.md'
    path.parent.mkdir(parents=True)
    path.write_text(f'---\nname: {NAME}\ndescription: {text}\n---\n', encoding='utf-8')
    return path


def test_builtin_is_discoverable_and_overridable_without_copying(tmp_path, isolated_home, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    path = builtin_skills.ROOT / NAME / 'SKILL.md'
    assert path.is_file() and not (isolated_home / 'skills').exists()
    assert cli.main(['skills']) == 0 and str(path) in capsys.readouterr().out
    assert str(path) in usercommands.expand(tmp_path, '/worktree-task')
    block = session.context_block(tmp_path)
    assert str(path) in block and 'worktree-task start' not in block
    personal = file(isolated_home, 'personal')
    project = file(tmp_path / '.agents', 'project')
    for trusted, expected in [(False, personal), (True, project)]:
        rows = [s for s in session.skills(tmp_path, project=trusted) if s['name'] == NAME]
        assert [Path(row['path']) for row in rows] == [expected]
        assert rows[0]['source'] == ('project' if trusted else 'personal')
        assert str(expected) in usercommands.expand(tmp_path, '/worktree-task', project=trusted)
    assert not (isolated_home / 'skills' / NAME).exists()


def test_switch_controls_only_packaged_skill_in_this_home(client, isolated_home, monkeypatch, tmp_path):
    cwd = client.hub.cwd
    api = 'builtin-skill'
    items = get(client, 'skills')[1]
    row = next(item for item in items['builtins'] if item['name'] == NAME)
    assert row['enabled'] and not row['overridden'] and 'worktree-task start' in row['text']
    assert not items['items']
    assert post(client, api, name='unknown', enabled=False)[0] == 400
    assert post(client, api, name=NAME, enabled='false')[0] == 400
    assert post(client, api, name=NAME, enabled=False)[0] == 200
    assert usercommands.expand(cwd, '/worktree-task') is None and NAME not in session.context_block(cwd)
    assert session.trust(cwd) is True
    with monkeypatch.context() as patch:
        patch.setenv('FREEHAND_HOME', str(tmp_path / 'second-home'))
        assert usercommands.expand(cwd, '/worktree-task')
    personal = file(isolated_home, 'override')
    assert str(personal) in usercommands.expand(cwd, '/worktree-task')
    assert post(client, api, name=NAME, enabled=True)[0] == 200
    assert str(personal) in usercommands.expand(cwd, '/worktree-task')
    listed = get(client, 'skills')[1]['builtins']
    assert {**row, 'overridden': True} in listed
    assert post(client, 'skill', name='another-folder', remove=True, confirm=True)[0] == 200
    assert row in get(client, 'skills')[1]['builtins']
    assert str(builtin_skills.ROOT) in usercommands.expand(cwd, '/worktree-task')
