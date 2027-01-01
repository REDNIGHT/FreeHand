"""Real composer, tree and queued-message UI with a held local model response."""
import threading

import pytest

from browser_ui import review_screenshots
from fakes import FakeResponses, say
from test_conversation_tree import saved
import test_web_e2e_more as e2e
from test_web_conversation_tree import drop

page = e2e.page


@pytest.mark.parametrize('delay_commands', [False, True])
def test_wait_first_message_survives_navigation_and_can_be_taken_back(tmp_path, page, delay_commands):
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
        wait_ready = 'view.commands.some(c => c.name === "wait" && c.kind === "builtin")'
        page.wait_for(f'!view.session && {wait_ready}')
        prefix = '/wait 检查两个模块：'
        e2e._type(page, prefix)
        assert drop(page, target, '#input')
        e2e._type(page, '和')
        assert drop(page, idle.name, '#input')
        e2e._type(page, '整合代码并执行测试。')
        # Titles in the chips can change as the sidebar catches up. Check the actual payload instead.
        draft = dict(text=prefix + ' 和 整合代码并执行测试。', references=[target, idle.name],
                     reference_offsets=[len(prefix), len(prefix + ' 和')])
        payload = 'referencePayload(draftText(), conversationRefs(draftText()))'
        assert page.eval(payload) == draft
        e2e._press(page, 'Enter', 13)
        page.wait_for("!!document.querySelector('.tree-status.waiting') && !!document.querySelector('.wait-status')")
        sid = page.eval('view.session')
        assert not page.eval('view.state.busy') and len(model.requests) == 1
        assert '1/2' in page.eval("$('outbox').innerText")
        review_screenshots(page, 'wait')
        page.eval(f"$('outbox').querySelector('[data-conversation=\"{target}\"] .reference').click()")
        page.eval("document.querySelector('.draft-quote-detail button').click()")
        page.wait_for(f"view.state?.id === '{target}'")
        page.eval("""window.messages = [];
            const request = api;
            api = async (path, data, ...args) => {
              if (path.endsWith('/message')) messages.push(data);
              const response = await request(path, data, ...args);
              if (window.delayFor && path.startsWith('/api/commands?') && path.includes(delayFor)) {
                window.hasWait = response.commands.some(c => c.name === 'wait');
                await new Promise(resolve => window.releaseCommands = resolve);
              }
              return response;
            }""")
        if delay_commands:
            page.eval(f"window.delayFor = '{sid}'")
        page.eval(f"openSession('{sid}')")
        if delay_commands:
            page.wait_for("window.hasWait && !!window.releaseCommands && !view.commands.length")
        else:
            page.wait_for(wait_ready)
        page.wait_for(f"view.state?.id === '{sid}' && !!document.querySelector('.wait-status')")
        page.eval("$('outbox').querySelector('.link').click()")
        page.wait_for("input.value.startsWith('/wait 检查两个模块') && $('outbox').hidden")
        assert page.eval(payload) == draft
        assert page.eval('draftQuotes(input.value).map(t => t.conversation)') == draft['references']
        assert page.eval("$('notice').hidden"), page.eval("$('notice').innerText")
        e2e._press(page, 'Enter', 13)
        if delay_commands:
            e2e._press(page, 'Enter', 13)
            assert page.eval("$('notice').hidden"), page.eval("$('notice').innerText")
            assert page.eval('messages') == []
            page.eval('releaseCommands()')
        page.wait_for("!!document.querySelector('.wait-status')")
        post, = page.eval('messages')
        assert post.pop('message_id') and post == dict(draft, mode='steer', images=[])
        if delay_commands:
            review_screenshots(page, 'wait-resent')
        release.set()
        page.wait_for("log.textContent.includes('follow-up finished') && $('outbox').hidden && !view.state.busy")
        assert len(model.requests) == 2 and not page.exceptions
        sent = model.requests[-1]['input'][-1]['content'][0]['text']
        middle = sent.index(' 和')
        assert sent.index('检查两个模块：') < sent.index(target) < middle
        assert middle < sent.index(idle.name) < sent.index('整合代码并执行测试。')
        assert sent.count(target) == sent.count(idle.name) == 1
    finally:
        release.set()
        e2e.stop(httpd, model)
