"""Real composer, tree and queued-message UI with a held local model response."""
import threading

from browser_ui import review_screenshots
from fakes import FakeResponses, say
from test_conversation_tree import saved
import test_web_e2e_more as e2e
from test_web_conversation_tree import drop

page = e2e.page


def test_wait_first_message_survives_navigation_and_can_be_taken_back(tmp_path, page):
    release = threading.Event()

    def slow(body):
        release.wait(30)
        return [say('target finished')]

    model = FakeResponses([slow, [say('follow-up finished')]])
    idle = saved(tmp_path, '登录功能', 1)
    httpd, _ = e2e.serve(tmp_path, model.url, page)
    try:
        page.eval("freehandLanguage('zh'); $('tree-view').click()")
        page.wait_for("view.overview.tree_revision !== undefined")
        e2e.send(page, '支付功能')
        page.wait_for("view.state?.busy && !!document.querySelector('.tree-row .running')")
        target = page.eval('view.session')
        page.eval("$('new').click()")
        page.wait_for('!view.session && view.commands.some(c => c.name === "wait")')
        e2e._type(page, '/wait 检查两个模块：')
        assert drop(page, target, '#input')
        e2e._type(page, '和')
        assert drop(page, idle.name, '#input')
        e2e._type(page, '整合代码并执行测试。')
        draft = page.eval('input.value')
        e2e._press(page, 'Enter', 13)
        page.wait_for("!!document.querySelector('.tree-status.waiting') && !!document.querySelector('.wait-status')")
        sid = page.eval('view.session')
        assert not page.eval('view.state.busy') and len(model.requests) == 1
        assert '1/2' in page.eval("$('outbox').innerText")
        review_screenshots(page, 'wait')
        page.eval(f"$('outbox').querySelector('[data-conversation=\"{target}\"] .reference').click()")
        page.wait_for(f"view.state?.id === '{target}'")
        page.eval(f"openSession('{sid}')")
        page.wait_for(f"view.state?.id === '{sid}' && !!document.querySelector('.wait-status')")
        page.eval("$('outbox').querySelector('.link').click()")
        page.wait_for("input.value.startsWith('/wait 检查两个模块') && $('outbox').hidden")
        assert page.eval('input.value') == draft
        assert page.eval('draftQuotes(input.value).map(t => t.conversation)') == [target, idle.name]
        page.eval('send()')
        page.wait_for("!!document.querySelector('.wait-status')")
        release.set()
        page.wait_for("log.textContent.includes('follow-up finished') && $('outbox').hidden && !view.state.busy")
        assert len(model.requests) == 2 and not page.exceptions
    finally:
        release.set()
        e2e.stop(httpd, model)
