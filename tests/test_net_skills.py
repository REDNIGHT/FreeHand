"""Network skills use an offline GitHub archive, an isolated profile and a scripted model."""
from io import BytesIO
import json
import zipfile

import pytest

from browser_ui import click, review_screenshots
from test_web_project_panel import select as select_project
from freehand import net_skills, session
from freehand.extensions import turn_prompt
import test_web_workbench as web
from test_workspace_context import model as responses

client = web.client
chrome_page = web.chrome_page
model = responses
URL = 'https://github.com/example/ECC/tree/main'


def archive(files):
    stream = BytesIO()
    with zipfile.ZipFile(stream, 'w') as z:
        for name, body in files.items():
            z.writestr('ECC-main/' + name, body)
    stream.seek(0)
    return stream


@pytest.fixture()
def github(monkeypatch):
    files = {'skills/design/SKILL.md': '---\nname: web-design\ndescription: Design interfaces\n---\nPrivate text',
             'skills/design/scripts/sample.txt': 'assets', 'docs/zh/foo/SKILL.md': 'not included',
             'skills/net-review/SKILL.md': '---\ndescription: Review code\ndisable-model-invocation: true\n---\nReview'}

    def download(address, timeout):
        assert address == 'https://codeload.github.com/example/ECC/zip/main'
        return archive(files)

    monkeypatch.setattr(net_skills, 'urlopen', download)
    return files


def test_library_lifecycle_and_failed_sync_preserves_selection(client, isolated_home, github):
    def manage(action, status=200, **data):
        actual, body = client.request('/api/net-skills', dict(action=action, **data))
        assert actual == status, body
        return body

    library, = manage('add', url=URL)['libraries']
    assert library['name'] == 'ECC' and library['enabled'] == library['total'] == 2
    key = library['id']
    root = isolated_home / 'net-skills' / key
    assert (root / 'skills/design/scripts/sample.txt').read_text() == 'assets'
    project = str(client.hub.cwd)
    manage('toggle', id=key, enabled=True, status=400)
    manage('toggle', folder=project, id=key, enabled=True)
    index = net_skills._index(root, project)
    assert index.read_text() == '- web-design: Design interfaces (skills/design/SKILL.md)\n'
    assert not (root / 'docs').exists() and not session.skills(client.hub.cwd)
    manage('edit', id=key, name='Edited', description='Library')
    manage('select', folder=project, id=key, disabled_skills=['web-design'])
    assert not index.read_text()
    github['skills/python/SKILL.md'] = '---\ndescription: Test Python\n---\n'
    manage('update', id=key)
    updated, = manage('list', folder=project)['libraries']
    assert updated['enabled'] == 2 and updated['total'] == 3 and updated['name'] == 'Edited'
    assert json.loads((root / 'config.json').read_text())['projects'][project]['disabled_skills'] == ['web-design']
    assert 'Test Python' in index.read_text() and 'web-design' not in index.read_text()
    github.clear()
    manage('update', id=key, status=400)
    assert 'Test Python' in index.read_text()
    manage('remove', id='../outside', status=400)
    assert not manage('remove', id=key)['libraries'] and not root.exists()


def test_global_selection_limits_existing_projects_and_manual_calls(client, github, isolated_home, tmp_path):
    lib, = net_skills.manage(dict(action='add', url=URL))['libraries']
    key = lib['id']
    folder = isolated_home / 'net-skills' / key
    c = client.hub.controller(web.create(client))
    a, b = str(client.hub.cwd), str(tmp_path / 'other')

    def manage(action, project=None, **data):
        return net_skills.manage(dict(action=action, id=key, **data), project)

    for project in (a, b):
        manage('toggle', project, enabled=True)
        assert net_skills.indexes(project)
    manage('select', a, disabled_skills=['web-design'])
    lib, = manage('select', disabled_skills=['web-design'])['libraries']
    assert (lib['enabled'], lib['total']) == (1, 2)
    assert [s['name'] for s in manage('commands')['commands']] == ['net-review']
    assert client.hub.expand(c, '//web-design') == '//web-design'
    assert 'SKILL.md' in client.hub.expand(c, '//net-review')
    for project in (a, b):
        assert not net_skills.indexes(project) and not net_skills._index(folder, project).read_text()
        assert [s['name'] for s in manage('skills', project)['skills']] == ['net-review']
        lib, = manage('list', project)['libraries']
        assert lib['selected'] and lib['total'] == lib['enabled'] == 1
    manage('select', a, disabled_skills=[])
    manage('select', disabled_skills=['web-design', 'net-review'])
    manage('update')
    assert not manage('skills', b)['skills'] and not manage('commands')['commands']
    assert len(manage('skills')['skills']) == 2
    assert not any(s['enabled'] for s in manage('skills')['skills'])
    manage('select', disabled_skills=[])
    assert not net_skills.indexes(a) and net_skills.indexes(b)
    assert 'SKILL.md' in client.hub.expand(c, '//web-design')


def test_sources_and_safe_extraction(tmp_path):
    assert net_skills._source('https://github.com/example/ECC') == (
        'https://codeload.github.com/example/ECC/zip/HEAD', '', 'ECC')
    for url in ('file:///foo', 'https://other.org/example/ECC', 'https://github.com/../ECC'):
        with pytest.raises(ValueError):
            net_skills._source(url)
    files = {'pkg/nested/one/SKILL.md': 'one', 'pkg/nested/one/../../outside': 'bad'}
    with zipfile.ZipFile(archive(files)) as z, pytest.raises(ValueError):
        net_skills._extract(z, 'pkg/nested', tmp_path / 'skills')
    assert not (tmp_path / 'outside').exists()


def test_manual_skills_global_and_automatic_skills_per_project(client, github, model, isolated_home, tmp_path):
    lib, = net_skills.manage(dict(action='add', url=URL + '/skills', description='Design work'))['libraries']
    key = lib['id']
    project = str(client.hub.cwd)
    one, two = web.create(client), web.create(client)
    c = client.hub.controller(one)
    other = tmp_path / 'other'
    other.mkdir()
    separate = session.create(other, interactive=True, web=True).name
    worktree = session.create(other, interactive=True, web=True, worktree={'project': project, 'branch': 'dev'}).name

    def toggle(enabled):
        net_skills.manage(dict(action='toggle', id=key, enabled=enabled), project)

    def commands(sid):
        return {x['name'] for x in client.request(f'/api/commands?session={sid}')[1]['commands']}

    def turn():
        before = c.agent.prompt
        assert c.turn('Continue', [])
        c._wait_snapshot()
        assert c.agent.prompt == before and '<net_skills>' not in json.dumps(model.requests[-1]['input'])
        return model.requests[-1]['instructions']

    no_project = web.create(client, no_project=True)
    for sid in (one, two, worktree, separate, no_project):
        assert not {'net-review', 'web-design'} & commands(sid)
        expanded = client.hub.expand(client.hub.controller(sid), '//web-design')
        assert 'skills/design/SKILL.md' in expanded.replace('\\', '/')
    assert '<net_skills>' not in turn()
    toggle(True)
    for sid in (one, two, web.create(client), worktree):
        assert 'Design work' in turn_prompt._network_skills(client.hub.controller(sid))
    for sid in (separate, no_project):
        assert not turn_prompt._network_skills(client.hub.controller(sid))
    net_skills.manage(dict(action='toggle', id=key, enabled=True), str(other))
    assert 'skills/net-review/SKILL.md' in client.hub.expand(c, 'Use //net-review here').replace('\\', '/')
    prompt = turn()
    assert 'Design work' in prompt and 'INDEX-' in prompt
    assert 'web-design' not in prompt and 'Private text' not in prompt
    local = isolated_home / 'skills' / 'net-review' / 'SKILL.md'
    local.parent.mkdir(parents=True)
    local.write_text('---\nname: net-review\n---\n')
    assert str(local) in client.hub.expand(c, '/net-review')
    net_skills.manage(dict(action='select', id=key, disabled_skills=['web-design']), project)
    assert 'web-design' not in commands(one) and 'web-design' not in commands(worktree)
    assert client.hub.expand(c, '/web-design') == '/web-design'
    mixed = {}
    result = client.hub.expand(c, '/net-review local //net-review remote', mixed)
    assert str(local) in result and str(isolated_home / 'net-skills' / key) in result
    assert mixed == {'kinds': {'net-review': 'skill', '/net-review': 'skill'}}
    assert 'skills/design/SKILL.md' in client.hub.expand(c, '//web-design').replace('\\', '/')
    assert not turn_prompt._network_skills(client.hub.controller(worktree))
    assert 'web-design' in net_skills._index(isolated_home / 'net-skills' / key, str(other)).read_text()
    assert '<net_skills>' not in turn()
    toggle(False)
    net_skills.manage(dict(action='select', id=key, disabled_skills=[]), project)
    assert '<net_skills>' not in turn()


def test_network_skill_qualification_and_literals(client, github, isolated_home):
    c = client.hub.controller(web.create(client))
    lib, = net_skills.manage(dict(action='add', url=URL))['libraries']
    samples = ['https://web-design', 'see `//web-design`', '<q>//web-design</q>', '// web-design',
               '```js\n//web-design\n```', '///web-design', 'path//web-design', '//web-design/more/path']
    for text in samples:
        assert client.hub.expand(c, text) == text
    invocation = {}
    assert 'SKILL.md' in client.hub.expand(c, '//web-design here', invocation)
    assert invocation == {'name': '/web-design', 'kind': 'skill'}
    net_skills.manage(dict(action='add', name='Other library', url=URL + '/skills'))
    status, data = client.request('/api/net-skills', dict(action='commands'))
    assert status == 200 and {cmd['name'] for cmd in data['commands']} == {
        'ECC/web-design', 'ECC/net-review', 'Other-library/web-design', 'Other-library/net-review'}
    assert client.hub.expand(c, '//web-design') == '//web-design'
    first = str(isolated_home / 'net-skills' / lib['id'])
    assert first in client.hub.expand(c, '//ECC/web-design')
    assert first not in client.hub.expand(c, '//other-library/web-design')


def test_select_skills_then_enable_in_drawer(client, chrome_page, github):
    p = chrome_page
    one = web.create(client)
    session.set_title(client.hub.controller(one).dir, '界面设计与开发')
    for name, description in [('api-design', 'Design REST APIs and response formats'),
                              ('python-testing', 'Write Python tests with pytest'),
                              ('frontend-patterns', 'Build accessible, responsive interfaces')]:
        github[f'skills/{name}/SKILL.md'] = f'---\ndescription: {description}\n---\n'
    web.start(p, client, one)
    select_project(p)
    click(p, '[data-panel=projectSkills]')
    p.wait_for("!!document.querySelector('.net-panel > button')")
    click(p, '.net-panel > button')
    p.wait_for("!!document.querySelector('.net-add')")
    p.eval("document.querySelector('.net-add').click()")
    p.eval(f"document.querySelector('.net-editor input').value = '{URL}';"
           "document.querySelector('.net-editor textarea').value = '前端设计、接口开发、代码审查和自动化测试';"
           "document.querySelector('.net-editor .ink').click()")
    p.wait_for("!!document.querySelector('.net-library')")
    p.eval("freehandNetSkills.load()")
    p.wait_for("freehandNetSkills.commands?.length === 5")
    click(p, '.net-library .net-manage')
    p.wait_for("document.querySelectorAll('.net-list label').length === 5")
    p.eval("[...document.querySelectorAll('.net-list label')].find(l => l.textContent.includes('api-design'))"
           ".querySelector('input').click()")
    review_screenshots(p, 'net-skills-global-picker')
    click(p, '.net-editor .ink')
    p.wait_for("document.querySelector('.net-library')?.textContent.includes('4 / 5')")
    review_screenshots(p, 'net-skills-settings')
    p.eval("document.querySelector('.settings-close').click()")
    p.wait_for("document.querySelector('.net-panel')?.textContent.includes('4 / 4')")
    assert not p.eval("document.querySelector('.net-panel input').checked")
    assert p.eval("freehandNetSkills.commands === null")
    assert p.eval("document.querySelector('.net-panel').textContent.includes('// 手动调用')")
    click(p, '.net-panel input')
    p.wait_for("!document.querySelector('.net-panel').inert")
    p.eval("document.querySelector('.net-manage').click()")
    p.wait_for("document.querySelectorAll('.net-list label').length === 4")
    assert not p.eval("document.querySelector('.net-list').textContent.includes('api-design')")
    p.eval("const searchSkills = document.querySelector('.net-editor input[type=search]');"
           "searchSkills.value = 'net-review'; searchSkills.dispatchEvent(new Event('input'));"
           "document.querySelector('.net-editor input[type=checkbox]').click();"
           "searchSkills.value = ''; searchSkills.dispatchEvent(new Event('input'))")
    review_screenshots(p, 'net-skills-picker')
    p.eval("document.querySelector('.net-editor .ink').click()")
    p.wait_for("document.querySelector('.net-panel')?.textContent.includes('3 / 4')")
    assert p.eval("document.querySelector('.net-panel input').checked")
    review_screenshots(p, 'net-skills-project')
    p.eval(f"void openSession('{one}')")
    p.wait_for(f"view.session === '{one}' && view.commands.length > 0")
    p.eval("input.focus(); input.value = '/'; suggest()")
    assert p.eval("!view.popupItems.some(i => i.key === '/net-review') && freehandNetSkills.commands === null")
    p.eval("input.value = '//'; void suggest()")
    p.wait_for("view.popupItems.some(item => item.key === '//net-review')")
    assert p.eval("view.popupItems.every(item => item.key.startsWith('//') && item.detail.includes('[ECC]'))")
    assert p.eval("view.popupItems.length === 4 && !view.popupItems.some(item => item.key === '//api-design')")
    review_screenshots(p, 'net-skills-completion')
    p.eval("input.value = '使用 //net-re'; suggest()")
    assert p.eval("view.popupItems.map(item => item.key)") == ['//net-review']
    p.eval("view.popupPick(view.popupItems[0]); grow()")
    assert p.eval("input.value === '使用 //net-review ' && !$('command-marks').hidden")
    assert p.eval("messageText('text', '//net-review', {name:'/net-review',kind:'skill'})"
                  ".querySelector('.reference').textContent") == '//net-review'
    p.eval("input.value = 'https://net-re'; suggest()")
    assert p.eval("$('popup').hidden")
    p.eval("hidePopup(); setInput('')")
    p.eval("freehandPanels.openPanel('sessionInfo')")
    p.wait_for("!!document.querySelector('.session-info')")
    assert not p.eval("!!document.querySelector('.session-info .net-panel')")
    assert not p.exceptions
