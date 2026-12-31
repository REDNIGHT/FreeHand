"""Project-only skills use disposable folders, a simulated clipboard and a private Trash."""

from browser_ui import click, review_screenshots
from freehand import project_skills, server, session, workbench
from freehand.runtime import auth
from test_web_project_panel import chrome_page as browser, select
from test_workbench import client as fixture, get, post

client = fixture
chrome_page = browser


def skill(root, name, description, source='.agents', extra=''):
    path = root / source / 'skills' / name / 'SKILL.md'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'---\nname: {name}\ndescription: {description}\n{extra}---\n# {name}\n', encoding='utf-8')
    return path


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


def test_skill_header_and_link_boundaries(client, tmp_path):
    root = client.hub.cwd
    outside = skill(tmp_path / 'external', 'external', 'Outside')
    path = skill(root, 'plain', 'Plain')
    path.write_bytes(b'# Skill\n---\nbody')
    try:
        (path.parent.parent / 'linked').symlink_to(outside.parent, target_is_directory=True)
    except OSError:
        pass  # Windows may not allow directory links.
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
