"""Paged session replay, including a real browser against an isolated journal."""
import gc
import json
import weakref
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from freehand import control, export, server, session
from freehand.extensions import history as pages
from test_server import Client
from test_web_e2e import CDPPage


def record(d, kind, **fields):
    with (d / "log" / "journal.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"kind": kind, **fields}) + "\n")


def history(tmp_path):
    d = session.create(tmp_path, interactive=True, web=True)
    session.set_title(d, "Long session")
    (d / "messages.json").write_text('[{"time":1}]')
    outputs = d / "log" / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    path = outputs / "t001_c1.txt"
    command = "echo first\necho second"
    path.write_bytes(f"$ {command}\n".encode() + b"a" * (control.OUTPUT_BYTES - 1) + "中文".encode())
    for n in range(8):
        record(d, "user", text=f"Question {n}", ts=1000 + n)
        record(d, "tool_call", tool="bash", args=json.dumps({"command": command, "description": "Run checks"}))
        record(d, "tool_result", tool="bash", output=str(path), exit_code=0, ts=1000 + n)
        record(d, "assistant", text=(f"Answer {n}\n\n" * 20), ts=1000 + n)
    return d, path


def test_recent_history_reads_no_outputs_and_bounds_each_expansion(tmp_path, isolated_home, monkeypatch):
    d, path = history(tmp_path)
    with path.open("ab") as f:
        f.truncate(327 * 1024 * 1024)  # sparse: a full read is unnecessary even for the first expansion
    reads = []
    original = Path.open

    def track(self, *args, **kwargs):
        f = original(self, *args, **kwargs)
        if self == path.resolve():
            read = f.read

            def bounded(n=-1):
                assert 0 <= n <= control.OUTPUT_BYTES + 1
                reads.append(n)
                return read(n)

            f.read = bounded
        return f

    monkeypatch.setattr(Path, "open", track)
    page = control.history_page(d)
    assert not reads and [e["n"] for e in page["history"] if "n" in e] == [5, 6, 7]
    assert "echo first" not in str(page) and str(path) not in str(page)
    key = page["history"][1]["detail"]
    part = control.tool_detail(d, key, 0)
    assert reads and part["next"] == control.OUTPUT_BYTES - 1
    assert control.tool_detail(d, key, part["next"])["output"].startswith("中文")
    path.unlink()
    assert "missing" in control.tool_detail(d, key, 0)["error"]
    with pytest.raises(control.ControlError):
        control.tool_detail(d, "../anything", 0)


def test_indexes_are_released_after_use_and_reopened_from_disk(tmp_path, isolated_home, monkeypatch):
    sessions = [tmp_path / name for name in ('a', 'b', 'c')]
    refs = []
    for d in sessions:
        (d / 'log').mkdir(parents=True)
        for i in range(10):
            record(d, 'user', text=f'private message {i}')
        index = control.history_index(d)
        refs.append(weakref.ref(index))
        del index
        gc.collect()
        assert refs[-1]() is None
        assert b'private message' not in (d / 'log/journal.index').read_bytes()

    def no_scan(*args):
        pytest.fail('An unchanged journal must not be scanned again')

    monkeypatch.setattr(pages.HistoryIndex, 'extend', no_scan)
    for d in sessions:
        assert [e['n'] for e in control.history_page(d)['history']] == [7, 8, 9]


@pytest.mark.parametrize('damage', ['missing', 'truncated', 'corrupt', 'foreign'])
def test_invalid_sidecar_rebuilds_without_changing_journal(tmp_path, isolated_home, damage):
    d, _ = history(tmp_path)
    log, cache = d / 'log/journal.jsonl', d / 'log/journal.index'
    raw = log.read_bytes()
    expected = control.history_page(d)
    good = cache.read_bytes()
    if damage == 'missing':
        cache.unlink()
    elif damage == 'truncated':
        cache.write_bytes(good[:10])
    elif damage == 'corrupt':
        bad = bytearray(good)
        bad[-35] ^= 1
        cache.write_bytes(bad)
    else:
        other, _ = history(tmp_path)
        control.history_page(other)
        cache.write_bytes((other / 'log/journal.index').read_bytes())
    assert control.history_page(d) == expected
    assert cache.read_bytes() == good and log.read_bytes() == raw


def test_failed_index_write_is_disposable(tmp_path, isolated_home, monkeypatch):
    d, _ = history(tmp_path)
    cache = d / 'log/journal.index'
    before = set(cache.parent.iterdir())

    def refuse(*args):
        raise PermissionError('read only')

    with monkeypatch.context() as patch:
        patch.setattr(pages.history_store.os, 'replace', refuse)
        page = control.history_page(d)
        assert [e['n'] for e in page['history'] if 'n' in e] == [5, 6, 7]
        assert set(cache.parent.iterdir()) == before
    assert control.history_page(d) == page and cache.is_file()


def test_append_during_build_does_not_publish_stale_positions(tmp_path, isolated_home, monkeypatch):
    d, _ = history(tmp_path)
    extend = pages.HistoryIndex.extend

    def append(index, stream, end):
        extend(index, stream, end)
        record(d, 'user', text='late')

    with monkeypatch.context() as patch:
        patch.setattr(pages.HistoryIndex, 'extend', append)
        assert len(control.history_index(d).turns) == 8
        assert not (d / 'log/journal.index').exists()
    assert control.history_page(d)['history'][-1]['text'] == 'late'


def test_concurrent_index_builds_publish_a_complete_snapshot(tmp_path, isolated_home, monkeypatch):
    d, _ = history(tmp_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(control.history_index, [d] * 8))
    assert all(index == results[0] for index in results)
    assert not list((d / 'log').glob('.journal-index-*'))
    monkeypatch.setattr(pages.HistoryIndex, 'extend', lambda *_: pytest.fail('missing final snapshot'))
    assert control.history_index(d) == results[0]


def test_same_file_rewrite_then_growth_invalidates_positions(tmp_path, isolated_home):
    d, _ = history(tmp_path)
    log = d / 'log/journal.jsonl'
    control.history_index(d)
    log.write_bytes(b'{"kind":"user","text":"longer first question"}\n' + log.read_bytes())
    assert control.history_index(d).question(d, 0)['text'] == 'longer first question'
    assert len(control.history_index(d).turns) == 9


def test_paging_rewind_cache_and_long_turn(tmp_path, isolated_home):
    d, _ = history(tmp_path)
    first = control.history_page(d)
    index = control.history_index(d)
    assert control.history_index(d) == index
    record(d, "user", text="queued", queued=True)
    assert control.history_index(d) is not index
    older = control.history_page(d, first["before"])
    assert [e["n"] for e in older["history"] if "n" in e] == [2, 3, 4]
    record(d, "rewind", users=2)
    record(d, "user", text="replacement")
    for i in range(190):
        record(d, "assistant", text=str(i))
    with pytest.raises(control.ControlError):
        control.history_page(d, first["before"])
    with pytest.raises(control.ControlError):
        control.tool_detail(d, first["history"][1]["detail"], 0)
    page = control.history_page(d)
    assert page["asked"]["text"] == "replacement" and len(page["history"]) == control.PAGE_EVENTS
    events = page["history"]
    while page["before"]:
        page = control.history_page(d, page["before"])
        events = page["history"] + events
    assert [e["text"] for e in events if e["type"] == "assistant"][-190:] == list(map(str, range(190)))
    assert [e["n"] for e in events if "n" in e] == [0, 1, 2]
    assert len(list(export.timeline(d))) == len(events)


def test_browser_prepend_keeps_anchor_live_tail_and_lazy_output(tmp_path, isolated_home, chrome_binary):
    d, _ = history(tmp_path)
    client = Client(tmp_path)
    page = CDPPage(chrome_binary)
    try:
        page.navigate(server.address(client.httpd, client.hub) + "#" + d.name)
        page.wait_for("log.querySelectorAll('.you').length === 3 && Boolean(view.stream)")
        assert page.eval("log.querySelector('.you').dataset.n") == "5"
        assert not page.eval("performance.getEntriesByType('resource').some(r => r.name.includes('tool-output'))")
        page.eval("log.querySelector('.turn').open = true; log.querySelector('.step').open = true")
        page.wait_for("log.querySelector('.tool-output').textContent.startsWith('aaa')")
        page.eval("log.querySelector('.tool-output + button').click()")
        page.wait_for("log.querySelector('.tool-output').textContent.endsWith('中文')")
        assert page.eval("log.querySelectorAll('.you').length") == 3
        page.eval("""window.anchor = log.querySelector('.you'); window.tail = log.lastElementChild;
            show({type:'text', delta:'In progress'}); window.live = view.text;
            log.scrollTop = 0; window.was = anchor.getBoundingClientRect().top; true""")
        page.wait_for("log.querySelectorAll('.you').length === 6", timeout=4)
        assert page.eval("Math.abs(anchor.getBoundingClientRect().top - was)") < 3
        assert page.eval("view.text === live && tail.isConnected && log.querySelector('.step[open]') !== null")
        page.eval("show({type:'text', delta:' still'}); show({type:'block_end'})")
        assert page.eval("live.raw === 'In progress still' && view.asked.n === 7")
        assert page.eval("[...log.querySelectorAll('.you')].at(-1).dataset.n === '7' && "
                         "view.sent.at(-1) === view.asked.text")
        assert not page.exceptions
    finally:
        page.close()
        client.close()


def test_oversized_turn_keeps_one_rewind_target(tmp_path, isolated_home, chrome_binary):
    d, _ = history(tmp_path)
    record(d, "user", text="Very long turn")
    for i in range(165):
        record(d, "assistant", text=f"Long step {i}")
    client = Client(tmp_path)
    page = CDPPage(chrome_binary)
    try:
        page.navigate(server.address(client.httpd, client.hub) + "#" + d.name)
        target = "log.querySelectorAll('.you[data-n=\"8\"] .back').length === 1"
        page.wait_for(target)
        page.eval("window.rewindButton = log.querySelector('.you .back'); rewindButton.focus({preventScroll:true})")
        for count in (160, 165):
            page.eval("log.scrollTop = 0")
            page.wait_for(f"log.querySelectorAll('.say').length >= {count}")
            assert page.eval(target)
            assert page.eval("document.activeElement === rewindButton")
        assert page.eval("view.sent.filter(s => s === 'Very long turn').length") == 1
        assert not page.exceptions
    finally:
        page.close()
        client.close()


def test_desktop_find_in_unloaded_history_and_tool_tail(tmp_path, isolated_home, chrome_binary):
    d, path = history(tmp_path)
    with path.open("ab") as f:
        f.write(b"x" * 70000 + b"unique-tail")
    client = Client(tmp_path)
    page = CDPPage(chrome_binary)
    try:
        page.navigate(server.address(client.httpd, client.hub) + "#" + d.name)
        page.wait_for("log.querySelectorAll('.you').length === 3")
        page.eval("openFind(); $('findtext').value='Question 0'; findMatches()")
        page.wait_for("$('findcount').textContent === '1 of 1'", timeout=5)
        assert page.eval("log.querySelectorAll('.you').length") == 8
        assert not page.eval("performance.getEntriesByType('resource').some(r => r.name.includes('find-tools'))")
        page.eval("$('findtext').value='unique-tail'; findMatches()")
        page.wait_for("!$('findwork').hidden", timeout=5)
        assert not page.eval("finder.ranges.length || log.querySelector('.step[open]')")
        page.eval("$('findwork').click()")
        page.wait_for("$('findcount').textContent === '1 of 8'", timeout=5)
        assert page.eval("log.querySelector('.step[open] .tool-output').textContent.endsWith('unique-tail')")
        assert not page.exceptions
    finally:
        page.close()
        client.close()


def test_incremental_journal_matches_full_replay(tmp_path, isolated_home, monkeypatch):
    d, path = history(tmp_path)
    monkeypatch.setattr(pages, "SEGMENT_LINES", 3)
    for i in range(3):
        record(d, "user", text=str(i), images=1)
        record(d, "user", text="queued", queued=True)
        record(d, "assistant", text="cut")
        record(d, "interrupt")
    (d / "images").mkdir(exist_ok=True)
    for n in range(1, 5):
        (d / "images" / f"{n:04d}.png").touch()
    old = control.history_index(d)
    record(d, "rewind", users=9)
    record(d, "user", text="replacement", images=1)
    record(d, "tool_call", tool="bash", args=json.dumps({"command": "echo"}))
    assert not control.history_page(d)["history"][-1]["done"]
    record(d, "tool_result", tool="bash", output=str(path), exit_code=0)
    index = control.history_index(d)
    assert len(old.turns) == 11 and len(index.turns) == 10
    assert index.question(d, 9)["pictures"] == ["0004.png"]
    events = [event for i in range(len(index.segments)) for event in index.read(d, i)]
    assert events == control.history(d, lazy=True)
    assert index.recent_text(d) == [e for e in events if e["type"] in ("user", "assistant")][-8:]


def test_only_new_records_are_indexed_and_replacements_rebuild(tmp_path, isolated_home, monkeypatch):
    d, _ = history(tmp_path)
    log = d / "log" / "journal.jsonl"
    control.history_index(d)
    calls = []
    loads = json.loads

    def count(line):
        calls.append(line)
        return loads(line)

    monkeypatch.setattr(pages.json, "loads", count)
    record(d, "user", text="added")
    assert len(control.history_index(d).turns) == 9
    assert len(calls) == 1
    log.write_bytes(b'{"kind":"user","text":"half')
    assert not control.history_page(d)["history"]
    with log.open("ab") as f:
        f.write(b'"}\n')
    assert control.history_page(d)["history"][0]["text"] == "half"
    replacement = log.with_suffix(".new")
    replacement.write_text(json.dumps({"kind": "user", "text": "replacement"}) + "\n")
    replacement.replace(log)
    assert control.history_page(d)["history"][0]["text"] == "replacement"


def test_invisible_records_cannot_split_an_interrupt_from_its_reply(tmp_path, monkeypatch):
    monkeypatch.setattr(pages, "SEGMENT_LINES", 2)
    (tmp_path / "log").mkdir()
    record(tmp_path, "user", text="hello")
    record(tmp_path, "assistant", text="partial")
    record(tmp_path, "tool_result", tool="bash")
    record(tmp_path, "interrupt")
    assert control.history_page(tmp_path)["history"] == control.history(tmp_path)


def test_rewind_closes_an_unanswered_tool_before_new_results(tmp_path):
    (tmp_path / "log").mkdir()
    record(tmp_path, "user", text="keep")
    record(tmp_path, "tool_call", tool="bash", args='{"command":"echo"}')
    record(tmp_path, "user", text="removed")
    control.history_index(tmp_path)
    record(tmp_path, "rewind", users=1)
    record(tmp_path, "tool_result", tool="bash", exit_code=0)
    assert control.history_page(tmp_path)["history"] == control.history(tmp_path)


def test_history_index_over_budget_is_not_retained(tmp_path, isolated_home, monkeypatch):
    d, _ = history(tmp_path)
    monkeypatch.setattr(pages, "INDEX_BYTES", 1)
    first = control.history_index(d)
    second = control.history_index(d)
    assert first == second and first is not second
    assert not (d / "log/journal.index").exists()
    assert control.history_page(d)["history"][0]["n"] == 5


def test_direct_navigation_is_bounded_and_meets_the_tail_without_skipping(tmp_path, isolated_home):
    d, _ = history(tmp_path)
    record(d, 'user', text='<context>private</context>\ntext ' + 'a' * 400)
    record(d, 'user', text='queued', queued=True)
    for n in range(188):
        record(d, 'assistant', text=str(n))
    for n in range(5):
        record(d, 'user', text=f'after {n}')
    page = control.history_page(d)
    assert page['total'] == 14
    until = page['history'][0]['n']
    assert until == 11
    preview = control.turn_previews(d, 8, 1)['turns'][0]
    assert preview['text'].startswith('text ') and len(preview['text']) == 150
    assert 'private' not in preview['text']
    part = control.history_around(d, 8, until)
    assert part['history'][0]['n'] == 8
    assert control.history_page(d, part['before'])['history'][-3]['n'] == 7
    loaded = []
    while True:
        assert len(part['history']) <= control.PAGE_EVENTS
        loaded.extend(part['history'])
        if not part['after']:
            break
        part = control.history_around(d, 8, until, part['after'])
    assert [event['text'] for event in loaded if event['type'] == 'assistant'] == list(map(str, range(188)))
    assert [event['n'] for event in loaded + page['history'] if 'n' in event] == list(range(8, 14))
    record(d, 'rewind', users=4)
    assert control.turn_previews(d, 0, 128)['total'] == 4
    with pytest.raises(control.ControlError):
        control.history_around(d, 8, until)


def test_forward_paging_stops_at_first_mounted_event_of_a_sliced_turn(tmp_path):
    d, _ = history(tmp_path)
    record(d, 'user', text='Oversized')
    for n in range(321):
        record(d, 'assistant', text=str(n))
    recent = control.history_page(d)
    assert recent['asked']['n'] == 8
    events = []
    after = ''
    while True:
        page = control.history_around(d, 4, 8, after, recent['before'])
        assert 0 < len(page['history']) <= control.PAGE_EVENTS
        assert sum('n' in event for event in page['history']) <= 3
        events.extend(page['history'])
        after = page['after']
        if not after:
            break
    events.extend(recent['history'])
    assert [e['n'] for e in events if 'n' in e] == list(range(4, 9))
    assert [e['text'] for e in events if e['type'] == 'assistant'][4:] == list(map(str, range(321)))
    with pytest.raises(control.ControlError):
        control.history_around(d, 4, 7, boundary=recent['before'])
