"""Project-only skills use disposable folders, a simulated clipboard and a private Trash."""

from itertools import product
import shutil

import pytest

from browser_ui import click, review_screenshots
from freehand import project_skills, server, session, ui, vcs, workbench
from freehand.runtime import auth
from test_web_project_panel import chrome_page as browser, select
from test_workbench import client as fixture, get, git, post
from test_workspace_context import model as responses

client = fixture
chrome_page = browser
model = responses


def skill(root, name, description, source='.agents', extra=''):
    path = root / source / 'skills' / name / 'SKILL.md'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'---\nname: {name}\ndescription: {description}\n{extra}---\n# {name}\n', encoding='utf-8')
    return path


@pytest.mark.parametrize('inner_vcs', ['hg', 'git'])
def test_nested_project_instructions_and_skill_operations(client, model, inner_vcs, system_trash):
    if not shutil.which('hg'):
        pytest.skip('Mercurial not installed')
    root = client.hub.cwd
    outer, child = root.parent, root / 'child'
    child.mkdir()
    vcs.hg(root if inner_vcs == 'hg' else outer, 'init')
    git(outer if inner_vcs == 'hg' else root, 'init', '-q')
    for base, name in [(outer, 'outer'), (root, 'inner'), (child, 'child')]:
        (base / 'AGENTS.md').write_text(name + '_RULE')
        skill(base, name, name + '_SKILL')
        commands = base / '.freehand' / 'commands'
        commands.mkdir(parents=True)
        (commands / f'cmd-{name}.md').write_text(name + '_CMD')
    session.set_trust(outer, True)
    outside, = project_skills.catalog(outer)['items']
    path = outer / '.agents/skills/outer/SKILL.md'
    before = path.read_bytes()
    for outer_trust, trusted in product((False, True), repeat=2):
        session.set_trust(outer, outer_trust)
        session.set_trust(root, trusted)
        c = client.hub.create(child)
        assert c.turn('Check scope', [])
        c._wait_snapshot()
        first = ui.user_item_text(model.requests[-1]['input'][0])
        menu = {item['name'] for item in client.hub.commands(child, c)}
        for name in ('outer', 'inner', 'child'):
            included = trusted and name != 'outer'
            assert (name + '_RULE' in first) == included
            assert (name + '_SKILL' in first) == included
            assert (name in menu) == included and (f'cmd-{name}' in menu) == included
            assert ('SKILL.md' in client.hub.expand(c, '/' + name)) == included
            assert client.hub.expand(c, f'/cmd-{name}') == (name + '_CMD' if included else f'/cmd-{name}')
        items = get(client, 'project-skills', folder=root)[1]['items']
        assert [item['name'] for item in items] == (['inner'] if trusted else [])
        for action in [dict(action='invocation', enabled=False), dict(action='delete', confirm=True)]:
            assert post(client, 'project-skills', folder=str(root), **outside, **action)[0] == 409
        assert path.read_bytes() == before and not system_trash.exists()


def test_skill_scope_and_updates(client, tmp_path, system_trash):
    root = client.hub.cwd
    folder = str(root)
    skill(auth.home(), 'personal', 'Only for the user', '.')
    shared = skill(root, 'review', 'Shared')
    local = skill(root, 'review', 'Override', '.freehand')
    raw = b'\xef\xbb\xbf---\r\nname: review\r\ndescription: >\r\n  Local review\r\n---\r\n# Body\r\n---\r\n'
    local.write_bytes(raw)
    action = 'project-skills'
    status, data = get(client, action, folder=folder)
    assert status == 200
    item, = data['items']
    assert item['path'] == str(local) and item['model_invocation']
    args = dict(folder=folder, name=item['name'], version=item['version'], path=item['path'])
    assert post(client, action, **args, action='delete')[0] == 400
    assert post(client, action, **dict(args, path=str(tmp_path)), action='delete', confirm=True)[0] == 409
    status, result = post(client, action, **args, action='invocation', enabled=False)
    assert status == 200
    assert local.read_bytes() == raw.replace(b'---\r\n#', b'disable-model-invocation: true\r\n---\r\n#')
    assert not get(client, action, folder=folder)[1]['items'][0]['model_invocation']
    assert post(client, action, **args, action='delete', confirm=True)[0] == 409
    args.update(result)
    assert post(client, action, **args, action='invocation', enabled=True)[0] == 200
    assert local.read_bytes() == raw
    item, = get(client, action, folder=folder)[1]['items']
    args.update(version=item['version'])
    session.set_trust(root, False)
    assert get(client, action, folder=folder)[1] == {'trusted': False, 'items': []}
    assert post(client, action, **args, action='delete', confirm=True)[0] == 409
    session.set_trust(root, True)
    assert post(client, action, **args, action='delete', confirm=True)[0] == 200
    assert (system_trash / 'review' / 'SKILL.md').read_bytes() == raw
    assert get(client, action, folder=folder)[1]['items'][0]['path'] == str(shared)


@pytest.mark.parametrize('name', ['a' * 40, 'b' * 41, 'build.docs', 'new'])
def test_only_callable_skills_can_be_made_manual(client, isolated_home, name):
    root = client.hub.cwd
    callable_name = name == 'a' * 40
    path = skill(root, name, 'Example')
    before = path.read_bytes()
    item, = get(client, 'project-skills', folder=root)[1]['items']
    code, _ = post(client, 'project-skills', folder=str(root), action='invocation', enabled=False, **item)
    if callable_name:
        assert code == 200 and str(path) not in session.context_block(root)
    else:
        assert code == 400 and path.read_bytes() == before
        assert str(path) in session.context_block(root)
    text = f'---\nname: {name}\ndisable-model-invocation: true\n---\n'
    personal = isolated_home / 'skills/example/SKILL.md'
    code, _ = post(client, 'skill', name='example', text=text)
    assert code == (200 if callable_name else 400)
    assert personal.exists() == callable_name
    if callable_name:
        c = client.hub.create(root)
        assert str(path) in client.hub.expand(c, '/' + name)
        path.unlink()
        assert str(personal) in client.hub.expand(c, '/' + name)
        assert str(personal) not in session.context_block(root)


def test_skill_name_follows_the_scanned_header_or_folder(client):
    for name in ('build.docs', 'x' * 41):
        assert post(client, 'skill', name=name, text='# No header')[0] == 400
    text = '\ufeff---\nname: audit-ok\n---\n'
    assert post(client, 'skill', name='build.docs', text=text)[0] == 200
    assert post(client, 'skill', name='build.docs', text='---\nname: bad.name\n---', replace=True)[0] == 400
    assert get(client, 'skills')[1]['items'][0]['text'] == text
    assert post(client, 'skill', name='build.docs', remove=True, confirm=True)[0] == 200


def test_skill_link_outside_the_project_is_not_listed(client, tmp_path):
    root = client.hub.cwd
    outside = skill(tmp_path / 'external', 'external', 'Outside')
    path = skill(root, 'plain', 'Plain')
    try:
        (path.parent.parent / 'linked').symlink_to(outside.parent, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f'cannot create directory symlinks: {exc}')
    item, = get(client, 'project-skills', folder=root)[1]['items']
    assert item['path'] == str(path)


def test_skill_header_boundaries(client):
    root = client.hub.cwd
    path = skill(root, 'plain', 'Plain')
    path.write_bytes(b'# Skill\n---\nbody')
    item, = get(client, 'project-skills', folder=root)[1]['items']
    assert item['name'] == 'plain'
    assert post(client, 'project-skills', folder=str(root), action='invocation', enabled=False, **item)[0] == 200
    assert path.read_bytes() == b'---\ndisable-model-invocation: true\n---\n# Skill\n---\nbody'
    path.write_bytes(b'---\nname: broken\n# no end')
    item, = get(client, 'project-skills', folder=root)[1]['items']
    assert post(client, 'project-skills', folder=str(root), action='invocation', enabled=True, **item)[0] == 409
    assert path.read_bytes() == b'---\nname: broken\n# no end'


def test_project_skill_controls(client, chrome_page, monkeypatch, system_trash):
    root, page = client.hub.cwd, chrome_page
    first = skill(root, 'code-review', '审查代码质量、测试覆盖及潜在问题，检查每一处修改是否符合项目约定。')
    skill(root, 'testing', '执行项目测试并分析失败原因')
    skill(root, 'release', '发布前检查版本号和构建', '.freehand', 'disable-model-invocation: true\n')
    (first.parent / 'notes.txt').write_text('resource')
    opened, copied = [], []
    monkeypatch.setattr(workbench, 'open_folder', opened.append)
    monkeypatch.setattr(project_skills, 'copy_folder', copied.append)
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !!view.cwd')
    select(page)
    requests = "performance.getEntriesByType('resource').filter(r=>r.name.includes('/workbench/project-skills'))"
    assert page.eval(f'{requests}.length') == 0
    click(page, '.skills-toggle')
    page.wait_for("document.querySelectorAll('.project-skill').length === 3")
    assert page.eval("[...document.querySelectorAll('.project-skill input')].map(b=>b.checked)") == [True, True, False]
    assert page.eval("[...document.querySelectorAll('.project-skill:first-child button')].map(b=>b.title)") == [
        '打开文件夹', '复制文件夹', '删除']
    assert page.eval("!document.querySelector('.project-skill span[title]')")
    page.eval("document.querySelector('.rule-toggle').scrollIntoView({block: 'end'})")
    review_screenshots(page, 'project-skills')
    click(page, '.project-skill input')
    page.wait_for("!document.querySelector('.project-skills').inert")
    assert 'disable-model-invocation: true' in first.read_text(encoding='utf-8')
    click(page, '.project-skill button')
    page.wait_for("!document.querySelector('.project-skills').inert")
    click(page, '.project-skill button:nth-of-type(2)')
    page.wait_for("!document.querySelector('.project-skills').inert")
    assert opened == copied == [first.parent]
    click(page, '.skill-delete')
    assert 'code-review' in page.eval('dialog.innerText')
    click(page, 'dialog .btn:not(.danger)')
    assert first.exists()
    click(page, '.skill-delete')
    review_screenshots(page, 'skill-confirm')
    click(page, 'dialog .danger')
    page.wait_for("document.querySelectorAll('.project-skill').length === 2")
    assert (system_trash / 'code-review' / 'notes.txt').is_file()
    skill(root, 'docs', '编写项目文档')
    click(page, '.skills-refresh')
    page.wait_for("document.querySelector('.project-skills').innerText.includes('docs')")
    click(page, '.skills-toggle')
    assert page.eval("document.querySelector('.project-skills').hidden")
    assert not page.exceptions
