"""`freehand mcp login`: an MCP server that asks for OAuth, against a fake one on localhost (no real network)."""
from __future__ import annotations

import hashlib
import io
import json
import secrets
import stat
import threading
import unittest
import urllib.parse
import urllib.request
import urllib.response
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

import pytest

from freehand import cli, mcp, mcp_oauth, session
from freehand.runtime import auth, osutil
from test_server import client as web_client

client = web_client


class TestBearerChallenge(unittest.TestCase):
    def test_multiple_challenges__only_bearer_parameters_apply(self) -> None:
        headers = Message()
        headers.add_header("WWW-Authenticate", 'Basic realm="tools, Bearer hidden"')
        headers.add_header("WWW-Authenticate", 'Basic realm="users", bEaReR realm="a,b", SCOPE = "read write", '
                           'Digest realm="other", scope="ignored"')
        challenge = mcp_oauth.bearer_challenge(headers)
        self.assertEqual('bEaReR realm="a,b", SCOPE = "read write"', challenge)
        self.assertEqual("read write", mcp_oauth._param(challenge, "scope"))

    def test_similar_scheme_or_quoted_realm__no_bearer_challenge(self) -> None:
        headers = Message()
        headers.add_header("WWW-Authenticate", 'BearerExtra realm="tools, Bearer hidden"')
        self.assertEqual("", mcp_oauth.bearer_challenge(headers))


class TestOAuthPolicy(unittest.TestCase):
    issuer = "https://example.test/oauth/"
    resource = "https://example.test/mcp"

    def discover(self, **changes):
        metadata = {"issuer": self.issuer, "authorization_endpoint": self.issuer + "authorize",
                    "token_endpoint": self.issuer + "token", **changes}
        responses = [(200, {}, {"authorization_servers": [self.issuer]}), (200, {}, metadata)]
        with patch.object(mcp_oauth, "_fetch", side_effect=responses):
            return mcp_oauth.discover(self.resource)

    def test_discovery_requires_exact_issuer_and_safe_endpoints(self):
        self.assertEqual(self.issuer, self.discover()["issuer"])
        for key, value in [("issuer", None), ("issuer", self.issuer.rstrip("/")),
                           ("authorization_endpoint", "javascript:void(0)"),
                           ("token_endpoint", "http://example.test/token"),
                           ("registration_endpoint", "https://example.test/register#fragment")]:
            with self.subTest(key=key, value=value), self.assertRaises(mcp_oauth.OAuthError):
                self.discover(**{key: value})

    def test_only_literal_loopback_allows_http(self):
        for host in ("127.0.0.1", "[::1]"):
            url = f"http://{host}:8080/token"
            self.assertEqual(url, self.discover(token_endpoint=url)["token_endpoint"])
        for url in ("http://localhost", "http://127.0.0.2", "https://user@example.test", "https://example.test#",
                    "http://[::1", "http://127.0.0.1:65536", "https:///missing-host"):
            with self.subTest(url=url), patch.object(mcp_oauth._OPENER, "open") as send:
                with self.assertRaises(mcp_oauth.OAuthError):
                    mcp_oauth.discover(self.resource, f'Bearer resource_metadata="{url}"')
                send.assert_not_called()

    def test_invalid_issuer_stops_discovery(self):
        response = (200, {}, {"authorization_servers": ["http://example.test"]})
        with patch.object(mcp_oauth, "_fetch", return_value=response) as fetch:
            with self.assertRaises(mcp_oauth.OAuthError):
                mcp_oauth.discover(self.resource)
            fetch.assert_called_once()

    def test_redirects_stop_at_first_response(self):
        headers = Message()
        headers["Location"] = "http://example.test/other"
        for form in (None, {}):
            response = urllib.response.addinfourl(io.BytesIO(), headers, self.issuer, 302)
            response.msg = "Found"
            with patch.object(mcp_oauth._OPENER, "_open", side_effect=[response]) as send:
                self.assertEqual(302, mcp_oauth._fetch(self.issuer, form=form)[0])
                send.assert_called_once()

    def test_logout_locks_the_whole_update(self):
        events = Mock()
        with patch.object(mcp_oauth, "_locked") as lock, patch.object(mcp_oauth, "_load", events.load), \
                patch.object(mcp_oauth, "_save", events.save):
            lock.return_value.__enter__.side_effect = events.enter
            lock.return_value.__exit__.side_effect = events.exit
            events.exit.return_value = False
            events.load.return_value = {"docs": {}, "other": {}}
            self.assertTrue(mcp_oauth.forget("docs"))
            events.save.assert_called_once_with({"other": {}})
            self.assertEqual(["enter", "load", "save", "exit"], [c[0] for c in events.mock_calls])


def test_login_serializes_updates_and_the_owner_can_reenter():
    path = mcp_oauth.store_path().with_name("mcp-oauth.lock")
    with patch.dict("sys.modules", {"fcntl": None}), mcp_oauth._locked():
        with mcp_oauth._locked():
            pass
        with path.open("a+b") as other, pytest.raises(BlockingIOError):
            osutil.lock(other, blocking=False)
    with path.open("a+b") as other:
        osutil.lock(other, blocking=False)


class FakeServer:
    """The MCP endpoint and its authorization server in one: tokens are tok-1, tok-2... and refresh_token rt-N."""

    def __init__(self) -> None:
        self.issued = 0
        self.valid: set[str] = set()
        self.expires_in = 3600
        self.refresh_ok = True
        self.authorized: dict[str, str] = {}
        self.registered: list[dict] = []
        self.token_forms: list[dict] = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.url = self.base + "/mcp"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, status, body=None, extra=None):
                raw = json.dumps(body).encode() if body is not None else b""
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for k, v in (extra or {}).items():
                    if k == "WWW-Authenticate":
                        self.send_header(k, 'Basic realm="tools"')
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                q = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
                if parsed.path == "/.well-known/oauth-protected-resource/mcp":
                    self.send(200, {"resource": fake.url, "authorization_servers": [fake.base + "/oauth"],
                                    "scopes_supported": ["mcp"]})
                elif parsed.path == "/.well-known/oauth-authorization-server/oauth":
                    self.send(200, {"issuer": fake.base + "/oauth", "authorization_endpoint": fake.base + "/authorize",
                                    "token_endpoint": fake.base + "/token", "registration_endpoint": fake.base + "/reg",
                                    "code_challenge_methods_supported": ["S256"]})
                elif parsed.path == "/authorize":     # the person's browser: approve at once, go back to the redirect
                    fake.authorized = q
                    back = q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": "code-1", "state": q["state"]})
                    self.send(302, None, {"Location": back})
                else:
                    self.send(404, {})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/reg":
                    fake.registered.append(json.loads(raw))
                    self.send(201, {"client_id": "client-1"})
                elif self.path == "/token":
                    form = {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode()).items()}
                    fake.token_forms.append(form)
                    if form["grant_type"] == "refresh_token" and not fake.refresh_ok:
                        return self.send(400, {"error": "invalid_grant"})
                    fake.issued += 1
                    fake.valid.add(f"tok-{fake.issued}")
                    self.send(200, {"access_token": f"tok-{fake.issued}", "refresh_token": f"rt-{fake.issued}",
                                    "expires_in": fake.expires_in})
                else:
                    m = json.loads(raw)
                    token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                    if token not in fake.valid:
                        return self.send(401, {"error": "invalid_token"}, {
                            "WWW-Authenticate": f'Bearer resource_metadata="{fake.base}/.well-known/'
                                                'oauth-protected-resource/mcp", scope="mcp"'})
                    if m["method"] == "initialize":
                        self.send(200, {"jsonrpc": "2.0", "id": m["id"], "result": {"protocolVersion": "2025-06-18"}})
                    elif "id" not in m:
                        self.send(202)
                    else:
                        self.send(200, {"jsonrpc": "2.0", "id": m["id"], "result": {"tools": [
                            {"name": "search", "description": "Search."}]}})

        return Handler

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.delenv("FREEHAND_MCP_AUTOLOGIN", raising=False)
    server = FakeServer()
    # The browser: opens the authorization link, which approves and redirects to freehand's loopback listener.
    monkeypatch.setattr(mcp_oauth.webbrowser, "open", lambda link: threading.Thread(
        target=lambda: urllib.request.urlopen(link, timeout=10).read(), daemon=True).start() or True)
    yield server
    server.close()


def test_the_first_call_signs_in_by_itself_and_the_token_is_then_used_and_renewed(fake, capsys):
    assert cli.main(["mcp", "add", "docs", "--url", fake.url]) == 0
    capsys.readouterr()
    assert cli.main(["mcp", "tools", "docs", "--timeout", "20"]) == 0       # no login command: the 401 starts it
    out, err = capsys.readouterr()
    assert out == "search  Search.\n" and "Sign in to docs in your browser" in err   # the link is on stderr
    assert fake.registered[0]["token_endpoint_auth_method"] == "none" and fake.registered[0]["redirect_uris"]
    form = fake.token_forms[0]
    assert form["grant_type"] == "authorization_code" and form["resource"] == fake.url
    assert fake.authorized["code_challenge_method"] == "S256"
    assert fake.authorized["code_challenge"] == auth.b64url(hashlib.sha256(form["code_verifier"].encode()).digest())
    path = mcp_oauth.store_path()
    if not osutil.WINDOWS:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "tok-1" not in json.dumps(session.load_settings())          # config.json never holds a token

    assert cli.main(["mcp", "tools", "docs"]) == 0 and capsys.readouterr().out == "search  Search.\n"
    assert fake.issued == 1                                            # the saved token was used: no second sign-in
    assert cli.main(["mcp", "list"]) == 0 and "(signed in)" in capsys.readouterr().out

    saved = json.loads(path.read_text())
    saved["docs"]["expires_at"] = 1                                    # about to expire: renewed before the call
    path.write_text(json.dumps(saved))
    assert cli.main(["mcp", "tools", "docs"]) == 0
    assert fake.token_forms[-1] == {"grant_type": "refresh_token", "refresh_token": "rt-1", "client_id": "client-1",
                                    "resource": fake.url}
    assert json.loads(path.read_text())["docs"]["access_token"] == "tok-2"

    fake.valid.discard("tok-2")                                        # revoked early: one refresh and a retry
    assert cli.main(["mcp", "tools", "docs"]) == 0
    assert json.loads(path.read_text())["docs"]["access_token"] == "tok-3"

    fake.valid.clear()
    fake.refresh_ok = False                                            # the refresh token is refused too: sign in again
    assert cli.main(["mcp", "tools", "docs", "--timeout", "20"]) == 0
    assert json.loads(path.read_text())["docs"]["access_token"] == "tok-4"

    assert cli.main(["mcp", "logout", "docs"]) == 0 and "docs" not in json.loads(path.read_text())


def test_autologin_can_be_turned_off_and_login_still_works(fake, capsys, monkeypatch):
    monkeypatch.setenv("FREEHAND_MCP_AUTOLOGIN", "0")
    assert cli.main(["mcp", "add", "docs", "--url", fake.url]) == 0
    assert cli.main(["mcp", "tools", "docs"]) == 1
    assert "run `freehand mcp login docs`" in capsys.readouterr().err and not fake.registered
    assert cli.main(["mcp", "login", "docs", "--timeout", "20"]) == 0
    assert "Signed in to docs" in capsys.readouterr().out
    assert cli.main(["mcp", "tools", "docs"]) == 0


def test_a_401_that_is_not_an_oauth_challenge_does_not_open_a_browser(fake, capsys, monkeypatch):
    opened = []
    monkeypatch.setattr(mcp_oauth.webbrowser, "open", lambda link: opened.append(link))
    monkeypatch.setattr(fake.httpd.RequestHandlerClass, "send", lambda self, status, body=None, extra=None: (
        self.send_response(status), self.send_header("Content-Length", "0"), self.end_headers()))
    assert cli.main(["mcp", "add", "docs", "--url", fake.url]) == 0
    assert cli.main(["mcp", "tools", "docs"]) == 1
    assert "HTTP 401" in capsys.readouterr().err and not opened and not fake.registered


@pytest.mark.parametrize("can_refresh", [False, True])
def test_proactive_renewal_failure_keeps_the_current_login_until_expiry(fake, can_refresh):
    assert cli.main(["mcp", "add", "docs", "--url", fake.url]) == 0
    assert cli.main(["mcp", "tools", "docs", "--timeout", "20"]) == 0
    path = mcp_oauth.store_path()
    saved = json.loads(path.read_text())
    saved["docs"]["expires_at"] = 1030
    if not can_refresh:
        saved["docs"].pop("refresh_token")
    path.write_text(json.dumps(saved))
    fake.refresh_ok = False
    with patch.object(mcp_oauth, "time") as clock:
        clock.time.return_value = 1000
        assert mcp_oauth.access_token("docs", fake.url) == saved["docs"]["access_token"]
        assert len(fake.token_forms) == (2 if can_refresh else 1)
        clock.time.return_value = 1030
        assert mcp_oauth.access_token("docs", fake.url) is None


def test_a_token_another_call_just_saved_is_used_instead_of_a_second_refresh(fake):
    assert cli.main(["mcp", "add", "docs", "--url", fake.url]) == 0
    assert cli.main(["mcp", "tools", "docs", "--timeout", "20"]) == 0
    spec = {"url": fake.url}
    token = mcp_oauth.renew("docs", fake.url, spec, stale="an-older-token", header="", say=print, signin=False)
    assert token == "tok-1" and len(fake.token_forms) == 1             # no refresh: it was already newer
    saved = json.loads(mcp_oauth.store_path().read_text())
    saved["docs"]["expires_at"] = 1030
    mcp_oauth.store_path().write_text(json.dumps(saved))
    with patch.object(mcp_oauth, "time") as clock:
        clock.time.return_value = 1000
        other = mcp_oauth.renew("docs", fake.url, spec, stale="an-older-token", header="", say=print, signin=False)
        assert other == token and len(fake.token_forms) == 1
    saved["docs"]["expires_at"] = 1                                    # an expired token is not "newer", whatever it is
    saved["docs"]["refresh_token"] = "refused"
    mcp_oauth.store_path().write_text(json.dumps(saved))
    fake.refresh_ok = False
    assert mcp_oauth.renew("docs", fake.url, spec, stale=None, header="", say=print, signin=False) is None


def test_a_header_of_the_person_s_own_is_used_instead_of_a_sign_in(fake, capsys, monkeypatch):
    fake.valid.add("mine")
    monkeypatch.setenv("DOCS_TOKEN", "mine")
    assert cli.main(["mcp", "add", "docs", "--url", fake.url, "--header", "Authorization=Bearer ${DOCS_TOKEN}"]) == 0
    assert cli.main(["mcp", "tools", "docs"]) == 0
    assert cli.main(["mcp", "login", "docs"]) == 2
    assert "Authorization header" in capsys.readouterr().err
    assert not mcp_oauth.store_path().exists()


def test_removing_a_server_forgets_its_sign_in(fake):
    assert cli.main(["mcp", "add", "docs", "--url", fake.url]) == 0
    assert cli.main(["mcp", "login", "docs", "--timeout", "20"]) == 0
    assert cli.main(["mcp", "remove", "docs"]) == 0
    assert "docs" not in json.loads(mcp_oauth.store_path().read_text())


def test_a_sign_in_made_for_another_url_is_not_used(fake):
    assert cli.main(["mcp", "add", "docs", "--url", fake.url]) == 0
    assert cli.main(["mcp", "login", "docs", "--timeout", "20"]) == 0
    assert mcp_oauth.entry("docs", fake.url) and mcp_oauth.entry("docs", fake.url + "/other") is None


def test_concurrent_first_use_and_revocation_each_require_only_one_grant(fake):
    ready = threading.Barrier(4, timeout=10)

    def tools(_):
        ready.wait()
        with mcp.open_client("docs", {"url": fake.url}, timeout=5) as server:
            return [tool["name"] for tool in server.tools()]

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(tools, range(4))) == [["search"]] * 4
        fake.valid.clear()
        assert list(pool.map(tools, range(4))) == [["search"]] * 4
    assert len(fake.registered) == 1
    assert [form["grant_type"] for form in fake.token_forms] == ["authorization_code", "refresh_token"]


def test_retry_uses_the_fresh_grant_even_if_it_has_a_short_lifetime(fake):
    fake.expires_in = 30
    transport = mcp.Http({"url": fake.url}, "docs")
    transport.send({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert len(fake.token_forms) == 1
    assert transport.receive(1)["id"] == 1


def test_acp_literal_http_server_does_not_borrow_an_identical_personal_sign_in(fake):
    mcp_oauth.login("docs", {"url": fake.url}, say=lambda _: None, timeout=5)
    with pytest.raises(mcp.McpError, match="HTTP 401"):
        with mcp.Client("docs", {"url": fake.url, "_literal": True}, timeout=5):
            pytest.fail("the ACP connection must supply its own credentials")
    assert len(fake.registered) == len(fake.token_forms) == 1


def test_check_and_remove_from_web_uses_the_same_login_as_the_cli(fake, client, capsys):
    assert client.request("/api/mcp", {"name": "docs", "url": fake.url})[0] == 200
    assert client.request("/api/mcp/docs/tools") == (200, {"tools": [{"name": "search", "description": "Search."}]})
    assert cli.main(["mcp", "list"]) == 0 and "(signed in)" in capsys.readouterr().out
    assert client.request("/api/mcp", {"name": "docs", "remove": True})[0] == 200
    assert not mcp_oauth.entry("docs", fake.url)


def test_unreadable_login_file_is_not_replaced_or_treated_as_a_new_profile(fake, capsys):
    assert cli.main(["mcp", "add", "docs", "--url", fake.url]) == 0
    path = mcp_oauth.store_path()
    path.write_text("{broken", encoding="utf-8")
    assert cli.main(["mcp", "tools", "docs", "--timeout", "5"]) == 1
    assert path.name in capsys.readouterr().err and not fake.registered
    assert path.read_text(encoding="utf-8") == "{broken"


def test_manual_sign_in_uses_pre_registered_client_and_keeps_its_secret_out_of_storage(fake, monkeypatch):
    secret = secrets.token_urlsafe()
    monkeypatch.setenv("DOCS_TEST_CLIENT", secret)
    conf = {"client_id": "registered", "client_secret": "${DOCS_TEST_CLIENT}", "scope": "docs.read"}
    spec = {"url": fake.url, "oauth": conf}
    follow_link = mcp_oauth.webbrowser.open
    monkeypatch.setattr(mcp_oauth.webbrowser, "open", lambda _: pytest.fail("browser must not open"))

    def approve(message):
        link = message.splitlines()[-1]
        assert link.startswith(fake.base + "/authorize?") and secret not in link
        follow_link(link)

    result = mcp_oauth.login("docs", spec, open_browser=False, say=approve, timeout=5)
    assert not fake.registered and result["scope"] == fake.authorized["scope"] == "docs.read"
    assert fake.authorized["client_id"] == "registered" and result["refreshable"]
    assert secret not in mcp_oauth.store_path().read_text() and "access_token" not in result
    fake.valid.clear()
    with mcp.open_client("docs", spec, timeout=5) as client:
        assert client.tools()[0]["name"] == "search"
    assert len(fake.token_forms) == 2 and all(form.get("client_secret") == secret for form in fake.token_forms)


@pytest.mark.parametrize("reason", ["wrong state", "refused"])
def test_unsuccessful_browser_callback_never_exchanges_or_saves_a_code(fake, reason):
    def callback(message):
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(message.splitlines()[-1]).query)
        params = ({"state": "unrelated", "code": "unused"} if reason == "wrong state" else
                  {"state": q["state"][0], "error": "access_denied"})
        url = q["redirect_uri"][0] + "?" + urllib.parse.urlencode(params)
        threading.Thread(target=lambda: urllib.request.urlopen(url, timeout=5).read(), daemon=True).start()

    with pytest.raises(mcp_oauth.OAuthError, match=reason):
        mcp_oauth.login("docs", {"url": fake.url}, open_browser=False, say=callback, timeout=5)
    assert not fake.token_forms and not mcp_oauth.store_path().exists()


def test_cli_manual_login_prints_the_link_on_stderr_and_times_out_without_a_grant(fake, monkeypatch, capsys):
    monkeypatch.setattr(mcp_oauth.webbrowser, "open", lambda _: pytest.fail("browser must not open"))
    assert cli.main(["mcp", "add", "docs", "--url", fake.url]) == 0
    capsys.readouterr()
    assert cli.main(["mcp", "login", "docs", "--no-browser", "--timeout", "0"]) == 1
    out, err = capsys.readouterr()
    assert not out and fake.base + "/authorize?" in err and "no sign-in came back" in err
    assert cli.main(["mcp", "login", "docs", "--port", "65536"]) == 1
    assert "local port" in capsys.readouterr().err and not mcp_oauth.store_path().exists()


def test_only_one_retry_when_a_server_rejects_the_new_grant(fake, monkeypatch):
    # A server can deny access even after sign-in. Do not prompt in a loop or echo a returned credential.
    send = fake.httpd.RequestHandlerClass.send
    attempts = []

    def deny(handler, status, body=None, extra=None):
        if handler.path == "/mcp":
            attempts.append(status)
            if status == 200:
                return send(handler, 401, {"error": "private details"}, {"WWW-Authenticate": "Bearer"})
        return send(handler, status, body, extra)

    monkeypatch.setattr(fake.httpd.RequestHandlerClass, "send", deny)
    with pytest.raises(mcp.McpError, match="HTTP 401") as error:
        with mcp.open_client("docs", {"url": fake.url}, timeout=5):
            pytest.fail("authorization was not granted")
    assert attempts == [401, 200] and len(fake.token_forms) == 1
    assert "private details" not in str(error.value)


def test_sign_in_is_local_to_the_selected_profile(fake, monkeypatch, tmp_path):
    mcp_oauth.login("docs", {"url": fake.url}, say=lambda _: None, timeout=5)
    with monkeypatch.context() as other:
        other.setenv("FREEHAND_HOME", str(tmp_path / "other-profile"))
        assert mcp_oauth.entry("docs", fake.url) is None
        assert not mcp_oauth.forget("docs")
    assert mcp_oauth.entry("docs", fake.url) is not None
