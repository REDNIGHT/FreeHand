"""The first request may overlap a slow checkpoint. The first file command must still be reversible."""
import threading

from fakes import FakeResponses, call, say
from freehand import snapshots
import test_web_e2e as e2e

chrome_page = e2e.chrome_page


def test_slow_checkpoint_holds_the_command_and_keeps_undo(tmp_path, chrome_page, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    real = snapshots.Snapshots._commit

    def blocked(self, message, **options):
        if options.get("list_left_out"):
            entered.set()
            assert release.wait(30)
        return real(self, message, **options)

    monkeypatch.setattr(snapshots.Snapshots, "_commit", blocked)
    work = tmp_path / "project"
    work.mkdir()
    srv = FakeResponses([[call("bash", 1, command="echo Draft > notes.txt")], [say("Created notes.txt")]])
    httpd = None
    try:
        httpd = e2e._serve_page(work, srv, chrome_page)
        e2e._type(chrome_page, "Create notes.txt")
        e2e._press(chrome_page, "Enter", 13)
        assert entered.wait(10)
        chrome_page.wait_for("Boolean(log.querySelector('.step.running'))")
        # The upstream two-second gate would have let the command through without a checkpoint.
        chrome_page.eval("new Promise(done => setTimeout(done, 2600))")
        assert len(srv.requests) == 1 and not (work / "notes.txt").exists()
        release.set()
        chrome_page.wait_for("!view.state.busy && log.textContent.includes('Created notes.txt')")
        assert (work / "notes.txt").read_text().strip() == "Draft"
        restored = chrome_page.eval("api(at('changes')).then(({commit}) => api(at('undo'), {commit}))")
        assert restored["files"] == [{"status": "A", "path": "notes.txt"}]
        assert not (work / "notes.txt").exists() and not chrome_page.exceptions
    finally:
        release.set()
        if httpd:
            httpd.shutdown()
            httpd.server_close()
        srv.close()
