"""Open a trusted project without creating a turn or a checkpoint."""
from browser_ui import review_screenshots
from fakes import FakeResponses
from freehand import snapshots
import test_web_e2e as e2e

chrome_page = e2e.chrome_page


def test_open_project_warms_before_creating_a_session(tmp_path, isolated_home, chrome_page):
    from repl_driver import wait_until
    work = tmp_path / "Demo"
    work.mkdir()
    (work / "notes.txt").write_text("first draft")
    srv = FakeResponses([])
    httpd = e2e._serve_page(work, srv, chrome_page)
    try:
        e2e._type(chrome_page, "Review my notes.")
        wait_until(lambda: (snapshots.store_for(work) / "warm-index").exists(), what="the project's first scan")
        assert not httpd.RequestHandlerClass.hub.controllers and not srv.requests
        review_screenshots(chrome_page, "warm-project")
    finally:
        httpd.shutdown()
        httpd.server_close()
        srv.close()
