"""Exercise the left check and hover-only directional controls in the real Remotes tab."""
from browser_ui import click, key, review_screenshots
import test_remote_choices as fixtures
import test_web_e2e as e2e
from test_web_workbench import start
from test_workbench import create, git

project = fixtures.project
client = fixtures.client
repo = fixtures.repo
chrome_page = e2e.chrome_page


def open_remotes(page, client):
    start(page, client, create(client))
    page.eval("freehandLanguage('zh')")
    page.eval("freehandPanels.openPanel('git', {tab: 'Remotes'})")
    page.wait_for("document.querySelectorAll('.remote-entry').length === 2", 30)


def hover(page, name):
    x, y = page.eval(f'''(() => {{
      const r = document.querySelector('.remote-entry[data-name={name}] .remote-alias').getBoundingClientRect();
      return [r.x + 5, r.y + 5];
    }})()''')
    page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': x, 'y': y})


def check_idle_rows(page, checked=None):
    page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': 5, 'y': 5})
    page.wait_for("""[...document.querySelectorAll('.remote-tools button')].every(b =>
      getComputedStyle(b).opacity === '0' && getComputedStyle(b).pointerEvents === 'none')""")
    assert page.eval("""[...document.querySelectorAll('.remote-both')]
      .filter(b => getComputedStyle(b).opacity === '1')
      .map(b => [b.closest('.remote-entry').dataset.name, b.querySelector('path').getAttribute('d') === ICONS.check])
    """) == ([[checked, True]] if checked else [])


def test_git_hover_choose_split_edit_and_restore(project, chrome_page):
    root, page = project.hub.cwd, chrome_page
    fixtures.git_targets.repo(root)
    fixtures.git_remotes(root)
    open_remotes(page, project)
    fork, origin = '.remote-entry[data-name=fork]', '.remote-entry[data-name=origin]'
    check_idle_rows(page)
    height = page.eval("document.querySelector('.remote-entry').offsetHeight")
    hover(page, 'fork')
    click(page, fork + ' .remote-push')
    page.wait_for("!!document.querySelector('[data-name=fork][data-selected=push]')")
    check_idle_rows(page)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.mainline-push')")
    assert not page.eval("!!document.querySelector('.mainline-pull')")
    key(page, 'Escape')
    hover(page, 'fork')
    click(page, fork + ' .remote-both')
    page.wait_for("!!document.querySelector('[data-name=fork][data-selected=both]')")
    check_idle_rows(page, 'fork')
    review_screenshots(page, 'remote-selected')
    hover(page, 'origin')
    page.wait_for("getComputedStyle(document.querySelector('[data-name=origin] .remote-edit')).opacity === '1'")
    assert page.eval("document.querySelector('[data-name=origin]').offsetHeight") == height
    review_screenshots(page, 'remote-hover')
    page.eval("window.copied = ''; navigator.clipboard.writeText = async value => { window.copied = value; }")
    click(page, origin + ' .remote-copy')
    page.wait_for("window.copied === 'https://code.example.org/upstream/Editor.git'")
    click(page, origin + ' .remote-pull')
    page.wait_for("!!document.querySelector('[data-name=fork][data-selected=push]')")
    assert page.eval("!!document.querySelector('[data-name=origin][data-selected=pull]')")
    check_idle_rows(page)
    x = page.eval("document.querySelector('[data-name=origin] .remote-pull').getBoundingClientRect().x")
    review_screenshots(page, 'remote-split-panel')
    hover(page, 'origin')
    page.wait_for("""[...document.querySelectorAll('[data-name=origin] .remote-tools button')]
      .every(b => getComputedStyle(b).opacity === '1')""")
    assert page.eval("document.querySelector('[data-name=origin] .remote-pull').getBoundingClientRect().x") == x
    assert page.eval("document.querySelector('[data-name=origin] .remote-pull').getAttribute('aria-pressed')") == 'true'
    review_screenshots(page, 'remote-split-hover')
    check_idle_rows(page)
    click(page, '.merge-target')
    page.wait_for("!!document.querySelector('.mainline-pull')")
    assert page.eval("document.querySelector('.mainline-pull').textContent") == 'main ← origin/main'
    assert page.eval("document.querySelector('.mainline-push').textContent") == 'main → fork/main'
    key(page, 'Escape')
    hover(page, 'fork')
    click(page, fork + ' .remote-edit')
    page.wait_for("!!document.querySelector('dialog[open] input')")
    page.eval("dialog.querySelector('input').value='https://code.example.org/team/New.git'")
    click(page, 'dialog[open] .ink')
    page.wait_for("document.querySelector('[data-name=fork] .remote-address').textContent.includes('New.git')")
    page.eval("document.querySelector('[data-name=fork] .remote-both').focus()")
    key(page, 'Enter')
    page.wait_for("!!document.querySelector('[data-name=fork][data-selected=both]')")
    hover(page, 'origin')
    click(page, origin + ' .remote-remove')
    page.wait_for('dialog.open')
    key(page, 'Escape')
    assert git(root, 'remote').splitlines() == ['fork', 'origin'] and not page.exceptions


def test_hg_select_and_keep_existing_previews(client, repo, tmp_path, chrome_page):
    page = chrome_page
    fixtures.hg_remotes(repo, tmp_path)
    open_remotes(page, client)
    hover(page, 'fork')
    click(page, '[data-name=fork] .remote-both')
    page.wait_for("!!document.querySelector('[data-name=fork][data-selected=both]')", 30)
    hover(page, 'origin')
    click(page, '[data-name=origin] .remote-push')
    page.wait_for("!!document.querySelector('[data-name=fork][data-selected=pull]')", 30)
    assert page.eval("document.querySelectorAll('.remote-preview button').length") == 4
    check_idle_rows(page)
    review_screenshots(page, 'hg-remote-panel')
    hover(page, 'origin')
    page.wait_for("getComputedStyle(document.querySelector('[data-name=origin] .remote-push')).opacity === '1'")
    review_screenshots(page, 'hg-remote-hover')
    check_idle_rows(page)
    assert not page.exceptions
