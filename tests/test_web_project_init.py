"""An explicit project action in the new-conversation composer, with no implicit first send."""
import json
import shutil

import pytest

from browser_ui import click, review_screenshots
from freehand import hgflow, server, session
from test_project_init import setup_repo as initial_files
from test_web_e2e import chrome_page as browser
from test_workbench import client as project, git
from test_workspace_context import model as responses

client = project
chrome_page = browser
setup_repo = initial_files
model = responses


def show(page, client):
    page.set_viewport(1380, 825)
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('!!view.overview && !!window.freehandNewSession && !!view.cwd')
    assert page.eval('freehandNewSession(true)') == {}
    page.eval("freehandLanguage('zh'); setInput('请帮我整理项目结构'); grow()")


def fill(page, name, text):
    page.eval(f"dialog.querySelector('[name={name}]').select()")
    page.call('Input.insertText', {'text': text})


@pytest.mark.parametrize('tool', ['git', 'hg'])
def test_create_project_in_place(client, setup_repo, chrome_page, model, tool):
    if not shutil.which(tool):
        pytest.skip(f'No {tool} installed')
    page, folder = chrome_page, setup_repo
    show(page, client)
    page.wait_for("!!$('project-init') && !$('model').hidden")
    assert page.eval("$('project-init').getBoundingClientRect().left === $('composer').getBoundingClientRect().left")
    assert page.eval("$('checkout-draft').hidden && !view.session")
    if tool == 'git':
        review_screenshots(page, 'project-init-button')
    click(page, '#project-init')
    assert page.eval("!dialog.querySelector('[name=empty]').checked")
    click(page, '.init-form .btn:not(.ink)')
    assert [p.name for p in folder.iterdir()] == ['notes.txt']
    click(page, '#project-init')
    if tool == 'hg' and shutil.which('git'):
        click(page, '.init-options [value=hg]')
    assert page.eval("dialog.querySelector('[name=branch]').value") == ('development' if tool == 'git' else 'default')
    fill(page, 'branch', 'trunk')
    if tool == 'hg':
        assert page.eval("dialog.querySelector('[name=withBookmark]').disabled")
        click(page, '.init-form [name=empty]')
        click(page, '.init-form [name=withBookmark]')
        fill(page, 'bookmark', 'preview')
    review_screenshots(page, 'project-init-' + tool)
    assert not (folder / ('.' + tool)).exists()
    click(page, '.init-form .ink')
    page.wait_for("!dialog.open && document.querySelector('.draft-summary [name=branch]')?.value === 'trunk'",
                  timeout=45)
    assert page.eval("!view.session && !$('project-init') && input.value === '请帮我整理项目结构'")
    assert not model.requests and not client.hub.controllers and not page.exceptions
    assert (folder / 'notes.txt').read_text() == 'existing project file'
    assert not page.eval("document.querySelector('.draft-branches')")
    if tool == 'hg':
        assert hgflow.current(folder)['bookmark'] == 'preview'
    else:
        assert git(folder, 'status', '--porcelain').strip() == '?? notes.txt'
        assert git(folder, 'rev-list', '--all', '--count').strip() == '0'
    review_screenshots(page, 'project-ready-' + tool)


def test_single_tool_narrow_and_confirm_trust(client, setup_repo, chrome_page, model, monkeypatch):
    page = chrome_page
    session.set_trust(setup_repo, False)
    which = shutil.which
    monkeypatch.setattr(shutil, 'which', lambda cmd, *a, **kw: None if cmd == 'hg' else which(cmd, *a, **kw))
    show(page, client)
    page.set_viewport(340, 530)
    assert page.eval("$('project-init').textContent.includes('Git')")
    assert page.eval("$('composer-tools').scrollWidth <= $('composer-tools').clientWidth")
    click(page, '#project-init')
    assert page.eval("!dialog.querySelector('.init-options') && !dialog.querySelector('[name=trust]').checked")
    assert page.eval("dialog.scrollWidth <= dialog.clientWidth")
    click(page, '.init-form .ink')
    assert page.eval('dialog.open') and not (setup_repo / '.git').exists()
    click(page, '.init-form [name=trust]')
    fill(page, 'branch', 'bad..name')
    click(page, '.init-form .ink')
    page.wait_for("!!dialog.querySelector('.wb-error')?.textContent")
    assert not (setup_repo / '.git').exists()
    fill(page, 'branch', 'demo')
    click(page, '.init-form .ink')
    page.wait_for("!dialog.open && document.querySelector('.draft-summary [name=branch]')?.value === 'demo'")
    assert session.trust(setup_repo) is True and not model.requests and not page.exceptions


def test_switch_project_closes_initializer(client, setup_repo, chrome_page, tmp_path, model):
    page, second = chrome_page, tmp_path / 'second'
    second.mkdir()
    client.hub.list_project(second, True)
    show(page, client)
    click(page, '#project-init')
    page.eval(f'openFolder({json.dumps(str(second))})')
    page.wait_for("!dialog.open && !!$('project-init')")
    page.eval('openFolder(null)')
    page.wait_for("!$('project-init') && view.cwd === null")
    assert not list(second.iterdir()) and not (setup_repo / '.git').exists()
    assert not model.requests and not page.exceptions
