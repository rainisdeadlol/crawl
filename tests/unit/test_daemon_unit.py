"""In-process unit tests for crawl/daemon.py internals.

The integration tests drive serve() through subprocesses, which coverage
cannot see; these pin _handle (via a real AF_UNIX socketpair), _run_main's
capture behavior, and the default socket path.
"""
from __future__ import annotations

import json
import os
import socket

from crawl import daemon


def _roundtrip(payload_bytes: bytes, main) -> dict | None:
    """Feed one request through _handle over a real socketpair."""
    client, server = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.sendall(payload_bytes)
        daemon._handle(server, main)
        buf = b""
        client.settimeout(5)
        while not buf.endswith(b"\n"):
            chunk = client.recv(65536)
            if not chunk:
                return None
            buf += chunk
        return json.loads(buf)
    finally:
        client.close()
        server.close()


def _fake_main(argv):
    print(f"out:{' '.join(argv)}")
    print("err-line", file=__import__("sys").stderr)
    return 7


def test_handle_ok_round_trip():
    resp = _roundtrip(
        json.dumps({"op": "main", "argv": ["u1", "u2"]}).encode() + b"\n",
        _fake_main,
    )
    assert resp["ok"] is True
    assert resp["rc"] == 7
    assert resp["lines"] == ["out:u1 u2"]
    assert resp["err"] == "err-line\n"


def test_handle_bad_json_returns_ok_false():
    resp = _roundtrip(b"not json\n", _fake_main)
    assert resp["ok"] is False
    assert resp["lines"] == []
    assert "crawl daemon" in resp["err"]


def test_handle_usage_error_returns_rc_not_daemon_death():
    """A malformed request (argparse SystemExit) must answer, never kill."""
    from crawl.cli import main as cli_main

    resp = _roundtrip(
        json.dumps({"op": "main", "argv": ["--frontier", "2", "a", "b"]}).encode() + b"\n",
        cli_main,
    )
    assert resp["ok"] is True
    assert resp["rc"] == 2  # parser.error's usage text is on the captured stderr
    assert "usage:" in resp["err"]


def test_handle_connection_closed_silently():
    client, server = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.close()  # no request at all: _handle must return, not raise
        daemon._handle(server, _fake_main)
    finally:
        server.close()


def test_run_main_captures_streams_and_rc():
    lines, err, rc = daemon._run_main(["a"], _fake_main)
    assert lines == ["out:a"]
    assert err == "err-line\n"
    assert rc == 7


def test_default_socket_path_uses_xdg():
    old = os.environ.get("XDG_RUNTIME_DIR")
    try:
        os.environ["XDG_RUNTIME_DIR"] = "/run/user/99"
        assert daemon.default_socket_path() == "/run/user/99/crawl-daemon.sock"
        del os.environ["XDG_RUNTIME_DIR"]
        assert daemon.default_socket_path().startswith("/tmp/")
    finally:
        if old is not None:
            os.environ["XDG_RUNTIME_DIR"] = old
