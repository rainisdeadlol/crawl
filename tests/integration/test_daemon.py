"""Persistent crawl daemon: line-JSON over a unix socket.

The daemon runs crawl.cli.main in a long-lived process; the thin
``python -m crawl`` launcher forwards argv verbatim and prints the captured
stdout lines back, so daemon output is byte-identical to the direct CLI by
construction. CRAWL_DAEMON=0 is the kill switch.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

DEAD_URL = "http://127.0.0.1:1/below-zero"
CRAWL_ARGS = ["--allow-local-fixture", "--cache-mode", "bypass"]


class _Fixture(BaseHTTPRequestHandler):
    body = (
        b"<html><head><title>BZ</title></head><body>"
        b"<p>daemon fixture page with enough plain prose to extract cleanly.</p>"
        b"</body></html>"
    )

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, format, *args):
        pass


@pytest.fixture()
def fixture_url():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Fixture)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/p"
    srv.shutdown()
    srv.server_close()


def _start_daemon(sock_path: str) -> subprocess.Popen:
    env = {**os.environ, "CRAWL_DAEMON": "0"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "crawl", "serve", "--socket", sock_path],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    deadline = time.time() + 60
    while time.time() < deadline:
        if os.path.exists(sock_path):
            return proc
        if proc.poll() is not None:
            raise AssertionError(f"serve exited early: {proc.stderr.read()!r}")
        time.sleep(0.05)
    proc.terminate()
    raise AssertionError("daemon socket never appeared")


def _stop_daemon(proc: subprocess.Popen) -> None:
    proc.terminate()
    proc.wait(timeout=30)


def _ask(sock_path: str, payload: dict, timeout: float = 180) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(timeout)
        conn.connect(sock_path)
        conn.sendall((json.dumps(payload) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = conn.recv(65536)
            assert chunk, "daemon closed without a reply"
            buf += chunk
    return json.loads(buf)


def test_serve_round_trip_error_row(tmp_path):
    sock = str(tmp_path / "d.sock")
    proc = _start_daemon(sock)
    try:
        resp = _ask(sock, {"op": "main", "argv": [DEAD_URL, *CRAWL_ARGS]})
    finally:
        _stop_daemon(proc)
    assert resp["ok"] is True
    assert resp["rc"] == 1
    row = json.loads(resp["lines"][0])
    assert row["status"] == "error" and row["url"] == DEAD_URL


def test_client_forward_matches_direct(tmp_path, fixture_url):
    sock = str(tmp_path / "d.sock")
    proc = _start_daemon(sock)
    try:
        argv = [fixture_url, *CRAWL_ARGS]
        direct = subprocess.run(
            [sys.executable, "-c",
             "import sys; from crawl.cli import main; sys.exit(main(sys.argv[1:]))", *argv],
            env={**os.environ, "CRAWL_DAEMON": "0"},
            capture_output=True, text=True, timeout=180,
        )
        via = subprocess.run(
            [sys.executable, "-m", "crawl", *argv],
            env={**os.environ, "CRAWL_DAEMON_SOCKET": sock},
            capture_output=True, text=True, timeout=180,
        )
    finally:
        _stop_daemon(proc)
    assert direct.returncode == 0
    assert via.returncode == direct.returncode
    assert via.stdout == direct.stdout
    assert via.stdout.strip()


def test_client_falls_back_when_daemon_missing(monkeypatch, capsys):
    monkeypatch.setenv("CRAWL_DAEMON", "0")
    from crawl.cli import main

    assert main([DEAD_URL, *CRAWL_ARGS]) == 1
    assert capsys.readouterr().out.strip()


def test_kill_switch_never_contacts_daemon(monkeypatch):
    monkeypatch.setenv("CRAWL_DAEMON", "0")
    from crawl import daemon as daemon_mod
    from crawl.cli import main

    def boom(*args, **kwargs):
        raise AssertionError("request() must not run with CRAWL_DAEMON=0")

    monkeypatch.setattr(daemon_mod, "request", boom)
    assert main([DEAD_URL, *CRAWL_ARGS]) == 1
