"""Unix socket path limits apply to encoded bytes, not Unicode characters."""
from __future__ import annotations

import os
from pathlib import Path

from freehand import mcp


def test_unicode_home_uses_the_short_socket_fallback(monkeypatch):
    monkeypatch.setattr(mcp.auth, "home", lambda: Path("/home/" + "用" * 30))
    monkeypatch.setattr(Path, "mkdir", lambda *args, **kwargs: None)
    monkeypatch.setattr(mcp.tempfile, "gettempdir", lambda: "/tmp")
    path = mcp._socket_path("server", {"command": "fake"})
    assert path.parent == Path("/tmp")
    assert len(os.fsencode(path)) <= 96


def test_short_ascii_home_keeps_its_private_socket_directory(monkeypatch):
    monkeypatch.setattr(mcp.auth, "home", lambda: Path("/home/test/.freehand"))
    monkeypatch.setattr(Path, "mkdir", lambda *args, **kwargs: None)
    path = mcp._socket_path("server", {"command": "fake"})
    assert path.parent == Path("/home/test/.freehand/mcp")


def test_long_instance_and_temp_paths_support_a_real_unix_socket(tmp_path, monkeypatch):
    import socket
    import stat
    import pytest

    if os.name != 'posix' or not hasattr(socket, 'AF_UNIX'):
        pytest.skip('requires a Unix socket')
    folder = tmp_path / ('数据' * 20)
    folder.mkdir()
    monkeypatch.setattr(mcp.tempfile, 'gettempdir', lambda: str(folder))
    monkeypatch.setattr(mcp.auth, 'home', lambda: folder / 'first')
    spec = {'command': 'fake', 'cwd': str(tmp_path)}
    path = mcp._socket_path('worker', spec)
    assert len(os.fsencode(path)) <= 96
    assert path == mcp._socket_path('worker', spec)
    assert stat.S_IMODE(path.parent.stat().st_mode) & 0o077 == 0
    monkeypatch.setattr(mcp.auth, 'home', lambda: folder / 'second')
    assert path != mcp._socket_path('worker', spec)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(path))
        path.unlink()
