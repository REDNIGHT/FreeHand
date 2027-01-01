"""A service that takes seconds to answer: the page is on a chosen project at once, and a message never goes unseen."""
from __future__ import annotations

import json

import pytest

import test_web_timeline as timeline
from freehand import session, workbench_state

page = timeline.page

# Holds the service's answers of one kind until `release()` is called in the page, as a busy service does. A model
# counts as connected, so the welcome is the one that names the project (the fixture's home has no sign-in).
CONNECTED = ("const data = await realApi(path, body); "
             "if (path.startsWith('/api/state') && data) data.ready = true; return data;")
HOLD = ("window.realApi = window.realApi || api; window.held = []; window.asked = []; view.overview.ready = true; "
        "window.release = () => { held.splice(0).forEach((go) => go()); }; "
        "api = async (path, body) => { asked.push(path); "
        "if (%s) await new Promise((go) => held.push(go)); " + CONNECTED + " }")
PROJECT = "path.startsWith('/api/state?cwd=')"


@pytest.fixture()
def other(tmp_path):
    folder = tmp_path / "other-project"
    folder.mkdir()
    return str(folder.resolve())


def where(page):
    return page.eval("document.querySelector('#log .welcome .where b')?.textContent")


def test_a_chosen_project_is_named_before_the_service_answers(page, other):
    page.eval(HOLD % PROJECT)
    before = page.eval("view.cwd")
    page.eval(f"void openFolder({json.dumps(other)})")
    page.wait_for("held.length === 1")
    assert where(page) == "other-project"
    assert page.eval("document.querySelector('#log .welcome .where').getAttribute('aria-busy')") == "true"
    assert page.eval("draftKey()") == f"new:{other}"
    assert page.eval("view.cwd") == before               # its sessions and state have not come yet
    page.eval("release()")
    page.wait_for("!view.opening && !view.going")
    assert page.eval("view.cwd") == other and where(page) == "other-project"
    assert page.eval("document.querySelector('#log .welcome .where').hasAttribute('aria-busy')") is False


def test_a_refresh_meanwhile_does_not_lose_the_chosen_project(page, other):
    page.eval(HOLD % PROJECT)
    page.eval(f"void openFolder({json.dumps(other)})")
    page.wait_for("held.length === 1")
    page.eval("window.refreshed = false; "
              "void loadOverview(undefined, undefined, false).then(() => { refreshed = true; })")   # the timer's
    page.eval("release()")
    page.wait_for("!view.opening && held.length === 1")  # the refresh waited, and now asks about the project chosen
    assert page.eval("asked.filter((path) => path.startsWith('/api/state')).length") == 2
    page.eval("release()")
    page.wait_for("refreshed")
    assert page.eval("view.cwd") == other and where(page) == "other-project"


def test_a_refresh_waiting_for_one_project_follows_the_next_choice_too(page, tmp_path, other):
    last = tmp_path / "last-project"
    last.mkdir()
    target = str(last.resolve())
    # Hold just the two project loads. A refresh released by the first must not request the old project and
    # make the second answer stale. Record where the first message would start a conversation without sending it.
    page.eval("window.realApi = api; window.held = []; window.createdIn = []; view.overview.ready = true; "
              "api = async (path, body) => { "
              "if (path === '/api/sessions' && body) { createdIn.push(body.cwd); return {id: null}; } "
              "if (path.startsWith('/api/state?cwd=') && held.length < 2) "
              "await new Promise(go => held.push(go)); " + CONNECTED + " }")
    page.eval(f"window.first = openFolder({json.dumps(other)}); void 0")
    page.eval("window.refresh = loadOverview(); void 0")
    page.eval(f"window.lastChoice = openFolder({json.dumps(target)}); void 0")
    page.eval("input.value = 'For the last project'; grow(); void send()")
    assert page.eval("held.length") == 2
    page.eval("held[0](); first.then(() => true)")
    page.eval("held[1](); Promise.all([lastChoice, refresh]).then(() => true)")
    page.wait_for("!view.sending && !view.opening")
    assert page.eval("createdIn") == [target]
    assert page.eval("view.cwd") == target


def test_editing_a_reloaded_image_draft_does_not_store_a_second_copy_of_the_pixels(page):
    def attach(name, count):
        page.eval("document.createElement('canvas').toBlob(blob => "
                  f"attach([new File([blob], '{name}.png', {{type:'image/png'}})]))")
        page.wait_for(f"view.images.length === {count} && !pendingAttachments().length")
        assert page.eval("saveDrafts(); freehandStorage.flush()")

    attach('first', 1)
    key = page.eval("draftKey()")
    page.eval("window.beforeReload = true")
    page.call("Page.reload")
    page.wait_for("!window.beforeReload && document.querySelector('#thumbs img')?.naturalWidth > 0")
    attach('second', 2)
    saved = json.loads(workbench_state.read()['freehand.draftImages'])[key]
    assert [image['name'] for image in saved] == ['first.png', 'second.png']
    assert all(image['data'] and 'url' not in image for image in saved)
    assert page.eval("view.images.every(image => Boolean(image.url))")


@pytest.mark.parametrize("stage, existing", [
    ("creating", False), ("sending", False), ("accepted", False), ("sending", True), ("accepted", True),
])
def test_attachment_survives_reload_until_the_message_is_accepted(page, tmp_path, stage, existing):
    session.set_trust(tmp_path, True)
    if existing:
        page.eval(f"openSession('{timeline.long_session(1)}')")
    hold = "path === '/api/sessions' && body" if stage == "creating" else "false"
    page.eval(HOLD % hold)
    page.eval("window.delayed = api; api = (path, body) => path.endsWith('/message') "
              "? new Promise(go => window.accept = () => go({result:'sent'})) : delayed(path, body)")
    page.eval("input.value = 'unsent'; grow(); document.createElement('canvas').toBlob(blob => "
              "attach([new File(['notes'], 'doc.txt', {type:'text/plain'}), "
              "new File([blob], 'shot.png', {type:'image/png'})]))")
    page.wait_for("view.files.length === 1 && view.images.length === 1 && !pendingAttachments().length")
    assert page.eval("saveDrafts(); freehandStorage.flush()")
    page.eval("void send()")
    page.wait_for("held.length === 1" if stage == "creating" else "Boolean(window.accept)")
    assert page.eval("[input.value, view.files.length]") == ["", 0]
    if stage != "creating":
        page.eval("input.value = 'follow-up'; grow()")
    assert page.eval("saveDrafts(); freehandStorage.flush()")
    if stage == "accepted":
        page.eval("accept()")
        page.wait_for("!view.sending")
        assert page.eval("saveDrafts(); freehandStorage.flush()")
    page.call("Page.reload")
    ready = "document.querySelector('#log .welcome')" if stage == "creating" else "view.stream?.readyState === 1"
    page.wait_for(f"!window.delayed && typeof view !== 'undefined' && view.overview && Boolean({ready})")
    expected = {"creating": "unsent", "sending": "unsent\n\nfollow-up", "accepted": "follow-up"}
    assert page.eval("input.value") == expected[stage]
    files = page.eval("view.files.map(f => [f.name, f.text])")
    assert files == ([] if stage == "accepted" else [["doc.txt", "notes"]])
    assert page.eval("view.images.map(i => i.name)") == ([] if stage == "accepted" else ["shot.png"])


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("accepted", [False, True])
def test_a_text_message_survives_reload_until_it_is_accepted(page, tmp_path, existing, accepted):
    session.set_trust(tmp_path, True)
    if existing:
        page.eval(f"openSession('{timeline.long_session(1)}')")
    page.eval(HOLD % "false")
    page.eval("window.delayed = api; api = (path, body) => path.endsWith('/message') "
              "? new Promise(go => window.accept = () => go({result:'sent'})) : delayed(path, body)")
    page.eval("input.value = 'unsent'; grow(); void send()")
    page.wait_for("Boolean(window.accept)")
    assert page.eval("input.value") == ""
    assert page.eval("saveDrafts(); freehandStorage.flush()")
    if accepted:
        page.eval("accept()")
        page.wait_for("!view.sending")
        assert page.eval("saveDrafts(); freehandStorage.flush()")
    page.call("Page.reload")
    page.wait_for("!window.delayed && typeof view !== 'undefined' && view.overview && view.stream?.readyState === 1")
    assert page.eval("input.value") == ("" if accepted else "unsent")


@pytest.mark.parametrize("arrival", ["turn", "queue", "older-twin"])
def test_a_message_the_chat_already_shows_is_not_offered_again_after_a_reload(page, tmp_path, arrival):
    session.set_trust(tmp_path, True)
    page.eval(f"openSession('{timeline.long_session(1)}')")
    twin = {"id": "old", "text": "delivered", "mode": "queue"}
    if arrival == "older-twin":                        # the same words, queued before, are another message
        page.eval(f"setState({{...view.state, queued_messages: [{json.dumps(twin)}]}})")
        page.wait_for("view.waiting.length === 1")
    page.eval("window.realApi = api; api = (path, body) => path.endsWith('/message') "
              "? new Promise(() => { window.posted = body.message_id; }) : realApi(path, body)")
    page.eval("input.value = 'delivered'; grow(); void send()")
    page.wait_for("Boolean(window.posted)")
    if arrival == "turn":
        page.eval("showEvent({type: 'user', text: 'delivered', images: 0, n: 1})")
    else:
        entry = {**twin, "id": "new"} if arrival == "queue" else twin
        page.eval(f"showEvent({{type: 'queue_changed', state: {{...view.state, queued_messages: "
                  f"[{json.dumps(entry)}]}}}})")
    if arrival != "older-twin":
        result = "started" if arrival == "turn" else "queued"
        page.eval(f"showEvent({{type:'message_accepted', id:posted, result:'{result}'}})")
    assert page.eval("saveDrafts(); freehandStorage.flush()")
    page.call("Page.reload")
    page.wait_for("!window.realApi && typeof view !== 'undefined' && view.overview && view.stream?.readyState === 1 "
                  "&& draftReady")
    assert page.eval("input.value") == ("delivered" if arrival == "older-twin" else "")


@pytest.mark.parametrize("first, replace", [("first", False), ("first", True), ("", False)])
def test_first_send_cleanup_keeps_another_tabs_newer_draft(page, tmp_path, first, replace):
    session.set_trust(tmp_path, True)
    page.eval(HOLD % "false")
    page.eval("window.delayed = api; api = (path, body) => path.endsWith('/message') "
              "? new Promise(go => window.accept = () => go({result:'sent'})) : delayed(path, body)")
    page.eval(f"input.value = '{first}'; grow(); attach([new File(['first'], 'first.txt', {{type:'text/plain'}})])")
    page.wait_for("view.files.length === 1 && !pendingAttachments().length")
    page.eval("void send()")
    page.wait_for("Boolean(window.accept)")
    assert page.eval("saveDrafts(); freehandStorage.flush()")
    sid = page.eval("view.session")
    page.call("Runtime.evaluate", {"expression": f"window.other = open('/#{sid}'); void 0", "userGesture": True})
    page.wait_for("Boolean(other.document.querySelector('#thumbs .file button'))")
    page.eval("other.setInput('independent follow-up'); other.grow()")
    if replace:
        page.eval("other.document.querySelector('#thumbs .file button').click(); "
                  "other.attach([new File(['new'], 'new.txt', {type:'text/plain'})])")
        page.wait_for("other.document.querySelector('#thumbs .file')?.textContent.includes('new.txt')")
    assert page.eval("other.saveDrafts(); other.freehandStorage.flush()")
    page.wait_for(f"JSON.parse(localStorage.getItem('freehand.drafts'))['{sid}'] === 'independent follow-up'")
    if replace:
        page.wait_for(f"JSON.parse(localStorage.getItem('freehand.draftFiles'))['{sid}'][0].name === 'new.txt'")
        assert page.eval("saveDrafts(); freehandStorage.flush()")  # another save while /message is pending
        assert json.loads(workbench_state.read()["freehand.drafts"])[sid] == "independent follow-up"
    assert page.eval("input.value") == ""
    page.eval("accept()")
    page.wait_for("!view.sending")
    assert page.eval("saveDrafts(); freehandStorage.flush()")
    saved = workbench_state.read()
    assert json.loads(saved["freehand.drafts"]).get(sid) == "independent follow-up"
    files = json.loads(saved["freehand.draftFiles"]).get(sid, [])
    assert [f["name"] for f in files] == (["new.txt"] if replace else [])
    page.eval("other.close()")


def test_a_word_being_composed_is_not_entered_twice_when_the_project_answers(page, other):
    page.eval(HOLD % PROJECT)
    page.eval(f"void openFolder({json.dumps(other)})")
    page.wait_for("held.length === 1")
    page.eval("window.written = 0; window.realCommand = document.execCommand.bind(document); "
              "document.execCommand = (...args) => { written += 1; return realCommand(...args); }; input.focus()")
    page.call("Input.imeSetComposition", {"text": "ni h", "selectionStart": 4, "selectionEnd": 4})
    assert page.eval("input.value") == "ni h"
    page.eval("release()")
    page.wait_for("!view.opening && !view.going")
    assert page.eval("[input.value, written]") == ["ni h", 0]
    page.call("Input.imeSetComposition", {"text": "ni hao", "selectionStart": 6, "selectionEnd": 6})
    page.call("Input.insertText", {"text": "你好"})
    assert page.eval("input.value") == "你好"
    page.wait_for(f"drafts[{json.dumps('new:' + other)}] === '你好'")


@pytest.mark.parametrize("prefix", ["!", "!!"])
def test_starting_with_a_shell_command_keeps_text_typed_while_waiting(page, tmp_path, prefix):
    session.set_trust(tmp_path, True)
    page.eval(HOLD % "path === '/api/sessions' && body")
    page.eval("window.delayed = api; window.commands = []; api = async (path, body) => "
              "path.endsWith('/shell') ? commands.push(body) : delayed(path, body)")
    page.eval(f"setInput('{prefix}echo marker'); grow(); window.sent = send(); void 0")
    page.wait_for("held.length === 1")
    page.eval("setInput('replacement'); grow(); saveDrafts()")
    page.eval("release(); sent.then(() => true)")
    assert page.eval("commands") == [{"command": "echo marker", "share": prefix == "!"}]
    assert page.eval("input.value") == "replacement"
    page.eval("saveDrafts()")
    assert page.eval("JSON.parse(localStorage.getItem('freehand.drafts'))[view.session]") == "replacement"


def test_a_first_message_shows_it_is_on_its_way_and_says_when_it_was_not_sent(page, tmp_path, other):
    session.set_trust(tmp_path, True)
    page.eval(HOLD % "path === '/api/sessions' && body")
    written = page.eval("draftKey()")
    note = "log.querySelector('.starting')"
    assert page.eval(f"input.value = 'First message'; grow(); void send(); !{note}")
    page.wait_for("held.length === 1")
    assert page.eval("input.value") == ""
    assert page.eval("!log.querySelector('.welcome') && $('outbox').hidden")
    assert page.eval("log.querySelector('.you .text')?.textContent") == "First message"
    page.wait_for(f"{note}?.textContent.includes('Starting the conversation')")
    page.eval(f"openFolder({json.dumps(other)}).then(() => true)")  # the old send is still pending
    assert where(page) == 'other-project'
    assert page.eval("view.sending && !document.querySelector('.where[aria-busy]')")
    page.eval("release()")
    page.wait_for("!view.sending && !view.opening")
    assert page.eval(note) is None
    assert not [path for path in page.eval("asked") if path.endswith("/message")]
    assert page.eval(f"drafts[{json.dumps(written)}]") == "First message"
    assert page.eval("input.value") == ""                # not put into the other project's input
    toast = "[...document.querySelectorAll('#toasts .toast')].find((t) => /not sent/i.test(t.textContent))"
    assert "kept as a draft" in page.eval(f"{toast}.textContent")
    page.eval(f"{toast}.querySelector('button').click()")
    page.wait_for("!view.opening && !view.going && input.value === 'First message'")
    assert page.eval("draftKey()") == written


@pytest.mark.parametrize("echo_first", [True, False])
def test_first_message_is_visible_through_opening_and_echoed_only_once(page, tmp_path, echo_first):
    session.set_trust(tmp_path, True)
    page.eval(HOLD % "path === '/api/sessions' && body")
    page.eval("""
        window.delayed = api;
        api = async (path, body) => {
          if (!path.endsWith('/message')) return delayed(path, body);
          window.firstBody = body;
          await new Promise(go => window.ack = go);
          return {result:'started'};
        };
        input.value = 'First message'; view.files = [{name:'demo.txt', path:'/tmp/demo.txt'}];
        const url = document.createElement('canvas').toDataURL();
        view.images = [{name:'demo.png', data:url.split(',')[1], url}];
        grow(); void send(); void send();
        window.bubble = log.querySelector('.you');
    """)
    page.wait_for("held.length === 1")
    assert page.eval("!!bubble && !log.querySelector('.welcome') && $('outbox').hidden")
    assert page.eval("bubble.querySelector('.text').textContent") == "First message"
    assert page.eval("bubble.querySelector('.sent-file').textContent") == "demo.txt"
    assert page.eval("!!bubble.querySelector('.pics img') && !bubble.querySelector('.back')")
    page.eval("release()")
    page.wait_for("Boolean(window.ack)")
    assert page.eval("bubble.isConnected && !log.querySelector('.welcome')")
    assert page.eval("asked.filter(path => path === '/api/sessions').length") == 1
    echo = "show({type:'user', n:0, text:firstBody.text, images:1})"
    if echo_first:
        page.eval(echo)
    page.eval("ack()")
    page.wait_for("!view.sending")
    assert page.eval("log.querySelectorAll('.you').length") == 1
    if not echo_first:
        page.eval(echo)
    assert page.eval("log.querySelectorAll('.you').length") == 1
    assert page.eval("!!log.querySelector('.you .back') && !log.querySelector('.starting, .welcome')")
    assert page.eval("log.querySelectorAll('.you .pics img').length") == 1
    assert page.eval("view.sent.length") == 1


def test_first_preview_keeps_command_and_conversation_labels_out_of_sent_text(page, tmp_path):
    session.set_trust(tmp_path, True)
    page.wait_for("view.commands.some(c => c.name === 'plan')")
    page.eval("""
        view.overview.ready = true;
        window.realApi = api;
        api = (path, body, ...rest) => {
          if (!path.endsWith('/message')) return realApi(path, body, ...rest);
          window.posted = body;
          return new Promise((ok, fail) => window.rejectPost = fail);
        };
        setInput('/plan check '); view.treeUI.attach({conversation:'notes', name:'Notes'}); void send();
    """)
    page.wait_for("!!window.rejectPost")
    assert page.eval("log.querySelector('.pending-first .command-chip').textContent") == '/plan'
    assert page.eval("log.querySelector('.pending-first [data-conversation]').textContent") == 'Notes'
    assert page.eval("[posted.text, posted.references, posted.reference_offsets]") == ['/plan check ', ['notes'], [12]]
    page.eval("rejectPost(Error('Offline'))")
    page.wait_for("!view.sending")
    assert page.eval("input.value.startsWith('/plan check ') && !view.files.length")
    assert page.eval("draftQuotes(input.value).map(t=>t.conversation)") == ['notes']


@pytest.mark.parametrize("stage", ["create", "send"])
def test_failed_first_message_restores_the_welcome_message_and_attachments(page, tmp_path, stage):
    session.set_trust(tmp_path, True)
    page.eval(f"window.failAt = {json.dumps('/api/sessions' if stage == 'create' else '/message')}")
    page.eval("""
        window.realApi = api; view.overview.ready = true;
        api = (path, body) => path.endsWith(failAt) ? new Promise((_, fail) => window.fail = fail)
          : realApi(path, body);
        input.value = 'Try again'; view.files = [{name:'notes.txt', text:'notes'}];
        const url = document.createElement('canvas').toDataURL();
        view.images = [{name:'demo.png', data:url.split(',')[1], url}];
        grow(); void send();
    """)
    page.wait_for("Boolean(window.fail)")
    assert page.eval("!!view.session") == (stage == "send")
    assert page.eval("!!log.querySelector('.you') && !log.querySelector('.welcome')")
    page.eval("fail(Error('Could not start'))")
    page.wait_for("!view.sending")
    assert page.eval("!!log.querySelector('.welcome') && !log.querySelector('.you, .starting')")
    assert page.eval("[input.value, view.files[0].name, view.images[0].name]") == ["Try again", "notes.txt", "demo.png"]
    assert "Could not start" in page.eval("$('notice').textContent")


@pytest.mark.parametrize("prefix", ["!", "!!"])
def test_a_second_enter_does_not_start_another_session_for_a_shell_command(page, tmp_path, prefix):
    session.set_trust(tmp_path, True)
    page.eval(HOLD % "path === '/api/sessions' && body")
    page.eval("window.delayed = api; window.commands = []; api = async (path, body) => { "
              "if (!path.endsWith('/shell')) return delayed(path, body); commands.push(body); "
              "await new Promise(go => window.finishShell = go); }")
    page.eval(f"setInput('{prefix}echo local'); grow(); window.both = Promise.all([send(), send()]); void 0")
    page.wait_for("held.length > 0")
    starts = page.eval("held.length")
    page.eval("release()")
    page.wait_for("Boolean(window.finishShell)")
    assert starts == 1
    assert not page.eval("view.sending")  # The command itself can run for a long time.
    page.eval("finishShell(); both.then(() => true)")
    assert page.eval("commands") == [{"command": "echo local", "share": prefix == "!"}]
    assert page.eval("input.value") == ""


def test_failed_shell_session_creation_releases_the_send_guard(page):
    page.eval("window.originalApi = api; api = async (path, body) => { "
              "if (path === '/api/sessions' && body) throw Error('Not created'); "
              "return originalApi(path, body); }")
    page.eval("setInput('!echo local'); grow(); send().then(() => true)")
    assert page.eval("!view.sending && !view.session && input.value === '!echo local'")
    assert "Not created" in page.eval("$('notice').textContent")


def test_a_message_does_not_go_to_the_project_before_when_the_chosen_one_does_not_open(page, tmp_path):
    missing = str(tmp_path.resolve() / "not-there")
    before = page.eval("view.cwd")
    page.eval("window.realApi = api; window.asked = []; view.overview.ready = true; "
              "api = async (path, body) => { asked.push(path); "
              "if (path.startsWith('/api/state?cwd=')) { await new Promise((go) => window.fail = go); "
              "throw Error('That folder could not be opened.'); } " + CONNECTED + " }")
    page.eval(f"void openFolder({json.dumps(missing)})")
    page.wait_for("Boolean(window.fail)")
    page.eval("input.value = 'For the new project'; grow(); void send()")
    page.eval("fail()")
    page.wait_for("!view.sending && !view.opening")
    try:
        assert not [path for path in page.eval("asked") if path == "/api/sessions" or path.endswith("/message")]
        assert page.eval("view.cwd") == before and page.eval("view.going") is None
        assert where(page) == tmp_path.resolve().name
        assert page.eval(f"drafts[{json.dumps('new:' + missing)}]") == "For the new project"
        assert page.eval("input.value") == ""
    finally:
        page.eval("api = realApi")


def test_canonical_project_path_keeps_text_typed_while_opening(page, other):
    page.eval(HOLD % PROJECT)
    page.eval(f"void openFolder({json.dumps(other + '/.')})")
    page.wait_for('held.length === 1')
    page.eval("input.focus()")
    page.call('Input.insertText', {'text': 'Keep this draft'})
    page.eval('release()')
    page.wait_for('!view.opening && !view.going')
    assert page.eval('view.cwd') == other
    assert page.eval('[input.value, drafts[draftKey()]]') == ['Keep this draft', 'Keep this draft']


def test_unsent_child_message_returns_to_its_parent_and_keeps_attachments(page, tmp_path, other):
    session.set_trust(tmp_path, True)
    page.eval("api('/api/sessions', {}).then(({id}) => openSession(id)).then(() => true)")
    parent = page.eval('view.session')
    page.eval('newFromCurrent()')
    page.eval(HOLD % "path === '/api/sessions' && body")
    key = page.eval('draftKey()')
    page.eval("attach([new File(['test'], 'notes.txt', {type:'text/plain'})])")
    page.wait_for('view.files.length === 1 && !pendingAttachments().length')
    page.eval("setInput('  Original message  '); grow(); void send()")
    page.wait_for('held.length === 1')
    page.eval(f"void openFolder({json.dumps(other)})")
    page.eval('release()')
    page.wait_for('!view.sending && !view.opening')
    assert page.eval("input.value === '' && !view.files.length && !asked.some(p => p.endsWith('/message'))")
    page.eval("document.querySelector('#toasts .toast button').click()")
    page.wait_for("!view.opening && input.value === '  Original message  '")
    assert page.eval('[view.newParent, draftKey(), view.files[0].name]') == [parent, key, 'notes.txt']


def test_current_conversation_tracks_the_stream_even_when_the_overview_is_stale(page):
    page.eval("""
        view.session = 'live';
        const live = {id: 'live', title: 'Draft release notes', asked: 90, updated: 100, busy: false};
        view.overview.no_project.sessions = [{id: 'old', title: 'Older', updated: 100}, live];
        view.overview.pinned = [{...live, pinned: true}];
        view.overview.projects = [{path: '/demo', name: 'Demo', sessions: [
            {id: 'other', title: 'Build', updated: 100, busy: true}
        ]}];
        setState({id: 'live', project: null, busy: false}); drawSessions();
        setState({...view.state, busy: true, since: Date.now() / 1000 - 135});
    """)
    assert page.eval("document.querySelector('#conversation-list .current .meta').textContent") == "2m"
    status = """[Boolean(document.querySelector('#conversation-list .row:nth-child(2).current .dot.working')),
                 Boolean(document.querySelector('#pinned-list .current .dot.working')),
                 document.querySelector('#inbox .running').textContent]"""
    assert page.eval(status) == [True, True, '2']
    page.eval("drawSessions()")  # a late idle overview must not clear a live turn
    assert page.eval(status) == [True, True, '2']
    page.eval("view.overview.no_project.sessions[1].busy = view.overview.pinned[0].busy = true; "
              "drawSessions(); setState({...view.state, busy: false})")
    assert page.eval(status) == [False, False, '1']
    page.eval("setState({...view.state, elsewhere: true}); view.sectionsFolded.add('conversations'); drawSessions()")
    assert page.eval("!!document.querySelector('#conversations .side-head .dot.working')")
    assert page.eval("document.querySelector('#inbox .running').textContent") == '2'


def test_sidebar_times_sessions_from_the_request_even_after_completion(page):
    before, after, idle, boundaries = page.eval("""
        (() => {
          const now = Date.now() / 1000;
          const running = {id: 'running', busy: true, asked: now - 530, updated: now - 4};
          const finished = {id: 'finished', asked: now - 8000, updated: now - 6800};
          view.overview.no_project.sessions = [running, finished];
          seen.finished = now - 8000;
          const labels = () => {
            drawSessions();
            return [...document.querySelectorAll('#conversation-list .row')].map(row =>
              [row.classList.contains('unread'), row.querySelector('.meta').textContent]);
          };
          const before = labels();
          running.updated = now;
          markSeen(finished.id, finished.updated);
          const after = labels();
          running.busy = false;
          return [before, after, labels(), [59, 60, 119, 3600, 172799].map(s => when(now - s))];
        })()
    """)
    assert before == [[False, "8m"], [True, "2h"]]
    assert after == [[False, "8m"], [False, "2h"]]
    assert idle == [[True, "8m"], [False, "2h"]]
    assert boundaries == ["now", "1m", "1m", "1h", "1d"]


def test_sidebar_batches_seen_updates_instead_of_saving_the_whole_list_per_row(page):
    page.eval("""
        window.writes = 0;
        const save = Storage.prototype.setItem;
        Storage.prototype.setItem = function(key, value) {
            if (key === 'freehand.seen') writes++;
            return save.call(this, key, value);
        };
        view.overview.no_project.sessions = Array.from({length: 50}, (_, i) => ({id: `row${i}`, updated: 123}));
        view.session = 'row0'; drawSessions(); drawSessions();
    """)
    assert page.eval('writes') == 1
    assert page.eval("JSON.parse(localStorage.getItem('freehand.seen')).row1") == 123


def test_event_burst_leaves_room_for_saving_and_refreshes_again_afterwards(page):
    page.eval(HOLD % "path.startsWith('/api/state')")
    page.eval("view.state = {project: null}; "
              "for (let i = 0; i < 12; i++) show({type: 'title', title: `Update ${i}`})")
    assert page.eval('held.length') == 1
    assert page.eval("setInput('Keep this draft'); keepDraft(); saveDrafts(); freehandStorage.flush()")
    page.eval('release()')
    page.wait_for('held.length === 1')
    page.eval('release()')
    page.wait_for('!loadOverview.waiting.size')
    assert page.eval("asked.filter(path => path.startsWith('/api/state')).length") == 2


def test_leaving_an_opening_session_releases_its_connection_for_a_draft(page):
    page.eval("""
        const sendRequest = window.fetch;
        window.fetch = (path, options) => {
            if (path === '/api/sessions/slow?page=recent') {
                window.capturedRequest = options;
                return new Promise((resolve, reject) => options.signal?.addEventListener('abort', () => {
                    reject(new DOMException('Cancelled', 'AbortError'));
                }));
            }
            if (path === '/api/workbench/state') window.savePriority = options.priority;
            return sendRequest(path, options);
        };
        window.openingSlow = openSession('slow');
        clearSession();
    """)
    assert page.eval('Boolean(capturedRequest.signal?.aborted)')
    assert not page.eval('openingSlow')
    assert page.eval("setInput('Latest'); keepDraft(); saveDrafts(); freehandStorage.flush()")
    assert page.eval('savePriority') == 'high'


def test_switching_views_cancels_search_and_late_same_query_cannot_replace_new_results(page):
    page.eval("""window.requestsHeld = []; const sendApi = api;
        api = (path, body, signal) => path.startsWith('/api/search?')
          ? new Promise(resolve => requestsHeld.push({resolve, signal})) : sendApi(path, body, signal);
        search(true);""")
    page.call('Input.insertText', {'text': 'Notes'})
    page.wait_for('requestsHeld.length === 1')
    page.eval("$('tree-view').click()")
    page.wait_for('view.tree && requestsHeld[0].signal.aborted && view.overview.tree_revision !== undefined')
    page.eval('search(true)')
    page.call('Input.insertText', {'text': 'Notes'})
    page.wait_for('requestsHeld.length === 2')
    page.eval("requestsHeld[1].resolve({hits:[{id:'new', title:'Current notes'}]})")
    page.wait_for("$('session-search').textContent.includes('Current notes')")
    page.eval("requestsHeld[0].resolve({hits:[{id:'old', title:'Outdated notes'}]})")
    timeline.next_paint(page)
    assert page.eval("$('session-search').textContent.includes('Current notes') && !requestsHeld[1].signal.aborted")


@pytest.mark.parametrize('mode', ['list', 'tree'])
def test_click_focuses_the_loaded_draft_and_reselecting_keeps_the_stream(page, tmp_path, mode):
    from browser_ui import click
    from test_conversation_tree import saved

    first, other = [saved(tmp_path, title, i).name for i, title in enumerate(['First', 'Other'], 1)]
    page.eval(f"drafts['{first}'] = '已有草稿'; $('{mode}-view').click(); loadOverview().then(() => true)")
    page.eval('window.EventSource = class { close() {} }')  # No stream greeting to trigger a later focus.
    row = '.row:has([data-menu="session:{}"]) .name'
    page.wait_for(f"!!document.querySelector('{row.format(first)}')")
    click(page, row.format(first))
    page.wait_for(f"view.session === '{first}' && !!sessionReady")
    assert page.eval('document.activeElement === input && input.selectionStart === input.value.length')
    page.call('Input.imeSetComposition', {'text': 'ji xu', 'selectionStart': 5, 'selectionEnd': 5})
    assert page.eval('input.value') == '已有草稿ji xu'
    page.call('Input.insertText', {'text': '继续'})
    assert page.eval('input.value') == '已有草稿继续'
    page.eval("window.originalStream = view.stream; input.select()")
    page.eval(HOLD % "path.includes('?page=recent')")
    click(page, row.format(other))
    page.wait_for('held.length === 1')
    page.eval('window.slowSwitch = pendingSession.promise; void 0')
    click(page, row.format(first))
    assert page.eval('!pendingSession && held.length === 1 && document.activeElement === input')
    page.call('Input.insertText', {'text': '追加'})
    assert not page.eval('release(); slowSwitch')
    assert page.eval("view.stream === originalStream && input.value === '已有草稿继续追加'")

    # A control the user chose while the history was loading keeps the focus.
    click(page, row.format(other))
    page.wait_for('held.length === 1')
    page.eval('search(true); release()')
    page.wait_for(f"view.session === '{other}'")
    assert page.eval('document.activeElement === find && !input.value')


def test_switch_keeps_the_visible_chat_live_and_cancels_superseded_reads(page):
    first, slow, last = [timeline.long_session(1) for _ in range(3)]
    for sid in (first, slow, last):
        (session.sessions_dir() / sid / "messages.json").write_text('[{"time": 1}]', encoding="utf-8")
    page.eval(f'openSession("{first}")')
    page.eval('loadOverview().then(() => true)')
    page.eval("window.oldStream = view.stream; window.reads = []; window.realFetch = fetch; "
              "window.fail = null; fetch = (path, options) => { "
              f"if (!String(path).includes('/{slow}?page=recent')) return realFetch(path, options); "
              "reads.push(options.signal); return new Promise((resolve, reject) => { "
              "window.fail = () => reject(Error('offline')); options.signal?.addEventListener('abort', fail); }); }")
    row = f'''document.querySelector('[data-menu="session:{slow}"]').closest('.row')'''
    page.eval(f"{row}.click(); drawSessions(); {row}.click(); drawSessions()")
    assert page.eval("reads.length") == 1
    assert page.eval(f"{row}.getAttribute('aria-busy')") == "true"
    assert page.eval("view.stream === oldStream && oldStream.readyState === EventSource.OPEN")
    page.eval("fail()")
    page.wait_for("!$('notice').hidden")
    assert page.eval(f"!{row}.hasAttribute('aria-busy') && view.stream === oldStream")
    page.eval(f"{row}.click(); openSession('{last}')")
    assert page.eval("reads[1].aborted && oldStream.readyState === EventSource.CLOSED")
    assert page.eval("view.session") == last
    assert page.eval("$('notice').hidden && !document.querySelector('#sessions [aria-busy]')")


def test_live_replies_do_not_wait_for_a_project_overview(page):
    sid = timeline.long_session(1)  # outside the project the page started in
    page.eval(HOLD % "path.startsWith('/api/state?no_project=')")
    page.eval(f"void openSession('{sid}')")
    page.wait_for("held.length === 1")
    try:
        page.wait_for("view.stream?.readyState === EventSource.OPEN", timeout=3)
    finally:
        page.eval("release()")
    page.wait_for("view.cwd === null")
    assert page.eval("asked.filter(p => p.startsWith('/api/commands?')).length") == 1


def test_new_child_uses_the_visible_session_project_while_its_overview_is_pending(page):
    sid = timeline.long_session(1)
    page.eval(HOLD % "path.startsWith('/api/state?no_project=')")
    page.eval(f"openSession('{sid}').then(() => true)")
    page.wait_for("held.length === 1 && view.stream.readyState === EventSource.OPEN")
    assert page.eval("view.cwd !== null")
    page.eval("newFromCurrent(); setInput('child draft'); grow()")
    assert page.eval('[view.newParent, view.cwd, draftKey()]') == [sid, None, f'child:{sid}:']
    assert page.eval('held.length') == 1
    page.eval('release()')
    page.wait_for('!loadOverview.waiting.size')
    assert page.eval('[view.cwd, input.value, view.newParent]') == [None, 'child draft', sid]


@pytest.mark.parametrize("project", [True, False], ids=["project", "no-project"])
def test_new_conversation_uses_the_open_session_project_while_the_sidebar_loads(page, tmp_path, project):
    folder = page.eval("view.cwd")
    sid = session.create(tmp_path if project else None, interactive=True).name
    # New in a session starts its child, distinct from the project's top-level draft.
    dest = folder if project else None
    page.eval(f"openFolder({json.dumps(dest)}, '{sid}')")
    key = page.eval("draftKey()")
    assert key == f"child:{sid}:{dest or ''}"
    page.eval("setInput('Keep this draft'); grow(); attach([new File(['notes'], 'sample.txt', {type:'text/plain'})])")
    page.wait_for("view.files.length === 1")
    page.eval(f"openFolder({json.dumps(None if project else folder)})")
    page.eval("setInput('Other draft'); grow()")
    page.wait_for("!view.opening && !loadOverview.waiting.size")

    page.eval(HOLD % "path.startsWith('/api/state')")
    page.eval(f"openSession('{sid}')")
    assert page.eval("held.length") == 1
    page.eval("$('new').click()")
    assert page.eval("[draftKey(), input.value]") == [key, "Keep this draft"]
    assert page.eval("view.files.map(f => f.name)") == ["sample.txt"]
    assert page.eval("held.length") == 1  # The new conversation reuses the outstanding lookup.
    page.eval("setInput('Edited while loading'); grow(); release()")
    page.wait_for("!view.opening && !loadOverview.waiting.size")
    assert page.eval("[view.cwd, view.overview.cwd]") == [dest, dest]
    assert page.eval("[draftKey(), input.value, view.files[0].text]") == [key, "Edited while loading", "notes"]


@pytest.mark.parametrize("via_session", [True, False], ids=["session", "folder"])
def test_a_late_project_cannot_take_over_a_newer_draft(page, tmp_path, other, via_session):
    home = session.create(tmp_path, interactive=True).name
    page.eval(f"openFolder(view.cwd, '{home}')")
    page.wait_for("!loadOverview.waiting.size")
    key = page.eval("setInput('Home draft'); grow(); draftKey()")
    page.eval(HOLD % PROJECT)
    if via_session:
        away = session.create(other, interactive=True).name
        page.eval(f"openSession('{away}')")
        page.eval("$('new').click()")
    else:
        page.eval(f"void openFolder({json.dumps(other)})")
    away_key = f"child:{away}:{other}" if via_session else f"new:{other}"
    assert page.eval("draftKey()") == away_key
    page.eval("setInput('Away draft'); grow()")
    assert page.eval("held.length") == 1
    page.eval(f"openSession('{home}')")
    page.eval("$('new').click()")
    assert page.eval("[draftKey(), input.value]") == [key, "Home draft"]
    page.eval("release()")
    page.wait_for("!loadOverview.waiting.size && !view.opening")
    assert page.eval("[draftKey(), input.value]") == [key, "Home draft"]
    assert page.eval(f"drafts[{json.dumps(away_key)}]") == "Away draft"


def test_known_project_can_send_a_child_before_the_reused_overview_returns(page, tmp_path):
    session.set_trust(tmp_path, True)
    sid = session.create(tmp_path, interactive=True).name
    folder = page.eval("view.cwd")
    page.eval("api('/api/projects', {path:view.cwd})")
    page.eval("setInput('Project draft'); grow(); openFolder(null)")
    page.wait_for(f"!loadOverview.waiting.size && view.overview.projects.some(p => p.path === {json.dumps(folder)})")
    page.eval(HOLD % PROJECT)
    page.eval(f"openSession('{sid}')")
    page.eval("$('new').click(); setInput('Child message'); grow()")
    assert page.eval("[held.length, !!view.opening, view.newParent, view.cwd]") == [1, False, sid, folder]
    page.eval("""const heldApi = api;
      api = async (path, body, ...rest) => {
        if (path === '/api/sessions' && body) { window.created = body; return {id: null}; }
        return heldApi(path, body, ...rest);
      }; void send()""")
    page.wait_for("!!window.created && !view.sending")
    assert page.eval("[created.cwd, created.parent, input.value]") == [folder, sid, 'Child message']
    page.eval("release()")
    page.wait_for("!loadOverview.waiting.size")
    assert page.eval("[view.overview.cwd, input.value]") == [folder, 'Child message']
    page.eval("openFolder(view.cwd)")
    assert page.eval("[view.newParent, input.value]") == [None, 'Project draft']


@pytest.mark.parametrize("stage", ["preview", "confirmation", "result"])
def test_undo_stays_with_the_chat_that_requested_it(page, stage):
    first, other = timeline.long_session(1), timeline.long_session(1)
    page.eval(f"openSession('{first}')")
    page.eval("""
        window.originalApi = api;
        window.posts = [];
        const original = view.state;
        api = async (path, body, signal) => {
          if (path.endsWith('/changes') && !window.preview) {
            return new Promise(resolve => window.preview = () => resolve({
              files: [{status: 'A', path: 'first.txt'}], label: 'First change'
            }));
          }
          if (path.endsWith('/undo')) {
            posts.push(path);
            return new Promise(resolve => window.result = () => resolve({state: original, files: [{}]}));
          }
          return originalApi(path, body, signal);
        };
        window.pendingUndo = undo().then(() => window.finishedUndo = true);
        void 0;
    """)
    if stage != "preview":
        page.eval("preview()")
        page.wait_for("dialog.open && dialog.textContent.includes('first.txt')")
    confirm = "dialog.querySelector('.row button:last-child').click()"
    if stage == "result":
        page.eval(confirm)
        page.wait_for("Boolean(window.result)")
    page.eval(f"openSession('{other}')")
    page.eval({"preview": "preview()", "confirmation": confirm, "result": "result()"}[stage])
    page.wait_for("window.finishedUndo || dialog.open || Boolean(window.result)")
    assert not page.eval("dialog.open")
    assert page.eval("posts") == ([f"/api/sessions/{first}/undo"] if stage == "result" else [])
    assert page.eval("pendingUndo")
    assert page.eval("view.state.id") == other


def test_late_effort_response_does_not_replace_the_active_turn_in_another_chat(page):
    first, second = timeline.long_session(1), timeline.long_session(1)
    page.eval(f"openSession('{first}')")
    page.eval("window.realApi = api; api = async (path, body) => { "
              "const reply = await realApi(path, body); "
              "if (path.endsWith('/config')) await new Promise(resolve => window.finish = resolve); "
              "return reply; }; window.change = setEffort('low'); void 0")
    page.wait_for("Boolean(window.finish)")
    page.eval(f"openSession('{second}')")
    page.eval("setState({...view.state, busy: true, reasoning_effort: 'high'}); "
              "finish(); change")
    assert page.eval("[view.state.id, effortNow(), $('send').title]") == [second, 'high', 'Stop (Esc)']


def test_a_slow_command_list_cannot_replace_the_next_sessions_commands(page):
    first, last = timeline.long_session(1), timeline.long_session(1)
    page.eval(HOLD % f"path.startsWith('/api/commands?') && path.includes('{first}')")
    page.eval("const original = loadCommands; window.lists = []; "
              "loadCommands = (...args) => { const list = original(...args); lists.push(list); return list; }")
    page.eval(f"openSession('{first}')")
    page.wait_for("held.length > 0")
    page.eval(f"openSession('{last}')")
    page.eval("lists.at(-1)")
    page.eval("window.currentList = view.commands; release()")
    page.eval("Promise.all(lists)")
    assert page.eval("view.commands === currentList")


def test_history_timeout_keeps_the_previous_session_and_allows_retry(page):
    first, slow = timeline.long_session(1), timeline.long_session(1)
    page.eval(f"openSession('{first}')")
    page.eval("window.realTimer = setTimeout; window.realFetch = fetch; "
              "setTimeout = (fn, ms, ...args) => ms === 30000 ? (window.expire = fn, 0) : realTimer(fn, ms, ...args); "
              "fetch = (url, options) => !String(url).includes('?page=recent') ? realFetch(url, options) : "
              "new Promise((resolve, reject) => options.signal.addEventListener('abort', () => reject(Error())));")
    page.eval(f"const waiting = guard(openSession)('{slow}'); expire(); waiting")
    assert page.eval("$('notice').textContent.includes('timed out') && !pendingSession")
    assert page.eval("view.session") == first
    page.eval(f"setTimeout = realTimer; fetch = realFetch; openSession('{slow}')")
    assert page.eval("view.session") == slow


def test_activity_follows_a_turn_that_leaves_the_first_page(page):
    badges = page.eval("""(() => {
      const data = view.overview;
      const old = {id: 'old', title: 'Long build', asked: 100, updated: 100, busy: true};
      const draw = () => {
        noticeFinished(data);
        drawSessions();
        return [...document.querySelectorAll('#inbox .badge:not([hidden])')].map(b => b.title);
      };
      data.no_project.sessions = [old];
      const before = draw();
      data.no_project.sessions = [{id: 'new', title: 'Recent', asked: 200, updated: 200}];
      data.activity = [old];
      old.question_count = 2;
      const running = draw();
      Object.assign(old, {busy: false, updated: 300, question_count: 0});
      const done = draw();
      markSeen(old.id, old.updated);
      return [before, running, done, draw(), $('conversation-list').querySelector('.name').textContent];
    })()""")
    assert badges == [["Running: 1"], ["To answer: 1", "Running: 1"], ["Needs review: 1"], [], "Recent"]


def test_search_rename_refreshes_name_and_body_matches_before_another_edit(page, tmp_path):
    from test_conversation_tree import saved

    folder = saved(tmp_path, 'AlphaOne', 1)
    (folder / 'log').mkdir(exist_ok=True)
    (folder / 'log/journal.jsonl').write_text('{"kind":"user","text":"Find this body"}\n')
    page.eval('loadOverview().then(() => true)')
    page.eval("search(true); find.value = 'AlphaOne'; find.dispatchEvent(new Event('input'))")
    page.wait_for("view.found?.q === 'alphaone' && view.found.hits.length === 1")
    page.eval("""const renameHit = () => {
        const row = $('session-search').querySelector('.row');
        row.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true}));
        [...document.querySelectorAll('.pop button')].find(b => b.textContent === 'Rename').click();
        return $('dialog').querySelector('input');
    };
    renameHit().value = 'AlphaNew'; $('dialog').querySelector('button.ink').click()""")
    page.wait_for("view.found?.q === 'alphaone' && !view.found.hits.length")
    assert page.eval("!$('session-search').querySelector('.row')")
    page.eval("find.value = 'this body'; find.dispatchEvent(new Event('input'))")
    page.wait_for("view.found?.q === 'this body' && view.found.hits.length === 1")
    page.eval("renameHit().value = 'Final'; $('dialog').querySelector('button.ink').click()")
    page.wait_for("view.found?.hits[0]?.title === 'Final'")
    assert page.eval('renameHit().value') == 'Final'
    page.eval("$('dialog').querySelector('button.ink').click()")
    assert session.info(folder)['title'] == 'Final'
