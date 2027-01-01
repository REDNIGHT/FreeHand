"""Network skills use an offline GitHub archive, an isolated profile and a scripted model."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
from threading import Event
import zipfile

import pytest

from browser_ui import click, key, review_screenshots
from test_web_project_panel import select as select_project
from freehand import net_skills, session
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


def test_library_lifecycle_and_failed_sync_preserves_cache(client, isolated_home, github):
    def manage(action, status=200, **data):
        actual, body = client.request('/api/net-skills', dict(action=action, **data))
        assert actual == status, body
        return body

    library, = manage('add', url=URL)['libraries']
    assert library['name'] == 'ECC' and library['total'] == 2 and library['enabled']
    key = library['id']
    root = isolated_home / 'net-skills' / key
    assert (root / 'skills/design/scripts/sample.txt').read_text() == 'assets'
    assert not (root / 'docs').exists() and not session.skills(client.hub.cwd)
    assert json.loads((root / 'config.json').read_text()) == dict(name='ECC', url=URL, description='', enabled=True)
    for action in ('toggle', 'skills', 'select'):
        manage(action, id=key, folder=str(client.hub.cwd), status=400)
    manage('activate', id=key, enabled='false', status=400)
    manage('activate', id=key, enabled=False)
    assert not manage('commands')['commands']
    assert not json.loads((root / 'config.json').read_text())['enabled']
    assert (root / 'skills/design/scripts/sample.txt').read_text() == 'assets'
    manage('edit', id=key, name='Edited', description='Library')
    github['skills/python/SKILL.md'] = '---\ndescription: Test Python\n---\n'
    updated, = manage('update', id=key)['libraries']
    assert updated == dict(id=key, name='Edited', description='Library', total=3, url=URL, enabled=False)
    assert not list(root.glob('INDEX*'))
    github.clear()
    manage('update', id=key, status=400)
    assert not manage('commands')['commands']
    manage('activate', id=key, enabled=True)
    assert {s['name'] for s in manage('commands')['commands']} == {'net-review', 'web-design', 'python'}
    manage('remove', id='../outside', status=400)
    assert not manage('remove', id=key)['libraries'] and not root.exists()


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


def test_network_skills_only_enter_requests_when_invoked(client, github, model, isolated_home, tmp_path):
    lib, = net_skills.manage(dict(action='add', url=URL + '/skills', description='Design work'))['libraries']
    key = lib['id']
    project = str(client.hub.cwd)
    one, two = web.create(client), web.create(client)
    c = client.hub.controller(one)
    other = tmp_path / 'other'
    other.mkdir()
    separate = session.create(other, interactive=True, web=True).name
    worktree = session.create(other, interactive=True, web=True, worktree={'project': project, 'branch': 'dev'}).name

    def commands(sid):
        return {x['name'] for x in client.request(f'/api/commands?session={sid}')[1]['commands']}

    no_project = web.create(client, no_project=True)
    for sid in (one, two, worktree, separate, no_project):
        assert not {'net-review', 'web-design'} & commands(sid)
        expanded = client.hub.expand(client.hub.controller(sid), '//web-design')
        assert 'skills/design/SKILL.md' in expanded.replace('\\', '/')
    assert c.turn('Continue', [])
    c._wait_snapshot()
    ordinary = json.dumps(model.requests[-1])
    assert all(word not in ordinary for word in ('<net_skills>', 'Design work', 'web-design', key))
    assert c.turn(client.hub.expand(c, 'Use //net-review here'), [])
    c._wait_snapshot()
    manual = model.requests[-1]
    assert 'skills/net-review/SKILL.md' in json.dumps(manual['input']).replace('\\', '/')
    assert '<net_skills>' not in manual['instructions'] and 'Design work' not in manual['instructions']
    local = isolated_home / 'skills' / 'net-review' / 'SKILL.md'
    local.parent.mkdir(parents=True)
    local.write_text('---\nname: net-review\n---\n')
    assert str(local) in client.hub.expand(c, '/net-review')
    assert 'web-design' not in commands(one) and 'web-design' not in commands(worktree)
    assert client.hub.expand(c, '/web-design') == '/web-design'
    mixed = {}
    result = client.hub.expand(c, '/net-review local //net-review remote', mixed)
    assert str(local) in result and str(isolated_home / 'net-skills' / key) in result
    assert mixed == {'kinds': {'net-review': 'skill', '/net-review': 'skill'}}
    assert 'skills/design/SKILL.md' in client.hub.expand(c, '//web-design').replace('\\', '/')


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
    net_skills.manage(dict(action='activate', id=lib['id'], enabled=False))
    assert client.hub.expand(c, '//ECC/web-design') == '//ECC/web-design'
    assert {cmd['name'] for cmd in net_skills.commands()} == {'web-design', 'net-review'}
    expanded = client.hub.expand(c, '//web-design')
    assert 'SKILL.md' in expanded and first not in expanded


def test_same_library_duplicate_names_expand_to_the_selected_package(client, github):
    github.clear()
    github['skills/docs/SKILL.md'] = '---\nname: Summarize\ndescription: Docs\n---\n'
    github['skills/mail/SKILL.md'] = '---\nname: summarize\ndescription: Mail\ndisable-model-invocation: true\n---\n'
    github['skills/docs.zh/SKILL.md'] = github['skills/mail/SKILL.md'].replace('Mail', 'Notes')
    net_skills.manage(dict(action='add', url=URL))
    c = client.hub.controller(web.create(client))
    menu = client.request('/api/net-skills', dict(action='commands'))[1]['commands']
    tokens = {item['description'].split()[-1]: item['name'] for item in menu}
    assert len({name.lower() for name in tokens.values()}) == 3
    for label, folder in [('Docs', 'docs'), ('Mail', 'mail'), ('Notes', 'docs.zh')]:
        result = client.hub.expand(c, '//' + tokens[label] + ' check')
        assert f'/skills/{folder}/SKILL.md' in result.replace('\\', '/')
    assert client.hub.expand(c, '//summarize') == '//summarize'
    visible, = net_skills.commands(for_model=True)
    assert visible['name'] == tokens['Docs'] and Path(visible['path']).parent.name == 'docs'


def test_overlapping_updates_serialize_per_library(isolated_home, github, monkeypatch):
    first, = net_skills.manage(dict(action='add', url=URL, name='First'))['libraries']
    _, other = net_skills.manage(dict(action='add', url=URL, name='Other'))['libraries']
    started, retry, release = Event(), Event(), Event()
    asset = 'skills/design/scripts/sample.txt'
    root = isolated_home / 'net-skills' / first['id']
    github[asset] = 'OLD'

    def download(address, timeout):
        data = archive(github)
        if not started.is_set():
            started.set()
            assert release.wait(10)
        return data

    def update_again():
        retry.set()
        net_skills.manage(dict(action='update', id=first['id']))

    monkeypatch.setattr(net_skills, 'urlopen', download)
    with ThreadPoolExecutor(max_workers=2) as pool:
        slow = pool.submit(net_skills.manage, dict(action='update', id=first['id']))
        try:
            assert started.wait(5)
            github[asset] = 'LATEST'
            latest = pool.submit(update_again)
            assert retry.wait(5)
            net_skills.manage(dict(action='update', id=other['id']))
            net_skills.manage(dict(action='activate', id=first['id'], enabled=False))
            net_skills.manage(dict(action='edit', id=first['id'], name='Edited'))
            assert not latest.done()
        finally:
            release.set()
        slow.result()
        latest.result()
    assert (root / asset).read_text() == 'LATEST'
    saved = json.loads((root / 'config.json').read_text())
    assert saved['name'] == 'Edited' and not saved['enabled']


def test_broken_library_does_not_fail_healthy_changes(client, isolated_home, github):
    good, = net_skills.manage(dict(action='add', url=URL, name='A'))['libraries']
    _, broken = net_skills.manage(dict(action='add', url=URL, name='B'))['libraries']
    cache = isolated_home / 'net-skills'
    bad = cache / broken['id'] / 'config.json'
    original = bad.read_bytes()
    for raw in (b'{', b'[]'):
        bad.write_bytes(raw)
        status, state = client.request('/api/net-skills', dict(action='activate', id=good['id'], enabled=False))
        assert status == 200 and state['libraries'] == [dict(good, enabled=False)]
        error, = state['errors']
        assert error['id'] == broken['id'] and error['error']
        assert not json.loads((cache / good['id'] / 'config.json').read_text())['enabled']
        assert client.request('/api/net-skills', dict(action='commands')) == (200, {'commands': []})
        net_skills.manage(dict(action='activate', id=good['id'], enabled=True))
        assert {cmd['name'] for cmd in net_skills.commands()} == {'web-design', 'net-review'}
        assert bad.read_bytes() == raw
    bad.write_bytes(original)
    assert net_skills.manage(dict(action='list'))['libraries'] == [good, broken]


def test_slow_library_add_stays_open_and_retries_once(client, chrome_page, github, monkeypatch):
    p = chrome_page
    started, release = Event(), Event()
    calls = []

    def download(address, timeout):
        calls.append(address)
        started.set()
        assert release.wait(15)
        if len(calls) == 1:
            raise ValueError('Offline test failure')
        return archive(github)

    monkeypatch.setattr(net_skills, 'urlopen', download)
    web.start(p, client, web.create(client))
    p.eval("freehandNetSkills.load()")
    p.eval("void openSettings('netSkills')")
    p.wait_for("!!document.querySelector('.net-add')")
    click(p, '.net-add')
    p.eval(f"document.querySelector('.net-editor input').value = '{URL}'")
    for attempt in (1, 2):
        started.clear()
        release.clear()
        try:
            click(p, '.net-editor .ink')
            assert started.wait(5)
            assert p.eval("[...document.querySelectorAll('.net-editor button')].every(b => b.disabled)")
            p.eval("document.querySelector('.net-editor button').click()")
            assert p.eval("!!document.querySelector('.net-editor[open] .ink:disabled')")
            key(p, 'Escape')
            assert p.eval("!!document.querySelector('.net-editor[open] .ink:disabled')")
            for event in ('mousePressed', 'mouseReleased'):
                p.call('Input.dispatchMouseEvent', dict(type=event, x=5, y=5, button='left', clickCount=1))
            assert p.eval("!!document.querySelector('.net-editor[open] .ink:disabled')")
            if attempt == 1:
                review_screenshots(p, 'net-saving')
            else:
                # The settings dialog can also be closed by its host, without a Cancel click.
                p.eval("dialog.close()")
                p.wait_for("!document.querySelector('.net-editor')")
                p.eval("void openSettings('netSkills')")
                p.wait_for("!!document.querySelector('.net-settings .empty')")
        finally:
            release.set()
        if attempt == 1:
            p.wait_for("document.querySelector('.net-editor .net-error')?.innerText === 'Offline test failure'")
            assert p.eval("document.querySelector('.net-editor input').value") == URL
            assert not net_skills.manage(dict(action='list'))['libraries']
    p.wait_for("freehandNetSkills.commands === null")
    assert p.eval("!!document.querySelector('.net-toggle input:checked')")
    assert len(calls) == 2 and len(net_skills.manage(dict(action='list'))['libraries']) == 1
    click(p, '.settings-close')
    p.eval("input.focus(); input.value = '//'; void suggest()")
    p.wait_for("view.popupItems.some(i => i.key === '//web-design')")
    p.eval("void openSettings('netSkills')")
    p.wait_for("document.querySelectorAll('.net-library').length === 1")
    assert p.eval("document.querySelector('.net-toggle input').checked") and not p.exceptions


def test_library_errors_are_visible_in_settings_and_clear_on_retry(client, chrome_page, github, isolated_home):
    p = chrome_page
    lib, = net_skills.manage(dict(action='add', url=URL))['libraries']
    bad = isolated_home / 'net-skills' / ('b' * 32) / 'config.json'
    bad.parent.mkdir()
    bad.write_bytes(b'{')
    web.start(p, client, web.create(client))
    p.eval("void openSettings('netSkills')")
    p.wait_for("!!document.querySelector('.net-settings')?.innerText")
    assert p.eval(f"document.querySelector('.net-settings').innerText.includes('{bad.parent.name}')")
    github.clear()
    update = '.net-library button:nth-child(2)'
    click(p, update)
    p.wait_for("!!document.querySelector('.net-library .net-error')?.innerText")
    assert p.eval("""(() => { const el = document.querySelector('.net-library .net-error');
        const r = el.getBoundingClientRect(); return el.contains(document.elementFromPoint(r.x+4, r.y+4)) })()""")
    assert (isolated_home / 'net-skills' / lib['id'] / 'skills/design/scripts/sample.txt').read_text() == 'assets'
    review_screenshots(p, 'net-library-error')
    github['skills/new/SKILL.md'] = 'retry'
    click(p, update)
    p.wait_for("!!document.querySelector('.net-library button:nth-child(2):enabled')")
    assert [cmd['name'] for cmd in net_skills.commands()] == ['new']
    assert not p.eval("document.querySelector('.net-library .net-error')?.innerText")
    assert bad.read_bytes() == b'{' and not p.exceptions


def test_library_settings_and_double_slash_without_project_controls(client, chrome_page, github):
    p = chrome_page
    one = web.create(client)
    session.set_title(client.hub.controller(one).dir, '界面设计与开发')
    for name, description in [('api-design', 'Design REST APIs and response formats'),
                              ('python-testing', 'Write Python tests with pytest'),
                              ('frontend-patterns', 'Build accessible, responsive interfaces')]:
        github[f'skills/{name}/SKILL.md'] = f'---\ndescription: {description}\n---\n'
    web.start(p, client, one)
    select_project(p)
    assert not p.eval("!!document.querySelector('[data-panel=projectSkills]')")
    review_screenshots(p, 'project')
    p.eval("void openSettings('netSkills')")
    p.wait_for("!!document.querySelector('.net-add')")
    p.eval("document.querySelector('.net-add').click()")
    p.eval(f"document.querySelector('.net-editor input').value = '{URL}';"
           "document.querySelector('.net-editor textarea').value = '前端设计、接口开发、代码审查和自动化测试';"
           "document.querySelector('.net-editor .ink').click()")
    p.wait_for("!!document.querySelector('.net-library')")
    assert p.eval("document.querySelector('.net-library').textContent.includes('5 个技能')")
    assert p.eval("[...document.querySelectorAll('.net-library button')].map(b => b.textContent)") == [
        '编辑', '更新', '移除']
    assert p.eval("document.querySelector('.net-toggle input').checked")
    p.eval("freehandNetSkills.load()")
    p.wait_for("freehandNetSkills.commands?.length === 5")
    click(p, '.net-toggle input')
    p.wait_for("!!document.querySelector('.net-toggle input:not(:checked):enabled')")
    assert p.eval("freehandNetSkills.commands === null")
    p.eval("freehandNetSkills.load()")
    p.wait_for("freehandNetSkills.commands?.length === 0")
    assert client.hub.expand(client.hub.controller(one), '//web-design') == '//web-design'
    click(p, '.net-toggle input')
    p.wait_for("!!document.querySelector('.net-toggle input:checked:enabled')")
    github.clear()
    github['skills/layout/SKILL.md'] = '---\ndescription: Layout\n---\n'
    click(p, '.net-add')
    p.eval(f"document.querySelector('.net-editor input').value = '{URL}/skills';"
           "document.querySelectorAll('.net-editor input')[1].value = 'UI Design';"
           "document.querySelector('.net-editor textarea').value = '界面布局与排版';"
           "document.querySelector('.net-editor .ink').click()")
    p.wait_for("document.querySelectorAll('.net-toggle input:checked').length === 2")
    click(p, '.net-library:last-child .net-toggle input')
    p.wait_for("!!document.querySelector('.net-library:last-child input:not(:checked):enabled')")
    assert p.eval("document.querySelectorAll('.net-library:last-child button:enabled').length === 3")
    review_screenshots(p, 'net-skills-settings')
    p.eval("document.querySelector('.settings-close').click()")
    p.eval(f"void openSession('{one}')")
    p.wait_for(f"view.session === '{one}' && view.commands.length > 0")
    p.eval("input.focus(); input.value = '/'; suggest()")
    assert p.eval("!view.popupItems.some(i => i.key === '/net-review') && freehandNetSkills.commands === null")
    p.eval("input.value = '//'; void suggest()")
    p.wait_for("view.popupItems.some(item => item.key === '//net-review')")
    assert p.eval("view.popupItems.every(item => item.key.startsWith('//') && item.detail.includes('[ECC]'))")
    assert p.eval("view.popupItems.length === 5 && view.popupItems.some(item => item.key === '//api-design')")
    review_screenshots(p, 'net-skills-completion')
    lib = next(item for item in net_skills.manage({'action': 'list'})['libraries'] if item['enabled'])
    net_skills.manage(dict(action='activate', id=lib['id'], enabled=False))
    click(p, '#dock .command-refresh')
    p.wait_for("!$('popup').hidden && !view.popupItems.length && freehandNetSkills.commands?.length === 0")
    net_skills.manage(dict(action='activate', id=lib['id'], enabled=True))
    click(p, '#dock .command-refresh')
    p.wait_for("view.popupItems.length === 5 && input.value === '//' && document.activeElement === input")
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
