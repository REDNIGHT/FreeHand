"""The browser interface in a real headless Chromium, beyond a turn: another process's turn followed, sessions that
finish in the background, the drawer beside the input, settings that ask first, a reply stopped midway, images sent
again, messages edited in place, text files attached, the sidebar complete, pins and archives, keys. Offline: the
model APIs are scripted (fakes.py), and Chromium is driven over the DevTools protocol (test_web_e2e.CDPPage)."""
from __future__ import annotations

import base64
import json
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import test_web_e2e as e2e
from browser_ui import review_screenshots
from fakes import FakeResponses, call, say, send_json, send_sse, stream_events
from freehand import server, session, usercommands
from freehand.runtime.agent import Agent

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5E"
                       "rkJggg==")
_type, _press = e2e._type, e2e._press


@pytest.fixture()
def page(chrome_binary):
    p = e2e.CDPPage(chrome_binary)
    try:
        yield p
    finally:
        p.close()


def serve(tmp_path, url, page, before=None):
    """The page of a server on *tmp_path*, its model at *url*; *before*: a script run in the page before its own."""
    httpd, hub = server.make_server(tmp_path, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    session.save_setting("api_base", url)
    session.set_trust(tmp_path, True)
    if before:
        page.call("Page.addScriptToEvaluateOnNewDocument", {"source": before})
    page.navigate(server.address(httpd, hub))
    page.wait_for("typeof view !== 'undefined' && Boolean(view.overview)"
                  " && Boolean(document.querySelector('#log .welcome'))"
                  " && [...document.querySelectorAll('#log .welcome img')].filter(i => i.checkVisibility())"
                  ".every(i => i.complete && i.naturalHeight > 0)")
    return httpd, hub


def stop(httpd, *fakes):
    httpd.shutdown()
    httpd.server_close()
    for f in fakes:
        f.close()


def send(page, text):
    _type(page, text)
    _press(page, "Enter", 13)


def key(page, k, code, vk, modifiers=0):
    for kind in ("keyDown", "keyUp"):
        page.call("Input.dispatchKeyEvent", {"type": kind, "key": k, "code": code, "windowsVirtualKeyCode": vk,
                                             "modifiers": modifiers})


IDLE = "view.state && !view.state.busy && !view.state.elsewhere"


def test_a_turn_run_by_another_process_is_followed_and_what_is_sent_meanwhile_stays(tmp_path, isolated_home, page):
    def slow(body):
        time.sleep(2.5)
        return [say("answered in the terminal")]
    srv = FakeResponses([[say("first")], slow])
    httpd, hub = serve(tmp_path, srv.url, page)
    try:
        send(page, "hello")
        page.wait_for(f"{IDLE} && view.sent.length === 1")
        other = Agent(session.sessions_dir() / page.eval("view.session"))       # the terminal, on this session
        other.log_to_stderr = False
        other.start()
        threading.Thread(target=other.submit, args=("asked in the terminal",), daemon=True).start()
        page.wait_for("view.state.elsewhere && document.body.innerText.includes('asked in the terminal')")
        assert page.eval("document.getElementById('composer').classList.contains('busy')")
        assert page.eval("Boolean(document.querySelector('.turn.live'))")              # Working, with its time
        assert page.eval("document.title").startswith("● ")
        assert "another Freehand window or terminal" in page.eval("$('hint').textContent")
        send(page, "me too")
        page.wait_for("$('notice').textContent.includes('another Freehand window or terminal')")
        assert page.eval("document.getElementById('input').value") == "me too"          # kept, not dropped
        page.wait_for(f"{IDLE} && document.body.innerText.includes('answered in the terminal')", timeout=20)
        page.wait_for("$('notice').hidden")                     # "send it once that turn is done": it is
        assert not page.eval("Boolean(document.querySelector('.turn.live'))")
        assert not page.eval("document.title").startswith("● ")
        assert not page.exceptions, page.exceptions
    finally:
        stop(httpd, srv)


NOTIFY = """window.__notes = [];
window.Notification = class { constructor(title, o) { this.title = title; this.body = o.body; __notes.push(this); }
  close() {} static get permission() { return "granted"; } static requestPermission() { return "granted"; } };"""


def test_a_session_that_finishes_in_the_background_notifies_and_its_notification_opens_it(tmp_path, isolated_home,
                                                                                          page):
    def slow(body):
        time.sleep(2)
        return [say("done in the background")]
    srv = FakeResponses([slow])
    session.save_setting("notify", "system")
    httpd, hub = serve(tmp_path, srv.url, page, before=NOTIFY)
    try:
        c = hub.create(tmp_path)
        c.send("work on it")
        page.eval("document.hasFocus = () => false")             # the person is in another window
        page.eval("loadOverview()")
        page.wait_for(f"view.busyIds.has({c.dir.name!r}) && document.title.startsWith('● ')")
        while hub.busy():
            time.sleep(0.1)
        page.eval("loadOverview()")
        page.wait_for("__notes.length === 1")
        assert page.eval("[__notes[0].title, __notes[0].body]") == ["work on it", "The model is done."]
        assert page.eval("document.title").startswith("✓ ")                 # finished, not seen yet
        page.eval("__notes[0].onclick()")
        page.wait_for(f"view.session === {c.dir.name!r} && document.body.innerText.includes('done in the background')")
        page.wait_for("!document.title.startsWith('✓ ')")
        assert not page.exceptions, page.exceptions
    finally:
        stop(httpd, srv)


# The desktop app: an unsigned build's page has its permission denied (macOS refuses the app), so the page leaves
# notifications to the app's own process, which shows its own card (desktop/notice.js).
DESKTOP_NOTIFY = """window.__notes = []; window.__desk = [];
window.Notification = class { constructor(title, o) { __notes.push(title); } close() {}
  static get permission() { return "denied"; } static requestPermission() { return "denied"; } };
window.freehandDesktop = { platform: 'darwin', attention() {}, focus() {},
  notify: (title, body, id, look) => __desk.push([title, body, id, look]),
  onCommand: (fn) => { window.__command = fn; } };"""


NOTIFY_SWITCH = """document.querySelector('#dialog .switch[aria-label="Notify when a reply is ready"]')"""


@pytest.mark.parametrize("desktop,mode", [(False, None), (True, None), (True, "bell"), (True, "off")])
def test_background_count_does_not_enable_reply_cards(tmp_path, isolated_home, page, desktop, mode):
    if mode:
        session.save_setting("notify", mode)
    srv = FakeResponses([])
    httpd, hub = serve(tmp_path, srv.url, page, before=DESKTOP_NOTIFY if desktop else NOTIFY)
    try:
        page.wait_for(f"view.notify === {json.dumps(mode)}")
        if desktop:
            page.eval("window.count = 0; freehandDesktop.attention = () => count++; true")
        page.eval("document.hasFocus = () => false; ended('demo', 'Report', 'The model is done.')")
        assert page.eval("__notes.length") == 0
        if desktop:
            assert page.eval("[count, __desk.length]") == [1, 0]
        page.eval("void openSettings('defaults')")
        page.wait_for(f"Boolean({NOTIFY_SWITCH})")
        assert page.eval(f"{NOTIFY_SWITCH}.getAttribute('aria-checked')") == "false"
        assert session.load_settings().get("notify") == mode
        assert not page.exceptions, page.exceptions
    finally:
        stop(httpd, srv)


def test_in_the_desktop_app_a_finished_session_notifies_through_the_app(tmp_path, isolated_home, page):
    def slow(body):
        time.sleep(2)
        return [say("done in the background")]
    srv = FakeResponses([slow])
    httpd, hub = serve(tmp_path, srv.url, page, before=DESKTOP_NOTIFY)
    pane = "document.querySelector('#dialog .pane')"
    try:
        page.eval("void openSettings('defaults')")
        page.wait_for(f"Boolean({pane}) && {pane}.textContent.includes('Notifications')")
        page.eval(f"{NOTIFY_SWITCH}.click()")
        deadline = time.time() + 10
        while session.load_settings().get("notify") != "system" and time.time() < deadline:
            time.sleep(0.05)
        assert session.load_settings().get("notify") == "system"     # on, though the page's permission is denied
        assert "Notifications are blocked" not in page.eval(f"{pane}.textContent")
        page.eval("document.getElementById('dialog').close()")
        page.wait_for("view.notify === 'system'")

        c = hub.create(tmp_path)
        c.send("work on it")
        page.eval("document.hasFocus = () => false")
        page.eval("loadOverview()")
        page.wait_for(f"view.busyIds.has({c.dir.name!r})")
        while hub.busy():
            time.sleep(0.1)
        page.eval("loadOverview()")
        page.wait_for("__desk.length === 1")
        assert page.eval("__desk[0].slice(0, 3)") == ["work on it", "The model is done.", c.dir.name]
        dark = page.eval("getComputedStyle(document.documentElement).colorScheme === 'dark'")
        assert page.eval("__desk[0][3]") == {"ok": True, "dark": dark, "lang": "en"}    # the card's look
        assert page.eval("__notes.length") == 0                  # not the page's own, which the app would lose
        page.eval(f"__command('session', {c.dir.name!r})")       # its notification was clicked
        page.wait_for(f"view.session === {c.dir.name!r} && document.body.innerText.includes('done in the background')")
        assert not page.exceptions, page.exceptions
    finally:
        stop(httpd, srv)


def test_the_drawer_leaves_the_input_in_sight_and_closes_from_beside_it(tmp_path, isolated_home, page):
    srv = FakeResponses([[call("bash", 1, command="echo hi > made.txt")], [say("made it")]])
    httpd, hub = serve(tmp_path, srv.url, page)
    clear = """(() => { const d = $('drawer').getBoundingClientRect();
        return ['send', 'model', 'composer'].every((id) => $(id).getBoundingClientRect().right <= d.left + 0.5); })()"""
    try:
        send(page, "make a file")
        page.wait_for(f"{IDLE} && document.body.innerText.includes('made it')")
        for width in (1600, 1320, 1000, 800):
            page.set_viewport(width, 800)
            page.eval("showChanges()")
            page.wait_for("!$('drawer').hidden && view.drawer === 'changes'")
            # The sidebar slides off screen at the breakpoint. Measure the final layout, not an in-between frame.
            page.wait_for("!$('side').getAnimations().some(a => a.transitionProperty === 'transform')")
            assert page.eval(clear), f"the drawer covers the input at {width}px"
            # Crossing the overlay breakpoint can leave the sidebar mid-slide after the drawer is ready.
            page.wait_for("!$('side').getAnimations().some(a => a.transitionProperty === 'transform')")
            assert page.eval("$('side').getBoundingClientRect().right <= 0") == (width <= 1320)
            assert page.eval("document.documentElement.scrollWidth - innerWidth") <= 1
        page.eval("$('menu').click()")                        # the sidebar, over the page beside the drawer
        page.wait_for("$('app').classList.contains('nav') && getComputedStyle($('scrim')).display === 'block'")
        page.eval("$('scrim').click()")
        assert not page.eval("$('app').classList.contains('nav')") and not page.eval("$('drawer').hidden")
        page.set_viewport(700, 800)                           # a phone: the drawer over the page, a tap beside it
        page.wait_for("getComputedStyle($('scrim')).display === 'block'")
        page.eval("document.elementFromPoint(20, 400).click()")
        page.wait_for("$('drawer').hidden && view.drawer === null")
        page.set_viewport(390, 800)                           # and the sidebar likewise
        page.eval("$('menu').click()")
        page.wait_for("$('app').classList.contains('nav')")
        page.eval("document.elementFromPoint(370, 400).click()")
        page.wait_for("!$('app').classList.contains('nav')")
        assert not page.exceptions, page.exceptions
    finally:
        stop(httpd, srv)


def test_overview_changes_follow_a_running_turn_and_an_undo(tmp_path, isolated_home, page):
    release_reply = threading.Event()

    def finish(_body):
        release_reply.wait(20)
        return [say("made one")]

    srv = FakeResponses([[call("bash", 1, command="echo 1 > a1 && echo 2 > a2")], [say("made two")],
                         [call("bash", 2, command="echo 3 > b1")], finish])
    work = tmp_path / "work"                              # not the home the fixture made beside it
    work.mkdir()
    httpd, hub = serve(work, srv.url, page)
    count = "document.querySelector('.overview-changes .overview-hint')?.textContent"
    title = "document.querySelector('.overview-changes').title"
    try:
        send(page, "first message")
        page.wait_for(f"{IDLE} && view.changes?.files.length === 2")
        page.eval("document.querySelector('.workspace-menu').click()")
        page.wait_for(f"{count} === '2 files'")
        assert "since “first message”" in page.eval(title)
        page.eval("closeMenus()")
        send(page, "second message")
        page.wait_for("view.state.busy")
        page.eval("document.querySelector('.workspace-menu').click()")
        page.wait_for(f"view.state.busy && {count} === '1 file'", timeout=10)
        assert "since “second message”" in page.eval(title)       # updates while the menu and turn stay open
        release_reply.set()
        page.wait_for(f"{IDLE} && document.body.innerText.includes('made one')", timeout=20)
        page.eval("document.querySelector('.overview-changes').click()")
        page.wait_for("$('drawer-title').textContent === 'Changes since “second message”'")
        page.eval("[...document.querySelectorAll('#drawer-body button')].find(b => b.textContent === 'Undo these')"
                  ".click()")
        page.wait_for("document.getElementById('dialog').open")
        page.eval("[...document.querySelectorAll('#dialog button')].find(b => b.textContent.startsWith('Yes')).click()")
        # what an undo would now put back: the first message's changes, said to be since it
        page.wait_for("view.changes?.files.length === 2 && view.changes.label === 'first message'")
        page.eval("document.querySelector('.workspace-menu').click()")
        page.wait_for(f"{count} === '2 files' && {title}.includes('since “first message”')")
        page.wait_for("$('drawer-title').textContent === 'Changes since “first message”'")
        assert not (work / "b1").exists() and (work / "a1").exists()
        assert not page.exceptions, page.exceptions
    finally:
        release_reply.set()
        stop(httpd, srv)


def test_settings_ask_before_removing_or_replacing_and_say_what_they_did(tmp_path, isolated_home, page, monkeypatch):
    monkeypatch.setattr("freehand.ui._fetch_models", lambda cfg: [])
    srv = FakeResponses([])
    httpd, hub = serve(tmp_path, srv.url, page)
    pane = "document.querySelector('#dialog .pane')"
    click = "[...document.querySelectorAll('#dialog button')].find(b => b.textContent === %s).click()"
    try:
        # a connection: added with its key, then deleted only once that is confirmed
        anywhere = "[...document.querySelectorAll('dialog[open] button')].find(b => b.textContent === %s).click()"
        key = "document.querySelector('#dialog input[aria-label=\"API key\"]')"
        page.eval("void openSettings('account', 'deepseek')")
        page.wait_for(f"Boolean({key})")
        page.eval(f"{key}.value = 'sk-test'; "      # kept off the default, which cannot be deleted
                  "document.querySelector('#dialog [aria-label=\"Use for new conversations\"]').click()")
        page.eval(click % "'Add connection'")
        page.wait_for("$('toasts').textContent.includes('Connection added')")
        page.wait_for(f"{pane}.textContent.includes('Delete connection')")
        page.eval(click % "'Delete connection'")
        page.wait_for("document.body.textContent.includes('Delete connection?')")
        page.eval(anywhere % "'Cancel'")
        page.wait_for("!document.body.textContent.includes('Delete connection?')")
        assert page.eval(f"{pane}.textContent.includes('DeepSeek')")
        page.eval(click % "'Delete connection'")
        page.wait_for("document.body.textContent.includes('Delete connection?')")
        page.eval("[...document.querySelectorAll('dialog[open] button.danger')].pop().click()")
        page.wait_for(f"!{pane}.textContent.includes('DeepSeek')")

        page.eval("[...document.querySelectorAll('#dialog nav button')].find(b => b.dataset.tab === 'mcp').click()")
        fill = ("(() => { const f = [...document.querySelectorAll('#dialog .pane form input')];"
                " const set = (n, v) => { f[n].value = v; f[n].dispatchEvent(new Event('input')); };"
                " set(0, 'files'); set(1, %s); document.querySelector('#dialog .pane form').requestSubmit(); })()")
        page.eval(fill % "'echo one'")
        page.wait_for("$('toasts').textContent.includes('Files added')")
        page.eval(fill % "'echo two'")
        page.wait_for(f"{pane}.textContent.includes('There is a server named files already. Replace it?')")
        page.eval(click % "'Replace'")
        page.wait_for(f"{pane}.textContent.includes('echo two')")
        assert session.load_settings()["mcp_servers"]["files"]["command"] == "echo"
        assert session.load_settings()["mcp_servers"]["files"]["args"] == ["two"]
        page.eval(click % "'Remove'")
        page.wait_for(f"{pane}.textContent.includes('Remove files?')")
        page.eval(click % "'Remove'")
        page.wait_for(f"{pane}.textContent.includes('No MCP servers yet.')")
        page.eval("document.getElementById('dialog').close()")

        base = server.address(httpd, hub).split("/?")[0]
        page.call("Browser.setPermission", {"permission": {"name": "notifications"}, "setting": "denied",
                                            "origin": base})
        page.eval("void openSettings('defaults')")
        page.wait_for(f"Boolean({pane}) && {pane}.textContent.includes('Notifications')")
        page.eval(f"{NOTIFY_SWITCH}.click()")
        page.wait_for(f"{pane}.textContent.includes('Notifications are blocked for this page')")
        assert session.load_settings().get("notify") is None
        assert not page.exceptions, page.exceptions
    finally:
        stop(httpd, srv)


class Stalls:
    """Streams the start of a reply, then waits (until closed); every later request is answered at once."""

    def __init__(self):
        self.requests, self.stop = [], threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                outer.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                if len(outer.requests) > 1:
                    send_sse(self, stream_events({"id": "r", "status": "completed", "model": "fake",
                                                  "output": [say("going on")], "usage": {}}))
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for delta in ("Half of ", "a reply"):
                    ev = {"type": "response.output_text.delta", "output_index": 0, "delta": delta}
                    self.wfile.write(f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n".encode())
                self.wfile.flush()
                outer.stop.wait(30)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()


def test_a_reply_stopped_midway_stays_and_the_model_goes_on_from_it(tmp_path, isolated_home, page):
    srv = Stalls()
    httpd, hub = serve(tmp_path, srv.url, page)
    try:
        send(page, "tell me")
        page.wait_for("document.body.innerText.includes('Half of a reply')")
        _press(page, "Escape", 27)
        page.wait_for(f"{IDLE} && document.body.innerText.includes('the model has what it wrote so far')")
        page.eval("window.__beforeReload = 1; location.reload()")
        page.wait_for("!window.__beforeReload && (typeof view !== 'undefined' && view.state) "
                      "&& Boolean(document.querySelector('.say.cut'))")
        assert page.eval("document.querySelector('.say.cut').dataset.raw") == "Half of a reply"
        send(page, "go on")
        page.wait_for("document.body.innerText.includes('going on')")
    finally:
        stop(httpd, srv)
    assert "Half of a reply" in json.dumps(srv.requests[1]["input"])


@pytest.mark.parametrize("after_tool", [False, True])
def test_try_again_keeps_images_and_completed_steps(tmp_path, isolated_home, page, after_tool, monkeypatch):
    bodies = []
    answer = "Build #42 passed." if after_tool else "answer 2"
    if after_tool:
        monkeypatch.setattr(Agent, "_retry_limit", lambda self, key: 0)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            if len(bodies) == (2 if after_tool else 1):
                if after_tool:
                    send_json(self, 502, {"error": {"message": "Bad Gateway"}})
                else:
                    send_json(self, 401, {"error": {"message": "bad key"}})
                return
            output = [say(answer)]
            if after_tool and len(bodies) == 1:
                output = [call("bash", 1, command="echo checkpoint-42; echo done >> progress.txt",
                               description="Check the latest build")]
            send_sse(self, stream_events({"id": "r", "status": "completed", "model": "fake",
                                          "output": output, "usage": {}}))
    fake = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    project = tmp_path / "project"
    project.mkdir()                                  # rewind snapshots must not capture the test's own state
    httpd, hub = serve(project, f"http://127.0.0.1:{fake.server_address[1]}", page)
    try:
        page.eval(f"view.images.push({{name: 'dot.png', data: {base64.b64encode(PNG).decode()!r}, "
                  "url: 'data:image/png;base64,' + " + repr(base64.b64encode(PNG).decode()) + "}); drawThumbs()")
        send(page, "Check the latest build for this change." if after_tool else "what is in it")
        page.wait_for("Boolean(document.querySelector('.receipt.err .again'))", timeout=20)
        if after_tool:
            start = page.eval("performance.timeOrigin")
            page.call("Page.reload")
            page.wait_for(f"performance.timeOrigin !== {start} && Boolean(document.querySelector('.again'))")
            review_screenshots(page, "try-again-error")
        page.eval("document.querySelector('.receipt.err .again').click()")
        page.wait_for(f"{IDLE} && document.body.innerText.includes('{answer}')", timeout=20)
        if after_tool:
            review_screenshots(page, "try-again-resumed")
            assert any(i.get("type") == "function_call_output" and "checkpoint-42" in i["output"]
                       for i in bodies[-1]["input"])
            assert (project / "progress.txt").read_text().splitlines() == ["done"]
            controller = hub.controller(page.eval("view.session"))
            assert len(controller.messages()) == controller.asked_count() == 1
            start = page.eval("performance.timeOrigin")
            page.call("Page.reload")
            page.wait_for(f"performance.timeOrigin !== {start} && document.body?.innerText.includes('{answer}')")
            assert not page.eval("Boolean(document.querySelector('.again'))")
        assert page.eval("document.querySelectorAll('.you').length") == 1
        assert page.eval("document.querySelectorAll('.you .pics img').length") == 1
        assert not page.exceptions, page.exceptions
    finally:
        stop(httpd)
        fake.shutdown()
        fake.server_close()
    assert len(bodies) == (3 if after_tool else 2)
    assert all('"input_image"' in json.dumps(b["input"]) for b in bodies)
    assert bodies[-1]["input"] == bodies[-2]["input"]


def test_text_files_go_with_a_message_and_other_files_are_refused_or_given_as_paths(tmp_path, isolated_home, page):
    srv = FakeResponses([[say("read it")]])
    notes = tmp_path / "notes.py"
    notes.write_text("print('```')\n")
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.4 binary")
    httpd, hub = serve(tmp_path, srv.url, page)
    try:
        doc = page.call("DOM.getDocument")["root"]["nodeId"]
        node = page.call("DOM.querySelector", {"nodeId": doc, "selector": "#file"})["nodeId"]
        page.call("DOM.setFileInputFiles", {"nodeId": node, "files": [str(notes), str(pdf)]})
        page.wait_for("document.querySelectorAll('#thumbs .file').length === 2")
        page.wait_for("$('toasts').textContent.includes('only images and text files')")
        send(page, "look at this")
        page.wait_for("$('notice').textContent.includes('Remove or reattach')")
        assert not srv.requests
        assert page.eval("input.value") == "look at this"
        page.eval("$('thumbs').querySelector('.bad button').click(); send()")
        page.wait_for("document.body.innerText.includes('read it')")
    finally:
        stop(httpd, srv)
    sent = srv.requests[0]["input"][0]["content"][0]["text"]
    assert sent.endswith("look at this\n\nnotes.py:\n````py\nprint('```')\n````")   # a fence longer than its own


def test_older_desktop_bridges_show_file_cards_without_native_previews(tmp_path, isolated_home, page):
    srv = FakeResponses([])
    stub = "window.freehandDesktop = { platform: 'linux', pathFor: (f) => '/data/' + f.name };"
    httpd, hub = serve(tmp_path, srv.url, page, before=stub)
    try:
        page.eval("attach([new File(['%PDF'], 'my paper.pdf', {type: 'application/pdf'})])")
        assert page.eval("$('input').value") == ''
        assert page.eval("view.files[0].path") == '/data/my paper.pdf'
        assert page.eval("document.querySelector('.file-card-name').textContent") == 'my paper.pdf'
        page.eval("attach([new File(['x = 1'], 'a.py', {type: 'text/x-python'})], true)")     # Shift: paths
        assert page.eval("$('input').value") == '/data/a.py '
    finally:
        stop(httpd, srv)


def _listed(d, title, asked):
    session.set_title(d, title)
    (d / "messages.json").write_text(json.dumps([{"items": 0, "commit": None, "text": title, "time": asked}]))


def test_sidebar_limits_apply_independently_without_limiting_history(tmp_path, isolated_home, page):
    srv = FakeResponses([])
    for i in range(4):
        folder = tmp_path / f"project-{i}"
        folder.mkdir()
        _listed(session.create(None, interactive=True), f"Conversation {i}", 1000 + i)
        for j in range(3):
            _listed(session.create(folder, interactive=True), f"Session {j}", 2000 + i * 10 + j)
    session.save_setting("web_sidebar_limits", {"conversations": 1, "sessions": 2, "projects": 3})
    httpd, hub = serve(folder, srv.url, page)
    try:
        counts = "['#conversation-list .row', '#project-list .here .row', '#project-list .proj']" \
                 ".map(s => document.querySelectorAll(s).length)"
        assert page.eval(counts) == [1, 2, 3]
        page.eval("document.querySelector('#conversation-list .all').click()")
        page.wait_for("document.querySelectorAll('#history-list .row').length === 4")
        page.eval("$('history-back').click()")
        assert page.eval(counts) == [1, 2, 3]
        session.save_setting("web_sidebar_limits", {"projects": 1, "sessions": 0})
        page.eval("void loadOverview()")
        page.wait_for(f"JSON.stringify({counts}) === '[3,3,1]'")
    finally:
        stop(httpd, srv)


def test_the_sidebar_lists_every_project_and_session_and_search_finds_projects(tmp_path, isolated_home, page):
    srv = FakeResponses([])
    here = (tmp_path / "here").resolve()
    here.mkdir()
    for i in range(server.MAX_LISTED + 2):
        folder = (tmp_path / f"proj-{i:02d}").resolve()
        folder.mkdir()
        _listed(session.create(folder, interactive=True), f"in {i}", 2000.0 + i)
    crowded = (tmp_path / "proj-00").resolve()
    for i in range(server.MAX_LISTED):
        _listed(session.create(crowded, interactive=True), f"more {i}", 500.0 + i)
    for i in range(9):
        _listed(session.create(here, interactive=True), f"recent {i}", 3000.0 + i)
    httpd, hub = serve(here, srv.url, page)
    try:
        page.set_viewport(1280, 320)
        assert page.eval("document.querySelector('#conversations h2').textContent") == "Conversations"
        assert page.eval("document.querySelectorAll('#sessions .proj').length") == 4
        assert page.eval("document.querySelectorAll('#project-list .proj.here .row').length") == 6
        assert page.eval("document.querySelectorAll('#project-list .proj .all').length") == 1
        page.eval("document.querySelector('#project-list .proj.here .all').click()")
        page.wait_for("document.querySelectorAll('#history-list .row').length === 9")
        assert page.eval("document.querySelector('#history-list .period').textContent") == "Earlier"
        page.eval("$('history-back').click()")
        page.eval("document.querySelector('#project-list .proj.here .proj-head').click()")
        page.eval("$('sessions').scrollTop = $('sessions').scrollHeight")
        top = page.eval("$('sessions').scrollTop")
        assert top > 0
        page.eval("document.querySelector('#project-list > .all').click()")
        rows = "document.querySelectorAll('#history-list .row')"
        page.wait_for(f"{rows}.length === {server.MAX_LISTED}")
        assert page.eval("$('projects').hidden && $('history-find').placeholder === 'Search projects'")
        page.eval("$('sessions').scrollTop = $('sessions').scrollHeight")
        page.wait_for(f"{rows}.length === {server.MAX_LISTED + 3}")
        page.eval("$('history-back').click()")
        page.eval("document.querySelector('#project-list > .all').click()")
        page.wait_for(f"{rows}.length === {server.MAX_LISTED}")
        # A search covers even projects beyond the first page, without changing the chat on the right.
        page.eval("$('history-find').focus()")
        page.call("Input.insertText", {"text": "proj-00"})
        page.wait_for(f"{rows}.length === 1 && {rows}[0].innerText.includes('proj-00')")
        assert page.eval(f"{rows}[0].querySelectorAll('.tools button').length") == 2
        page.eval(f"{rows}[0].click()")
        page.wait_for(f"{rows}.length === {server.MAX_LISTED}")
        assert page.eval("$('history-find').placeholder") == "Search sessions"
        page.eval("freehandLanguage('zh')")
        assert page.eval("$('history-find').placeholder") == "搜索会话"
        assert page.eval("$('history-back').textContent").startswith("proj-00")
        page.eval("freehandLanguage('en')")
        assert page.eval("view.cwd.endsWith('here')")
        page.eval("$('sessions').scrollTop = $('sessions').scrollHeight")
        page.wait_for(f"{rows}.length === {server.MAX_LISTED + 1}")
        assert page.eval(f"{rows}[{server.MAX_LISTED}].innerText.includes('more 0')")
        page.eval("$('history-back').click()")
        assert page.eval("$('history-find').value") == "proj-00"
        page.eval("$('history-back').click()")
        assert page.eval("$('sessions').scrollTop") == top
        assert page.eval("document.querySelector('#project-list .proj.here .row') === null")
        assert page.eval("!$('projects').hidden && $('sidebar-history').hidden")
        page.eval("search(true)")
        page.call("Input.insertText", {"text": "proj-01"})
        page.wait_for("Boolean(document.querySelector('#sessions .row.project'))")
        page.eval("document.querySelector('#sessions .row.project').click()")
        page.wait_for("view.cwd.endsWith('proj-01') && $('find').parentNode.hidden")
        assert not page.exceptions, page.exceptions
    finally:
        stop(httpd, srv)


def test_sessions_are_pinned_and_archived_from_their_menu(tmp_path, isolated_home, page):
    srv = FakeResponses([])
    here = tmp_path.resolve()
    ids = []
    for i in range(3):
        d = session.create(here, interactive=True)
        _listed(d, f"talk {i}", 1000.0 + i)
        ids.append(d.name)
    httpd, hub = serve(tmp_path, srv.url, page)
    rows = "[...document.querySelectorAll('#sessions .proj .row')].map(r => r.querySelector('.name').textContent)"
    pick = "[...document.querySelectorAll('.pop button')].find(b => b.textContent === %r).click()"
    menu = "document.querySelector('[data-menu=\"session:%s\"]').click()"
    try:
        assert page.eval(rows) == ["talk 2", "talk 1", "talk 0"]
        page.eval(menu % ids[0])
        page.eval(pick % "Pin to the top")
        page.wait_for(f"JSON.stringify({rows}) === JSON.stringify(['talk 0', 'talk 2', 'talk 1'])")
        assert page.eval("Boolean(document.querySelector('#sessions .row.pinned svg'))")
        page.eval(menu % ids[1])
        page.eval(pick % "Archive")
        page.wait_for(f"JSON.stringify({rows}) === JSON.stringify(['talk 0', 'talk 2'])")
        page.eval("search(true)")
        page.call("Input.insertText", {"text": "talk 1"})
        page.wait_for("[...document.querySelectorAll('#sessions .row .meta')].some(m => m.textContent.startsWith("
                      "'archived'))")
        page.eval("document.querySelector('#sessions .row').click()")
        page.wait_for(f"view.session === {ids[1]!r} && $('title').classList.contains('archived')")
        page.eval("$('more').click()")
        page.eval(pick % "Unarchive")
        page.wait_for("!$('title').classList.contains('archived')")
        page.eval("search(false)")
        page.wait_for(f"{rows}.length === 3")
        assert not page.exceptions, page.exceptions
    finally:
        stop(httpd, srv)


def test_worktree_handoff_menu_uses_the_short_name(tmp_path, page):
    srv = FakeResponses([])
    httpd, _ = serve(tmp_path, srv.url, page)
    try:
        page.wait_for("view.commands.some(c => c.name === 'worktree' && c.kind === 'builtin')")
        _type(page, "/worktree")
        page.wait_for("[...document.querySelectorAll('#popup .k')].some(k => k.textContent === '/worktree')")
        assert "/worktree-task" not in page.eval("$('popup').textContent")
        review_screenshots(page, "worktree-command")
        _press(page, "Enter", 13)
        assert page.eval("input.value") == "/worktree "
        assert page.eval("document.querySelector('#command-marks .command-chip').textContent") == "/worktree"
    finally:
        stop(httpd, srv)
    assert not srv.requests


def test_slash_commands_that_are_messages_are_offered_and_sent_as_their_text(tmp_path, isolated_home, page):
    srv = FakeResponses([[say("hello sent")]])
    mine = isolated_home / "commands"
    mine.mkdir(parents=True)
    (mine / "hello.md").write_text("---\ndescription: say hello\n---\nSay hello to $ARGUMENTS.\n")
    httpd, hub = serve(tmp_path, srv.url, page)
    try:
        page.wait_for("view.commands.some(c => c.name === 'hello')")
        assert page.eval("view.commands.some(c => c.name === 'worktree' && c.kind === 'builtin')")
        _type(page, "/hell")
        page.wait_for("[...document.querySelectorAll('#popup .k')].some(k => k.textContent === '/hello')")
        assert page.eval("$('popup').getAttribute('role')") == "listbox"
        _press(page, "Enter", 13)
        chip = "document.querySelector('#command-marks .command-chip')"
        assert page.eval(f"{chip}.textContent") == "/hello"
        assert page.eval("input.value") == "/hello "
        _press(page, "Backspace", 8)
        assert not page.eval(f"Boolean({chip})")
        _type(page, "/hell")
        _press(page, "Tab", 9)
        _type(page, "the world")
        _press(page, "Enter", 13)
        page.wait_for("document.body.innerText.includes('hello sent')")
        assert page.eval("log.querySelector('.you .command-chip').textContent") == "/hello"
        assert page.eval("log.querySelector('.you > .text').textContent") == "/hello the world"
        assert page.eval("view.sent.at(-1)") == "/hello the world"
        page.eval("copy = text => { window.copied = text }; log.querySelector('.you .acts button').click()")
        assert page.eval("window.copied") == "/hello the world"
        assert not page.eval(f"Boolean({chip})")
        _press(page, "ArrowUp", 38)
        assert page.eval(f"{chip}.textContent") == "/hello"
        assert page.eval("input.value") == "/hello the world"
        page.eval(f"{chip}.querySelector('button').click()")
        assert page.eval("input.value") == "the world"
        assert not page.eval(f"Boolean({chip})")
        page.eval("help()")                                   # the list of keys names it too
        listed = page.eval("document.getElementById('dialog').textContent")
        assert "/hello" in listed and "/worktree" in listed
    finally:
        stop(httpd, srv)
    assert "Say hello to the world." in json.dumps(srv.requests[0]["input"])


def test_keys_toggle_the_sidebar_list_the_keys_rename_and_return_from_menus(tmp_path, isolated_home, page):
    srv = FakeResponses([[say("hi")]])
    httpd, hub = serve(tmp_path, srv.url, page)
    meta = 4                                                  # ⌘; the page takes Ctrl alike
    try:
        page.set_viewport(1400, 860)
        send(page, "a session")
        page.wait_for(f"{IDLE} && document.body.innerText.includes('hi')")
        assert page.eval("$('model').title").endswith(f"Using {srv.url}")           # not "Not signed in"
        key(page, "b", "KeyB", 66, meta)
        page.wait_for("$('app').classList.contains('noside') && getComputedStyle($('side')).display === 'none'")
        assert page.eval("$('menu').offsetParent !== null")
        page.eval("window.__beforeReload = 1; location.reload()")
        page.wait_for("!window.__beforeReload && (typeof view !== 'undefined' && view.state)")
        assert page.eval("$('app').classList.contains('noside')")                       # kept
        page.eval("$('menu').click()")
        page.wait_for("!$('app').classList.contains('noside') && $('side').getBoundingClientRect().width > 200")
        key(page, "/", "Slash", 191, meta)
        page.wait_for("$('dialog').open && $('dialog').textContent.includes('Keys and commands')")
        page.eval("$('dialog').close()")
        key(page, "F2", "F2", 113)
        page.wait_for("$('title').isContentEditable && document.activeElement.id === 'title'")
        _press(page, "Escape", 27)
        page.wait_for("!$('title').isContentEditable")
        page.eval("$('title').focus()")
        _press(page, "Enter", 13)
        page.wait_for("$('title').isContentEditable")
        _press(page, "Escape", 27)
        sid = page.eval("view.session")
        page.eval(f"document.querySelector('[data-menu=\"session:{sid}\"]').focus()")
        page.eval(f"document.querySelector('[data-menu=\"session:{sid}\"]').click()")
        page.wait_for("Boolean(document.querySelector('.pop[role=menu]'))")
        _press(page, "Escape", 27)
        page.wait_for(f"!document.querySelector('.pop') && document.activeElement.dataset.menu === 'session:{sid}'")
        page.eval("addProject('/no/such/folder')")
        page.wait_for("$('notice').textContent.includes('does not exist')")
        assert not page.exceptions, page.exceptions
    finally:
        stop(httpd, srv)


def test_the_conversation_is_not_read_out_word_by_word_and_every_button_has_a_name(tmp_path, isolated_home, page):
    srv = FakeResponses([[call("bash", 1, command="echo hi")], [say("All done.")]])
    httpd, hub = serve(tmp_path, srv.url, page)
    try:
        page.eval("view.images.push({name: 'a.png', data: '', url: 'data:,'}); drawThumbs()")
        send(page, "do it")
        page.wait_for(f"{IDLE} && document.body.innerText.includes('All done.')")
        assert page.eval("$('log').getAttribute('aria-live')") is None
        page.wait_for("$('announce').textContent === 'The model is done.'")
        page.eval("view.images.push({name: 'b.png', data: '', url: 'data:,'}); drawThumbs()")
        nameless = page.eval("""[...document.querySelectorAll('button')]
            .filter(b => b.getClientRects().length
                         && !(b.textContent.trim() || b.getAttribute('aria-label') || b.title))
            .map(b => b.outerHTML.slice(0, 120))""")
        assert nameless == [], nameless
        assert page.eval("$('thumbs').querySelector('.image-remove').getAttribute('aria-label')") == "Remove the image b.png"
    finally:
        stop(httpd, srv)


def test_the_model_chip_opens_one_panel_at_once_with_the_models_and_the_effort(tmp_path, page, monkeypatch):
    # A gateway's model list takes seconds. The page asks for it when it opens and the server keeps it, so the
    # chip shows the models at once: a search, the list (the current one marked), a name it does not list, the effort.
    fetched = []

    def slow(cfg):
        fetched.append(1)
        time.sleep(1.5)
        return ["claude-haiku", "gpt-luna", "gpt-sol"]
    monkeypatch.setattr("freehand.ui._fetch_models", slow)
    srv = FakeResponses([[say("on luna")]])
    httpd, hub = serve(tmp_path, srv.url, page)
    # each row says the model's name as people say it; the service's own spelling is its tooltip
    names = "[...document.querySelectorAll('.pop.models .model-list button')].map(b => b.title)"
    try:
        page.wait_for("Array.isArray(view.models)", timeout=10)          # fetched while the page was looked at
        page.eval("$('model').click()")
        assert page.eval(names) == ["claude-haiku", "gpt-luna", "gpt-sol"]      # no wait: drawn in the click
        assert page.eval("document.activeElement.type") == "search"
        assert page.eval("[...document.querySelectorAll('.pop.models .seg button')].map(b => b.textContent)") \
            == ["Low", "Medium", "High", "Extra high", "Max"][:page.eval("view.overview.efforts.length")]
        page.call("Input.insertText", {"text": "gpt"})
        assert page.eval(names) == ["gpt-luna", "gpt-sol"]
        e2e._press(page, "ArrowDown", 40)
        e2e._press(page, "Enter", 13)
        page.wait_for("!document.querySelector('.pop') && $('model').title.startsWith('gpt-sol')")
        assert page.eval("document.activeElement.id") == "input" and page.eval("view.session") is None
        page.eval("$('model').click()")                                         # again: the pick is marked
        assert page.eval("document.querySelector('.model-list button.current').title") == "gpt-sol"
        page.call("Input.insertText", {"text": "my-own-model"})
        assert page.eval("[...document.querySelectorAll('.pop.models .model-list button .name')]"
                         ".map(b => b.textContent)") == ["Use “my-own-model”"]
        e2e._press(page, "Escape", 27)
        page.wait_for("!document.querySelector('.pop')")
        assert page.eval("$('model').title").startswith("gpt-sol")              # Esc picked nothing
        assert len(fetched) == 1                                                # the server kept the list
        assert not page.exceptions, f"JS exceptions: {page.exceptions}"
    finally:
        stop(httpd, srv)


def test_before_the_list_comes_the_panel_says_so_and_fills_in(tmp_path, page, monkeypatch):
    gate = threading.Event()

    def held(cfg):
        gate.wait(10)
        return ["only-one"]
    monkeypatch.setattr("freehand.ui._fetch_models", held)
    srv = FakeResponses([])
    httpd, hub = serve(tmp_path, srv.url, page)
    try:
        page.eval("$('model').click()")
        page.wait_for("document.querySelector('.pop.models .empty')?.textContent === 'Loading models…'")
        gate.set()
        page.wait_for("document.querySelector('.pop.models .model-list button')?.title === 'only-one'")
    finally:
        gate.set()
        stop(httpd, srv)


def test_a_message_sent_while_a_chosen_project_loads_goes_there_and_its_conversation_stays_open(
        tmp_path, isolated_home, page):
    # Choosing a project takes a moment (its sessions, its state). A message sent in that moment went to the project
    # before, and the page then went back to the new project's empty start: the message seemed lost.
    srv = FakeResponses([[say("done there")]])
    first, other = tmp_path / "first", tmp_path / "other"
    first.mkdir()
    other.mkdir()
    httpd, hub = serve(first, srv.url, page)
    session.set_trust(other, True)
    try:
        page.eval("window.realApi = api; window.api = (path, body) => path.startsWith('/api/state?') "
                  "? new Promise((ok) => setTimeout(() => ok(realApi(path, body)), 700)) : realApi(path, body)")
        page.eval(f"void openFolder({json.dumps(str(other))})")
        page.eval("setInput('hello there')")
        _press(page, "Enter", 13)
        page.wait_for(f"{IDLE} && Boolean(view.session) && document.body.innerText.includes('done there')", timeout=20)
        made = session.info(session.sessions_dir() / page.eval("view.session"))
        assert os.path.realpath(session.project_path(made)) == os.path.realpath(other)
        assert os.path.realpath(page.eval("view.cwd")) == os.path.realpath(other)
        assert page.eval("document.querySelector('#log .you').textContent").startswith("hello there")
        assert page.eval("input.value") == ""
        assert not page.exceptions, page.exceptions
    finally:
        stop(httpd, srv)


def test_a_sidebar_reload_does_not_undo_a_project_that_is_still_loading(tmp_path, isolated_home, page):
    # The sidebar reloads on its own (every three seconds while a conversation works, when a turn ends) and names no
    # folder. Sent while a chosen project was still loading, that reload asked for the project being left and, as the
    # later request, was the only one applied: the page stayed in the old project and the next conversation was made
    # there.
    srv = FakeResponses([])
    first, other, gone = tmp_path / "first", tmp_path / "other", tmp_path / "gone"
    first.mkdir()
    other.mkdir()
    httpd, hub = serve(first, srv.url, page)
    session.set_trust(other, True)

    def asked():
        return [os.path.realpath(p) for p in json.loads(page.eval("JSON.stringify(asked)"))]

    try:
        page.eval("window.asked = []; window.inFlight = 0; window.realApi = api; window.api = (path, body) => {"
                  " if (!path.startsWith('/api/state?')) return realApi(path, body);"
                  " const cwd = new URLSearchParams(path.split('?')[1]).get('cwd');"
                  " asked.push(cwd); inFlight += 1;"
                  " return new Promise((ok, no) => setTimeout(() => cwd.endsWith('gone') ? no(new Error('gone'))"
                  " : ok(realApi(path, body)), 400)).finally(() => { inFlight -= 1; }); }")
        page.eval(f"void openFolder({json.dumps(str(other))})")
        page.eval("void loadOverview(undefined, undefined, false)")              # what the timer does
        page.wait_for("asked.length > 1 && inFlight === 0")
        assert os.path.realpath(page.eval("view.cwd")) == os.path.realpath(other)
        assert page.eval("document.querySelector('#log .welcome .where b').textContent") == "other"
        # the reload is not dropped (a conversation may have ended meanwhile): it follows the project
        assert asked() == [os.path.realpath(other)] * 2
        # and a project that fails to load does not hold the reloads back
        page.eval("asked.length = 0")
        page.eval(f"void openFolder({json.dumps(str(gone))})")
        page.eval("void loadOverview(undefined, undefined, false)")
        page.wait_for("asked.length > 1 && inFlight === 0")
        assert asked() == [os.path.realpath(gone), os.path.realpath(other)]
        assert os.path.realpath(page.eval("view.cwd")) == os.path.realpath(other)
        assert not page.exceptions, page.exceptions
    finally:
        stop(httpd, srv)


@pytest.mark.parametrize("late_reply", [False, True])
def test_sent_preview_released_after_acceptance_and_navigation(tmp_path, isolated_home, page, late_reply):
    srv = FakeResponses([[say("Got the screenshot.")]])
    httpd, hub = serve(tmp_path, srv.url, page)
    try:
        data = base64.b64encode(PNG).decode()
        page.eval(f"attach([new File([Uint8Array.from(atob('{data}'), c => c.charCodeAt(0))], "
                  "'shot.png', {type: 'image/png'})])")
        page.wait_for("view.images.length === 1 && !pendingAttachments().length")
        page.eval("window.previewURL = view.images[0].url")
        assert page.eval("previewURL.startsWith('blob:')")
        if late_reply:
            page.eval("window.originalApi = api; api = (path, body) => path.endsWith('/message') "
                      "? new Promise(resolve => window.accept = resolve) : originalApi(path, body)")
        send(page, "See attached")
        page.wait_for("Boolean(window.accept)" if late_reply else
                      "!view.sending && log.textContent.includes('Got the screenshot.')")
        readable = ("(() => { const img = new Image(); img.src = previewURL; "
                    "return img.decode().then(() => true, () => false); })()")
        assert page.eval(readable)
        page.eval("newConversation()")
        page.wait_for("!view.session && !!document.querySelector('.welcome')")
        if late_reply:
            assert page.eval(readable)  # a failed request could still return it to the draft
            page.eval("window.accept({result: 'started'})")
            page.wait_for("!view.sending")
        assert not page.eval(readable)
    finally:
        stop(httpd, srv)


def test_an_image_queued_mid_turn_is_withdrawn_restored_and_delivered(tmp_path, isolated_home, page):
    entered, release = threading.Event(), threading.Event()

    def held(body):
        entered.set()
        assert release.wait(20)
        return [call("bash", 1, command="echo hi")]

    srv = FakeResponses([held, [say("Saw the screenshot.")]])
    httpd, hub = serve(tmp_path, srv.url, page)
    try:
        send(page, "start")
        assert entered.wait(10)
        data = base64.b64encode(PNG).decode()
        page.eval(f"attach([new File([Uint8Array.from(atob('{data}'), c => c.charCodeAt(0))], "
                  "'shot.png', {type: 'image/png'})])")
        page.wait_for("!view.sending && view.images.length === 1 && !pendingAttachments().length")
        send(page, "use this screenshot")
        page.wait_for("Boolean(document.querySelector('.note.queued .pics img'))")
        assert page.eval("view.images.length") == 0
        page.eval("document.querySelector('.note.queued .link').click()")
        page.wait_for("!view.sending && view.images.length === 1 && $('input').value === 'use this screenshot'")
        page.wait_for("!document.querySelector('.note.queued')")
        _press(page, "Enter", 13)
        page.wait_for("Boolean(document.querySelector('.note.queued .pics img'))")
        release.set()
        page.wait_for(f"{IDLE} && document.body.innerText.includes('Saw the screenshot.')", timeout=20)
        page.wait_for("Boolean(document.querySelector('.you.queued .pics img'))")
        assert not page.eval("Boolean(document.querySelector('.note.queued'))")
        assert "input_image" in json.dumps(srv.requests[1]["input"])
        page.call("Page.reload")
        page.wait_for("Boolean(document.querySelector('.you.queued .pics img'))")
        page.wait_for("document.querySelector('.you.queued .pics img').naturalWidth === 1")
    finally:
        release.set()
        stop(httpd, srv)


def test_stopping_returns_a_queued_image_to_the_composer(tmp_path, isolated_home, page):
    srv = FakeResponses([[call("bash", 1, command="echo begun; sleep 30")]])
    httpd, hub = serve(tmp_path, srv.url, page)
    try:
        send(page, "wait")
        page.wait_for("Boolean(document.querySelector('[data-kind=tool].running'))")
        data = base64.b64encode(PNG).decode()
        page.eval(f"attach([new File([Uint8Array.from(atob('{data}'), c => c.charCodeAt(0))], "
                  "'shot.png', {type: 'image/png'})])")
        page.wait_for("!view.sending && view.images.length === 1 && !pendingAttachments().length")
        send(page, "use this screenshot")
        page.wait_for("Boolean(document.querySelector('.note.queued .pics img'))")
        page.eval("api(at('interrupt'), {})")
        page.wait_for(f"{IDLE} && view.images.length === 1 && $('input').value === 'use this screenshot'")
        page.wait_for("document.querySelector('#thumbs img').naturalWidth === 1")
        assert page.eval("view.images[0].data") == data
        assert not page.eval("Boolean(document.querySelector('.note.queued'))")
    finally:
        stop(httpd, srv)


def test_the_effort_buttons_are_those_the_picked_model_takes(tmp_path, page, monkeypatch):
    # Levels come from the catalog for this service: three, on/off, none at all, or (unknown) every level but off.
    # A model that does not take the effort set gets the nearest one it does, and the page says so.
    srv = FakeResponses([])
    host = urllib.parse.urlparse(srv.url).hostname
    monkeypatch.setattr("freehand.modelmetadata.bundled_efforts",
                        lambda: {host: {"gpt-sol": "low high max", "gpt-luna": "none high", "gpt-fixed": ""}})
    monkeypatch.setattr("freehand.ui._fetch_models", lambda cfg: ["gpt-sol", "gpt-luna", "gpt-fixed", "gpt-other"])
    httpd, hub = serve(tmp_path, srv.url, page)
    seg = "[...document.querySelectorAll('.pop.models .seg button')].map(b => b.textContent)"

    def pick(model):
        page.eval("$('model').click()")
        page.wait_for("Array.isArray(view.models) && view.models.length && document.querySelector('.pop.models')")
        page.eval(f"[...document.querySelectorAll('.pop.models .model-list button')]"
                  f".find(b => b.title === '{model}').click()")
        page.wait_for(f"$('model').title.startsWith('{model}') && document.querySelector('.model-list .current')"
                      f"?.title === '{model}'")

    def offered(model):
        assert page.eval("Boolean(document.querySelector('.pop.models'))")
        shown = page.eval(seg), page.eval("document.querySelector('.pop.models .efforts').textContent")
        e2e._press(page, "Escape", 27)
        page.wait_for("!document.querySelector('.pop')")
        return shown

    try:
        page.wait_for("Array.isArray(view.models) && view.models.length", timeout=10)
        page.eval("setEffort('medium')")
        pick("gpt-sol")
        assert "reasoning effort Medium → High (gpt-sol takes Low, High, Max)" in page.eval("$('toasts').textContent")
        assert offered("gpt-sol")[0] == ["Low", "High", "Max"]
        assert page.eval("$('model').querySelector('.effort').textContent") == "High"
        pick("gpt-luna")
        assert offered("gpt-luna")[0] == ["Off", "On"]
        assert page.eval("$('model').querySelector('.effort').textContent") == "On"
        pick("gpt-fixed")
        buttons, text = offered("gpt-fixed")
        assert buttons == [] and "Set by the model" in text
        assert page.eval("$('model').querySelector('.effort')") is None
        pick("gpt-other")
        assert offered("gpt-other")[0] == ["Low", "Medium", "High", "Extra high", "Max"]
        assert not page.exceptions, f"JS exceptions: {page.exceptions}"
    finally:
        stop(httpd, srv)


def test_skill_create_completion_and_separate_scope(tmp_path, page):
    steps = {'skill-create': '从本次对话提炼更新说明技能，只提供草稿', 'review': '核对草稿与原始需求'}
    check_command_message(tmp_path, page, steps, ('skill-create',), 'skill-create-commands')


def test_investigate_completion_and_design_scope(tmp_path, page):
    steps = {'investigate': '查阅官方源码，核实长对话的分页机制', 'simple-design': '根据调查结果提出最简单的改进方案'}
    check_command_message(tmp_path, page, steps, ('investigate',), 'investigate-commands')


def test_simple_design_completion_and_impact_scope(tmp_path, page):
    steps = {'simple-design': '分析技能列表刷新需求，优先复用现有能力', 'impact': '检查对其他输入框的影响'}
    check_command_message(tmp_path, page, steps, ('simple-design',), 'design-commands')


def test_architecture_completion_and_impact_scope(tmp_path, page):
    steps = {'architecture': '评估工作树管理的职责边界，结合维护热点给出改进优先级',
             'impact': '分析调整工作树切换逻辑对现有功能的影响'}
    check_command_message(tmp_path, page, steps, steps, 'architecture-commands')


def test_quality_commands_keep_separate_scopes_in_one_message(tmp_path, page):
    steps = {'logic-review': '检查导出取消后重试的状态变化', 'review': '检查导出功能的边界条件',
             'simplify': '只简化重复的校验逻辑',
             'refactor': '拆分导出模块的解析与写入职责', 'optimize': '降低大文件导出的峰值内存',
             'ui-polish': '精修导出弹窗的间距和按钮对齐',
             'verify': '运行导出相关测试', 'qa': '连续导出并中途取消', 'acceptance': '按原始需求逐项验收导出结果'}
    complete = ('logic-review', 'refactor', 'optimize', 'ui-polish', 'qa', 'acceptance')
    check_command_message(tmp_path, page, steps, complete, 'quality-commands')


def test_test_review_completion_and_separate_scopes(tmp_path, page):
    steps = {'test-review': '检查导出测试能否发现重复记录', 'test': '补充缺失的回归用例', 'verify': '运行导出测试'}
    check_command_message(tmp_path, page, steps, steps, 'test-review-commands')


def test_regression_completion_and_separate_scopes(tmp_path, page):
    steps = {'regression': '对照主线检查导出重构是否影响历史记录', 'impact': '分析下游调用方', 'verify': '运行导出测试'}
    check_command_message(tmp_path, page, steps, ('regression',), 'regression-commands')


def test_build_completion_and_release_check_scope(tmp_path, page):
    steps = {'build': '保留软件版本号，构建当前平台的开发版，不安装', 'release-check': '仅核对本次产物，不发布'}
    check_command_message(tmp_path, page, steps, ('build',), 'build-commands')


def test_release_check_completion_and_acceptance_scope(tmp_path, page):
    steps = {'release-check': '核对预览版安装包与更新渠道，不发布', 'acceptance': '按需求验收导出功能'}
    check_command_message(tmp_path, page, steps, ('release-check',), 'release-check-commands')


def test_tdd_completion_and_verification_scope(tmp_path, page):
    steps = {'tdd': '修复导出取消后重试出现重复记录的问题', 'verify': '核实导出相关回归测试的结果'}
    check_command_message(tmp_path, page, steps, ('tdd',), 'tdd-commands')


def test_workflow_commands_keep_separate_scopes_in_one_message(tmp_path, page):
    steps = {'impact': '分析修改导出逻辑的影响', 'debug': '定位并修复空文件导出失败的问题',
             'test': '补充空文件回归测试', 'commit': '只提交本次修复及测试', 'handoff': '整理交接说明'}
    check_command_message(tmp_path, page, steps, steps, 'workflow-commands')


def test_dispatch_panel_follows_parent_and_opens_member(tmp_path, page):
    from browser_ui import click

    release = threading.Event()

    def hold(_):
        release.wait(60)
        return [say('调度结束。')]

    srv = FakeResponses([hold])
    httpd, hub = serve(tmp_path, srv.url, page)
    try:
        page.set_viewport(1120, 750)
        page.eval("freehandLanguage('zh')")
        page.wait_for("view.commands.some(c => c.name === 'dispatch' && c.kind === 'builtin')")
        send(page, '/dispatch 按计划并行开发，限时 3 小时')
        page.wait_for("view.state?.busy && $('dispatch-panel').hidden")
        parent = page.eval('view.session')
        workers = []
        for title in ('后端接口开发', '前端界面开发', '数据迁移', '回归测试准备'):
            folder = session.create(tmp_path, interactive=True, web=True,
                                    metadata={'title': title, 'tree_parent': parent})
            workers.append(hub.controller(folder.name))
        a, b, c, _ = workers
        a.busy = b.busy = c.busy = True
        c.questions.pending['q'] = {'id': 'q', 'wait': True, 'questions': [{'title': 'private text'}]}

        def dispatch(op, **data):
            return hub.workbench.post('dispatch', dict(session=parent, op=op, **data))

        key = dispatch('start', budget=10800)['id']
        dispatch('add', id=key, targets=[worker.dir.name for worker in workers])
        box = "$('dispatch-panel')"
        page.wait_for(f"{box}.innerText.includes('待回答') && {box}.querySelector('.dispatch-count').textContent"
                      " === freehandI18n.tr('4 conversations')")
        assert page.eval(f"{box}.querySelector('details').open && {box}.innerText.includes('/ 03:00:00')")
        assert 'private text' not in page.eval(f'{box}.textContent')
        assert page.eval("$('dispatch-panel').offsetWidth === $('composer').offsetWidth")
        member_rows = "new Set([...document.querySelectorAll('.dispatch-member')].map(b => b.offsetTop)).size"
        assert page.eval(member_rows) == 1
        before = page.eval(f"{box}.querySelector('time').textContent")
        page.wait_for(f"{box}.querySelector('time').textContent !== '{before}'")
        assert page.eval(f"setState({{...view.state}}); {box}.querySelector('time').textContent !== '{before}'")
        review_screenshots(page, 'dispatch-panel')
        click(page, '#dispatch-panel summary')
        page.wait_for(f"!{box}.querySelector('details').open")
        review_screenshots(page, 'dispatch-collapsed')
        b.busy = False
        dispatch('status', id=key)
        page.wait_for(f"{box}.querySelectorAll('[data-state=idle]').length === 2")
        assert not page.eval(f"{box}.querySelector('details').open")
        click(page, '#dispatch-panel summary')
        page.set_viewport(390, 760)
        page.wait_for("document.querySelector('#dispatch-panel .dispatch-members').clientWidth < 390")
        assert 1 < page.eval(member_rows) < len(workers)
        review_screenshots(page, 'dispatch-mobile')
        session.set_title(b.dir, '前端界面开发' * 12)
        dispatch('status', id=key)
        page.wait_for(f"{box}.querySelectorAll('.dispatch-name')[1].textContent.length > 50")
        assert page.eval('''(() => {
          const panel = $('dispatch-panel'), long = panel.querySelectorAll('.dispatch-name')[1];
          return long.scrollWidth > long.clientWidth && panel.scrollWidth === panel.clientWidth
            && panel.getBoundingClientRect().bottom <= $('composer').getBoundingClientRect().top;
        })()''')
        page.set_viewport(1120, 750)
        _type(page, '保留这条补充要求')
        click(page, '#dispatch-panel .dispatch-member')
        page.wait_for(f"view.session === '{a.dir.name}' && {box}.hidden")
        page.eval(f"openSession('{parent}')")
        page.wait_for(f"!{box}.hidden && $('input').value === '保留这条补充要求'")
        a.busy = False
        dispatch('status', id=key)
        assert dispatch('status', id=key, watching=True)['paused']
        page.wait_for(f"{box}.querySelector('strong').textContent === '已暂停'")
        frozen = page.eval(f"{box}.querySelector('time').textContent")
        review_screenshots(page, 'dispatch-paused')
        page.eval('window.__beforeReload = 1; location.reload()')
        page.wait_for("!window.__beforeReload && typeof view !== 'undefined' && view.state && "
                      "document.querySelectorAll('#dispatch-panel .dispatch-member').length === 4")
        assert page.eval(f"{box}.querySelector('time').textContent") == frozen
        assert page.eval(f"{box}.querySelector('time').dataset.since") == ''
        c.questions.pending.clear()
        assert not dispatch('status', id=key, watching=True)['paused']
        page.wait_for(f"{box}.querySelector('time').textContent !== '{frozen}'")
        dispatch('finish', id=key)
        page.wait_for(f'{box}.hidden')
        dispatch('start')
        page.wait_for(f"!{box}.hidden && !{box}.querySelector('time').textContent.includes('/')")
        release.set()
        page.wait_for(f"!view.state.busy && {box}.hidden")
        assert len(srv.requests) == 1 and not page.exceptions
    finally:
        release.set()
        stop(httpd, srv)


def test_dispatch_command_chips_and_followup_scope(tmp_path, page):
    steps = {'dispatch': '按计划推进导出功能，限时两小时', 'verify': '核实最终导出结果'}
    check_command_message(tmp_path, page, steps, ('dispatch',), 'dispatch-commands')


def test_maintenance_commands_keep_separate_scopes_in_one_message(tmp_path, page):
    steps = {'investigate': '梳理导出功能的调用路径，对比当前分支和主线的导出逻辑',
             'cleanup': '只检查遗留的临时文件', 'docs': '同步导出功能的使用说明',
             'init': '在 AGENTS.md 中核实导出功能的测试命令'}
    check_command_message(tmp_path, page, steps, steps, 'maintenance-commands')


def check_command_message(tmp_path, page, steps, complete, group):
    text = '\n'.join(f'/{name} {scope}' for name, scope in steps.items())
    srv = FakeResponses([[say('已收到组合命令。')]])
    httpd, _ = serve(tmp_path, srv.url, page)
    try:
        page.set_viewport(1140, 730)
        page.eval("freehandLanguage('zh')")
        page.wait_for(f"view.commands.some(c => c.name === '{next(iter(steps))}' && c.kind === 'builtin')")
        remaining = text
        # Use a distinct prefix when a shorter command would be selected first.
        prefixes = {'logic-review': 'logic', 'architecture': 'archit', 'test-review': 'test-r',
                    'skill-create': 'skill-'}
        for name in complete:
            before, remaining = remaining.split(f'/{name} ', 1)
            prefix = prefixes.get(name, name[:4])
            _type(page, before + '/' + prefix)
            page.wait_for(f"view.popupItems.some(i => i.key === '/{name}')")
            review_screenshots(page, f'{group if name == "acceptance" else name}-menu')
            _press(page, 'Tab', 9)
        _type(page, remaining)
        assert page.eval('input.value') == text
        _press(page, 'Enter', 13)
        page.wait_for("document.body.innerText.includes('已收到组合命令。') && !view.state.busy")
        assert page.eval("log.querySelector('.you .text').textContent") == text
        chips = page.eval("[...log.querySelectorAll('.you .command-chip')].map(n => n.textContent)")
        assert chips == ['/' + name for name in steps]
        assert len(srv.requests) == 1 and not page.exceptions
        expected = '\n\n'.join(f'{usercommands.builtin(name)}\n\n{scope}' for name, scope in steps.items())
        assert srv.requests[0]['input'][-1]['content'][0]['text'].endswith(expected)
        review_screenshots(page, group)
    finally:
        stop(httpd, srv)


def test_inline_commands_complete_at_caret_and_send_one_ordered_message(tmp_path, isolated_home, page):
    commands = isolated_home / 'commands'
    commands.mkdir(parents=True, exist_ok=True)
    (commands / 'collect.md').write_text('Collect [$ARGUMENTS]')
    skill = isolated_home / 'skills' / 'audit'
    skill.mkdir(parents=True)
    (skill / 'SKILL.md').write_text('---\nname: audit\ndescription: demo\n---\nSteps\n')
    srv = FakeResponses([[say('combined')]])
    httpd, hub = serve(tmp_path, srv.url, page)
    try:
        page.wait_for("view.commands.some(c => c.name === 'collect')")
        _type(page, '目标 🔍 `/collect`\n/collect 前端\n后端 /collect 总结')
        page.eval("input.selectionStart = input.selectionEnd = input.value.indexOf('后端')")
        _type(page, '/aud')
        assert page.eval("view.popupItems.map(i=>i.key)") == ['/audit']
        _press(page, 'Tab', 9)
        original = '目标 🔍 `/collect`\n/collect 前端\n/audit 后端 /collect 总结'
        assert page.eval('input.value') == original
        chips = "document.querySelectorAll('#command-marks .command-chip')"
        assert page.eval(f"[...{chips}].map(n=>n.textContent)") == ['/collect', '/audit', '/collect']
        page.eval(f"{chips}[1].querySelector('button').click()")
        assert page.eval('input.value') == original.replace('/audit ', '')
        page.eval("document.execCommand('undo')")
        assert page.eval('input.value') == original
        page.eval("document.execCommand('redo')")
        assert page.eval('input.value') == original.replace('/audit ', '')
        page.eval("document.execCommand('undo'); hidePopup()")
        _press(page, 'Enter', 13)
        page.wait_for("document.body.innerText.includes('combined') && !view.state.busy")
        assert page.eval("log.querySelector('.you .text').textContent") == original
        assert page.eval("[...log.querySelectorAll('.you .command-chip')].map(n=>n.textContent)") == [
            '/collect', '/audit', '/collect']
        assert len(srv.requests) == 1
        assert srv.requests[0]['input'][-1]['content'][0]['text'].endswith(
            f'目标 🔍 `/collect`\n\nCollect [前端]\n\nUse the `audit` skill: read {skill}/SKILL.md '
            'first and follow it.\n\n后端\n\nCollect [总结]')
        # Disconnect the page while the server can still finish any outstanding history requests.
        page.call("Page.navigate", {"url": "about:blank"})
    finally:
        stop(httpd, srv)


def test_escaped_slash_message_preserves_inline_examples_and_wait(tmp_path, isolated_home, page):
    mine = isolated_home / 'commands'
    mine.mkdir(parents=True)
    (mine / 'demo.md').write_text('Expanded: $ARGUMENTS')
    srv = FakeResponses([[say('literal accepted')], [say('wait example')], [say('command accepted')]])
    httpd, _ = serve(tmp_path, srv.url, page)
    try:
        page.wait_for("view.commands.some(c => c.name === 'demo')")
        send(page, ' /typo /demo EXAMPLE')
        page.wait_for("log.innerText.includes('literal accepted') && !view.state.busy")
        assert '/typo /demo EXAMPLE' in str(srv.requests[0]['input'])
        assert 'Expanded: EXAMPLE' not in str(srv.requests[0]['input'])
        send(page, ' /wait /demo example')
        page.wait_for("log.innerText.includes('wait example') && !view.state.busy")
        assert '/wait /demo example' in str(srv.requests[1]['input'][-1])
        assert not page.eval("log.querySelector('.you .command-chip') !== null")
        send(page, 'ordinary /demo apply')
        page.wait_for("log.innerText.includes('command accepted') && !view.state.busy")
        assert 'Expanded: apply' in str(srv.requests[2]['input'][-1])
        review_screenshots(page, 'escaped-commands')
    finally:
        stop(httpd, srv)
