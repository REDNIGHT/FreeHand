"""Language packs are local UI data, not instructions to the model."""
from __future__ import annotations

import json
from pathlib import Path
import re
import runpy
import zlib

from browser_ui import review_screenshots
from freehand import server
import test_web_e2e as e2e
import test_workbench as wb
from test_web_workbench import start

locales = runpy.run_path(str(Path(__file__).parents[1] / "scripts/web_locales.py"))
client = wb.client
chrome_page = e2e.chrome_page


def test_builtin_command_labels_follow_language_without_changing_input(client, chrome_page, isolated_home):
    p = chrome_page
    commands = isolated_home / 'commands'
    commands.mkdir(exist_ok=True)
    (commands / 'review.md').write_text('---\ndescription: Settings\n---\nCustom review', encoding='utf-8')
    start(p, client, wb.create(client))
    p.wait_for("view.commands.some(c => c.name === 'test')")
    p.eval("input.focus(); setInput('/'); suggest()")
    assert p.eval("view.popupItems.every((item, i) => !!$('popup').children[i].querySelector('.command-name')"
                  " === Boolean(item.run || item.kind === 'builtin'))")
    p.eval("setInput('/t'); suggest()")
    web = Path(server.__file__).parent / 'web'
    for lang in p.eval('[...freehandI18n.languages.keys()]'):
        p.eval(f"freehandLanguage('{lang}')")
        path = web / ('i18n.js' if lang == 'zh' else f'locale-{lang}.js')
        labels = locales['catalog'](path) if lang != 'en' else {}
        header = labels.get('Commands', 'Commands') + ' · ' + labels.get('Skills', 'Skills')
        assert p.eval("$('popup').previousElementSibling.textContent") == header, lang
        expected = labels.get('Testing', 'Testing') + ': 编写和补充自动化测试'
        assert p.eval("$('popup').children[view.popupItems.findIndex(i => i.key === '/test')]"
                      ".querySelector('.d').textContent") == expected, lang
        assert p.eval('input.value') == '/t'
        if lang in ('ja', 'zh', 'en'):
            review_screenshots(p, f'command-labels-{lang}')
    p.eval("freehandLanguage('zh')")
    for name, label in [('build', '构建与版本管理'), ('investigate', '调查与分析'), ('qa', '探索性测试')]:
        p.eval(f"setInput('/{name}'); suggest()")
        p.wait_for(f"$('popup').querySelector('.command-name')?.textContent === '{label}'")
        review_screenshots(p, f'command-label-{name}-zh')
    p.eval("setInput('/rev'); suggest()")
    p.wait_for("$('popup').querySelector('.d.raw')?.textContent === 'Settings'")
    p.eval("setInput('/tes'); suggest(); view.popupPick(view.popupItems[0])")
    assert p.eval('input.value') == '/test '
    assert not p.exceptions


def test_switch_languages_without_reloading_or_translating_content(client, chrome_page):
    page = chrome_page
    sid = wb.create(client)
    start(page, client, sid)
    page.eval("void freehandWorkbench.open('appearance')")
    selector = "document.querySelector('#dialog select[aria-label=Language]')"
    page.wait_for(f"Boolean({selector})")
    page.eval(f"window.picker = {selector}; window.choose = code => {{picker.value = code; "
              "picker.dispatchEvent(new Event('change')); return true}")
    options = page.eval("Array.from(picker.options, o => o.value)")
    assert set(options) == {'en', 'zh', 'zh-TW', 'ja', 'ko', 'es', 'fr', 'de', 'pt-BR', 'ru', 'it', 'tr',
                            'vi', 'id', 'pl', 'uk'}
    page.eval("""$('input').value = 'Settings';
        const sample = el('div', 'welcome');
        sample.append(el('code', '', 'Copy'), el('span', 'file-name', 'Settings'), el('span', 'raw', 'Files'));
        log.append(sample, el('div', 'say', 'Settings'), el('div', 'you', 'Search'));
        window.badge = el('span', '', 'Copy'); badge.title = 'Close'; $('side').append(badge)""")
    for code, settings, language in [('ja', '設定', '言語'), ('fr', 'Paramètres', 'Langue'),
                                     ('zh', '设置', '语言'), ('zh-TW', '設定', '語言'), ('en', 'Settings', 'Language')]:
        page.eval(f"choose('{code}')")
        tag = 'zh-CN' if code == 'zh' else code
        page.wait_for(f"document.documentElement.lang === '{tag}' && $('settings').getAttribute('aria-label') === '{settings}'")
        assert page.eval("picker.getAttribute('aria-label')") == language
        assert page.eval("[$('input').value, sample.textContent, sample.nextSibling.textContent, "
                         "sample.nextSibling.nextSibling.textContent]") == ['Settings', 'CopySettingsFiles',
                                                                            'Settings', 'Search']
        if code == 'ja':
            page.eval("badge.title = 'Copy'")
            page.wait_for("badge.title === 'コピー'")
        if code == 'fr':
            assert page.eval("[badge.title, badge.textContent]") == ['Copier', 'Copier']
    assert page.eval("[badge.title, badge.textContent]") == ['Copy', 'Copy']
    page.eval("choose('de'); choose('en')")
    page.eval("import('./locale-de.js').then(() => true)")
    assert page.eval("document.documentElement.lang") == 'en'
    page.eval("choose('pt-BR')")
    page.wait_for("document.documentElement.lang === 'pt-BR'")
    page.eval('freehandStorage.flush()')
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for("document.documentElement.lang === 'pt-BR' && $('settings').getAttribute('aria-label') === 'Configurações'")
    page.eval("freehandLanguage('unknown')")
    page.wait_for("document.documentElement.lang === 'en' && $('settings').getAttribute('aria-label') === 'Settings'")
    assert client.hub.controller(sid).agent.meta['model_calls'] == 0
    assert not page.exceptions


def test_packs_load_locally_and_keep_placeholders(client, chrome_page):
    page = chrome_page
    start(page, client, wb.create(client))
    web = Path(server.__file__).parent / 'web'
    files = {p.stem.removeprefix('locale-') for p in web.glob('locale-*.js')}
    assert files == set(page.eval('[...freehandI18n.languages.keys()]')) - {'en', 'zh'}
    page.set_viewport(390, 844)
    page.eval("void freehandWorkbench.open('appearance')")
    page.wait_for("Boolean(document.querySelector('[data-section=appearance] .card'))")
    assert list(locales["check"](web)) == []
    required = locales["catalog"](web / "i18n.js").keys()
    for code in sorted(files):
        code_js = json.dumps(code)
        messages = page.eval(f"import('./locale-' + {code_js} + '.js').then(pack => pack.default)")
        assert messages.keys() == required, (code, required ^ messages.keys())
        for key, text in messages.items():
            assert text.strip(), (code, key)
            if key.endswith(' '):
                assert text.endswith(' '), (code, key)
            assert sorted(re.findall(r'\$\d+', key)) == sorted(re.findall(r'\$\d+', text)), (code, key)
        page.eval(f'freehandLanguage({code_js})')
        assert page.eval("document.documentElement.lang") == code
        assert page.eval("[...dialog.querySelectorAll('.what, .card, .seg button')].every("
                         "n => n.scrollWidth <= n.clientWidth + 1)"), code
        assert page.eval("$('input').placeholder") == messages['Ask anything, or describe a task']
        assert page.eval("$('new').getAttribute('aria-label')") == messages['New conversation']
        assert page.eval("freehandI18n.translate('New conversation in Copy $1')") == \
            messages['New conversation in $1'].replace('$1', 'Copy $1')
        assert page.eval("freehandI18n.translate('Untranslated label')") == 'Untranslated label'
        for source, key, values in [
            ('New conversation (Ctrl+N)', 'New conversation ($1)', ['Ctrl+N']),
            ('Search sessions, projects and actions (⌘K)', 'Search sessions, projects and actions ($1)', ['⌘K']),
            ("Git 2.0 (/bin/git) does not support git worktree list -z. Upgrade Git or check Freehand's PATH, "
             "then restart Freehand.", "$1 does not support git worktree list -z. Upgrade Git or check Freehand's "
             "PATH, then restart Freehand.", ['Git 2.0 (/bin/git)']),
            ('test-$2 is in the way of a file the agent removed, and holds files that could not be put back '
             'afterwards. Nothing was restored. Move it somewhere else, then try again.',
             'Cannot restore files: $1 contains files that would be lost if overwritten. Nothing was restored. '
             'Move them elsewhere and try again.', ['test-$2']),
            ('3d', '$1 d', ['3']),
            ('1 file changed', '$1 file changed', ['1']),
            ('24 files changed', '$1 files changed', ['24']),
            ('$0.19 estimated · 1 session', 'USD $1 estimated · $2 session', ['0.19', '1']),
            ('The service could not list models (HTTP 503). Try again later.',
             'The service could not list models (HTTP $1). Try again later.', ['503']),
            ('Changes since “Save $2”', 'Changes since “$1”', ['Save $2']),
            ('OpenAI API key', '$1 API key', ['OpenAI']),
            ('12 input tokens · 25 output tokens', '$1 input tokens · $2 output tokens', ['12', '25']),
            ('Demo · The Responses API, at localhost', '$1 · The $2 API, at $3', ['Demo', 'Responses', 'localhost']),
        ]:
            expected = re.sub(r'\$(\d+)', lambda m: values[int(m[1]) - 1], messages[key])
            assert page.eval(f'freehandI18n.translate({json.dumps(source)})') == expected, (code, source)
        label = 'All changes are committed on $1 and pushed to $2.'
        branch = 'update-$2'
        expected = messages[label].replace('$2', 'origin/main').replace('$1', branch)
        assert page.eval(f"freehandI18n.tr('{label}', '{branch}', 'origin/main')") == expected, code
    page.eval("freehandLanguage('zh')")
    assert page.eval("freehandI18n.translate('$1.25 estimated · 2 sessions')") == '预估 $1.25 · 2 个会话'
    assert not page.exceptions


def test_runtime_language_change_keeps_state_and_refreshes_dynamic_labels(client, chrome_page):
    page = chrome_page
    start(page, client, wb.create(client))
    page.eval("""void freehandWorkbench.open('files');
        view.files = [{name:'Settings', text:'x'.repeat(12345)}]; drawThumbs();
        const answer = el('div', 'say'); answer.innerHTML = markdown('[Copy](demo$1.js)');
        log.append(answer); answerFoot(answer, 0, 1600000000000);
        $('input').value = 'Keep draft';""")
    page.wait_for("Boolean(document.querySelector('#drawer input'))")
    page.eval("""window.filterBox = document.querySelector('#drawer input'); filterBox.value = 'Keep filter';
        document.querySelector('.workspace-menu').click();
        view.changes = {label:'Copy $1', files:[{}]}; window.dispatchEvent(new Event('freehand-changes'));""")
    page.wait_for("Boolean(document.querySelector('.overview-editor .menu-label'))")
    for language in ('fr', 'de', 'en'):
        page.eval(f"freehandLanguage('{language}')")
        assert page.eval("document.querySelector('.overview-editor .menu-label').textContent === "
                         "freehandI18n.tr('Open in $1', 'VS Code')")
        assert page.eval("document.querySelector('.overview-changes').title === "
                         "freehandI18n.tr('What the files changed since “$1”', 'Copy $1')")
        assert page.eval("filterBox.isConnected && filterBox.value === 'Keep filter' && "
                         "filterBox.placeholder === freehandI18n.translate('Filter this folder')")
        assert page.eval("$('input').value") == 'Keep draft'
        assert page.eval("answer.querySelector('.file-open').textContent") == 'Copy'
        assert page.eval("answer.querySelector('.file-open').title === "
                         "freehandI18n.tr('Preview $1', 'demo$1.js')")
        assert page.eval("document.querySelector('#thumbs .file').title === freehandI18n.tr("
                         "'$1 · $2 characters, sent with the message', 'Settings', "
                         "(12345).toLocaleString(document.documentElement.lang))")
        assert page.eval("answer.querySelector('time').title === "
                         "new Date(1600000000000).toLocaleString(document.documentElement.lang === 'en' "
                         "? undefined : document.documentElement.lang)"), language
    assert not page.exceptions


def test_first_visit_uses_browser_preference_but_saved_choice_wins(client, chrome_page):
    page = chrome_page
    page.call('Page.addScriptToEvaluateOnNewDocument', {'source':
              "Object.defineProperty(navigator, 'languages', {value: ['zz', 'zh-Hant-HK', 'en']})"})
    start(page, client, wb.create(client))
    page.eval("import('./locale-zh-TW.js').then(() => true)")
    assert page.eval('document.documentElement.lang') == 'zh-TW'
    page.eval("keep('freehand.appearance', {language:'en'})")
    page.navigate(server.address(client.httpd, client.hub))
    page.wait_for('Boolean(window.freehandWorkbench)')
    assert page.eval('document.documentElement.lang') == 'en'


def test_delayed_startup_pack_updates_existing_controls_and_first_settings_render(client, chrome_page, monkeypatch):
    page = chrome_page
    pack = '/locale-fr.js'
    pause = b'await new Promise(resolve => { window.finishPack = resolve; });\n'
    module = zlib.decompress(server.LANGUAGE_PACKS[pack])
    monkeypatch.setitem(server.LANGUAGE_PACKS, pack, zlib.compress(pause + module))
    page.call('Page.addScriptToEvaluateOnNewDocument', {'source':
              "Object.defineProperty(navigator, 'languages', {value: ['fr-CA']})"})
    start(page, client, wb.create(client))
    page.wait_for("typeof window.finishPack === 'function'")
    page.eval("document.querySelector('.workspace-menu').click()")
    page.wait_for("Boolean(document.querySelector('.overview-editor .menu-label'))")
    page.eval("window.editorButton = document.querySelector('.overview-editor .menu-label')")
    assert page.eval("editorButton.textContent") == 'Open in VS Code'
    page.eval("void freehandWorkbench.open('health')")
    page.eval('finishPack()')
    page.wait_for("document.documentElement.lang === 'fr'")
    assert page.eval("editorButton.textContent === freehandI18n.tr('Open in $1', 'VS Code')")
    page.wait_for("document.querySelector('[data-section=health]')?.textContent.includes("
                  "freehandI18n.translate('Started $1').split('$1')[0])")
    assert not page.exceptions


def test_german_controls_do_not_translate_code_or_filenames(client, chrome_page):
    page = chrome_page
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('de')")
    page.eval(r"""log.replaceChildren(sayNode('```text\nCopy code\n```'));
        void confirmDialog('Delete branch?', 'feature/123', 'Delete', {danger:true});
        notice('Something went wrong.');
        attachmentReads.push({key:draftKey(), name:'Settings', error:'Not a text file'}); drawThumbs()""")
    page.wait_for("log.querySelector('[data-copy]').title === 'Code kopieren'")
    assert page.eval("log.querySelector('code').textContent.trim()") == 'Copy code'
    assert page.eval("log.querySelector('[data-wrap]').title === freehandI18n.tr('Wrap lines')")
    assert page.eval("document.querySelector('dialog[open]').innerText.includes(freehandI18n.tr('Delete branch?'))")
    assert page.eval("$('notice').innerText.includes(freehandI18n.tr('Something went wrong.'))")
    assert page.eval("$('thumbs').innerText.includes('Keine Textdatei')")
    assert page.eval("$('thumbs').innerText.includes('Settings')")
    assert not page.exceptions


def test_english_keeps_browser_region(client, chrome_page):
    page = chrome_page
    page.call('Emulation.setLocaleOverride', {'locale': 'en-GB'})
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('en')")
    page.eval('window.afternoon = new Date().setHours(15, 7, 0, 0)')
    assert page.eval('clockTime(afternoon)') == '15:07'
    assert page.eval('when(1600000000)') == page.eval(
        "new Date(1600000000000).toLocaleDateString(undefined, {month:'short', day:'numeric'})")
    page.eval("freehandLanguage('ja')")
    assert page.eval('when(1600000000)') == page.eval(
        "new Date(1600000000000).toLocaleDateString('ja', {month:'short', day:'numeric'})")


def test_invalid_connection_region_shows_localized_example(client, chrome_page):
    page = chrome_page
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('de')")
    page.wait_for("document.documentElement.lang === 'de'")
    page.eval("$('settings').click()")
    tile = "document.querySelector('#dialog .service-tile[data-service=bedrock]')"
    page.wait_for(f"Boolean({tile})")
    page.eval(f"{tile}.click()")
    region = "document.querySelector('#dialog input[aria-label=Region]')"
    page.wait_for(f"Boolean({region})")
    page.eval(f"""(() => {{
        {region}.value = 'nowhere';
        [...dialog.querySelectorAll('button.ink')].find(b => b.textContent === 'Verbindung hinzufügen').click();
    }})()""")
    page.wait_for("$('notice').textContent.includes('Gib eine Region wie us-east-1 ein.')")
    assert page.eval(f"{region}.value") == 'nowhere'


def test_local_panels_follow_language_without_replacing_drafts(client, chrome_page):
    page = chrome_page
    sid = wb.create(client)
    start(page, client, sid)
    page.eval("freehandLanguage('ja')")
    page.eval("void freehandPanels.openPanel('scheduler')")
    page.wait_for("!!document.querySelector('.wake-panel button.ink')")
    page.eval("document.querySelector('.wake-panel button.ink').click()")
    page.wait_for("!!document.querySelector('.wake-form textarea')")
    page.eval("window.draft = document.querySelector('.wake-form textarea'); draft.value = 'Task panel $1'")
    for lang, tasks, save in [('ja', 'タスク', '保存して有効化'), ('fr', 'Tâches', 'Enregistrer et activer'),
                              ('zh-TW', '任務面板', '儲存並啟用'), ('en', 'Task panel', 'Save and enable')]:
        page.eval(f"freehandLanguage('{lang}')")
        assert page.eval("document.querySelector('[data-panel=taskPanel]').textContent") == tasks
        assert page.eval("document.querySelector('.wake-form button[type=submit]').textContent") == save
        assert page.eval("draft.form.scrollWidth <= draft.form.clientWidth + 1")
        assert page.eval("draft.isConnected && draft.value === 'Task panel $1' && "
                         "draft.placeholder === freehandI18n.tr('Continue the previous work…')")
        assert page.eval("freehandI18n.tr('Merge $1 into $2', 'hotfix-$2', 'main')").count('hotfix-$2') == 1
        if lang == 'fr':
            review_screenshots(page, 'localized-scheduler')
    assert client.hub.controller(sid).agent.meta['model_calls'] == 0
    assert not page.exceptions


def test_localized_controls_keep_task_and_branch_names(client, chrome_page):
    from freehand import task_panel

    page = chrome_page
    sid = wb.create(client)
    task_panel.Board(client.hub.cwd / '.tasks').add([{'title': 'Run', 'description': 'Task panel',
                                                     'summary': 'Scheduled tasks'}])
    start(page, client, sid)
    page.eval("freehandLanguage('ja')")
    page.eval("void freehandPanels.openPanel('taskPanel')")
    page.wait_for("!!document.querySelector('.tp-refresh')")
    page.eval("document.querySelector('.tp-refresh').click()")
    page.wait_for("!!document.querySelector('.tp-card .tp-send')")
    page.eval("window.taskCard = document.querySelector('.tp-card'); taskCard.querySelector('details').open = true")
    for lang, run in [('ja', '実行'), ('fr', 'Exécuter'), ('en', 'Run')]:
        page.eval(f"freehandLanguage('{lang}')")
        assert page.eval("taskCard.querySelector('.tp-send').textContent") == run
        assert page.eval("taskCard.scrollWidth <= taskCard.clientWidth + 1")
        assert page.eval("taskCard.querySelector('strong').textContent") == 'Run'
        assert page.eval("taskCard.querySelector('dd').textContent") == 'Task panel'
        assert page.eval("taskCard.querySelector('.tp-summary').textContent") == 'Scheduled tasks'
        assert page.eval("freehandI18n.tr('Merge $1 into $2', 'Run', 'Task panel').includes('Task panel')")
        if lang == 'ja':
            review_screenshots(page, 'localized-tasks')
    assert not page.exceptions


def test_file_previews_translate_controls_but_not_markdown_or_csv(client, chrome_page):
    page = chrome_page
    text = '# Copy\n\nSettings\n\n[Pending](sample.csv)\n\n```text\nRun\n```\n'
    (client.hub.cwd / 'notes.md').write_bytes(text.encode())
    (client.hub.cwd / 'sample.csv').write_bytes(b'Name,Status,Action\r\nSettings,Done,Copy\r\nFiles,Pending,Run\r\n')
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('zh'); previewFile(view.session, 'sample.csv')")
    page.wait_for("!!document.querySelector('.data-table')")
    page.eval("previewFile(view.session, 'notes.md')")
    page.wait_for("!!document.querySelector('.preview-markdown h1')")
    for code in ('zh', 'fr', 'de', 'ja', 'en'):
        page.eval(f"freehandLanguage('{code}')")
        assert page.eval("[...document.querySelectorAll('.data-table tr')].map(row => "
                         "[...row.children].slice(1).map(cell => cell.textContent))") == [
            ['Name', 'Status', 'Action'], ['Settings', 'Done', 'Copy'], ['Files', 'Pending', 'Run']]
        assert page.eval("[...document.querySelectorAll('.preview-markdown :is(h1,p:first-of-type,.file-open,code)')]"
                         ".map(n => n.textContent)") == ['Copy', 'Settings', 'Pending', 'Run']
        assert page.eval("document.querySelector('.preview-mode').title === freehandI18n.tr('Source') && "
                         "document.querySelector('.preview-markdown [data-copy]').title === "
                         "freehandI18n.tr('Copy code')")
    page.eval("freehandLanguage('zh'); document.querySelector('.preview-mode').click()")
    assert page.eval("document.querySelector('.preview-source code').textContent") == text
    assert not page.exceptions


def test_appearance_opened_in_chinese_keeps_inputs_and_refreshes_labels(client, chrome_page):
    page = chrome_page
    start(page, client, wb.create(client))
    page.eval("freehandLanguage('zh'); void freehandWorkbench.open('appearance')")
    page.wait_for("!!dialog.querySelector('[data-section=appearance] input[max=\"4096\"]')")
    page.eval("""window.form = dialog.querySelector('[data-section=appearance]');
        window.controls = [...form.querySelectorAll('input,select')];
        controls[1].value = '736'; controls[2].value = '90'; controls[3].value = '12'""")
    for code in page.eval('[...freehandI18n.languages.keys()]'):
        page.eval(f"freehandLanguage('{code}')")
        assert page.eval("""['Conversation width', 'Custom width (px)', 'Time decay', 'Click decay'].every((key, i) => {
            const field = controls[i], label = freehandI18n.tr(key);
            return field.isConnected && field.ariaLabel === label && field.closest('.card').querySelector('b')
                .textContent === label;
        })"""), code
        assert page.eval("controls.slice(1, 4).map(n => n.value)") == ['736', '90', '12']
        assert page.eval("""controls[0].selectedOptions[0].textContent === '1080 px' + freehandI18n.tr(' (default)')
            && ['Full width', 'Custom', 'Conversation tree underlines', 'min', 'clicks'].every(
                key => form.textContent.includes(freehandI18n.tr(key)))"""), code
    assert not page.exceptions


def test_language_refreshes_tooltips_and_attachment_actions_without_translating_names(client, chrome_page):
    from freehand import session
    from test_no_project import record

    page = chrome_page
    record(session.create(None, interactive=True), 'Settings')
    sid = wb.create(client)
    client.hub.controller(sid)._save_config({'context_window': 120000, 'model': 'Copy',
                                             'api_base': 'http://127.0.0.1:1'})
    start(page, client, sid)
    page.eval("$('tree-view').click()")
    page.wait_for("!!document.querySelector('#tree-groups .proj-head')")
    page.eval("""view.files = [{name:'Settings', text:'Copy'}];
        view.images = [{name:'Copy $2.png', url:'data:,'}]; drawThumbs()""")
    for code in ('zh', 'pl', 'ja', 'en'):
        page.eval(f"freehandLanguage('{code}')")
        assert page.eval("$('model').querySelector('.name').textContent") == 'Copy'
        assert page.eval("$('model').title.split('\\n').slice(-2)") == page.eval(
            "[freehandI18n.tr('Model and reasoning effort'), freehandI18n.tr('Using $1', 'http://127.0.0.1:1')]"), code
        assert page.eval("$('context-usage').title.startsWith(freehandI18n.tr('Context used'))"), code
        assert page.eval("""[...document.querySelectorAll('#tree-groups .proj-head')].some(head =>
            head.querySelector('.name').textContent === freehandI18n.tr('No project') &&
            head.title === freehandI18n.tr('No project'))"""), code
        assert page.eval("""$('thumbs').querySelector('.file-name').textContent === 'Settings'
            && $('thumbs').querySelector('.file .sub').textContent ===
                freehandI18n.tr('Contents · $1', freehandI18n.tr('$1 chars', 4))
            && $('thumbs').querySelector('.file .icon').ariaLabel === freehandI18n.tr('Remove $1', 'Settings')
            && $('thumbs').querySelector('.image-remove').ariaLabel ===
                freehandI18n.tr('Remove the image $1', 'Copy $2.png')"""), code
    assert not page.exceptions
