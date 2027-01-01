"""Persistent crawl daemon: the CLI runs in a long-lived process.

One request is one JSON line over a unix socket: ``{"op": "main", "argv": [...]}``.
One reply is one JSON line: ``{"ok": bool, "rc": int, "lines": [...], "err": str}``.
The reply's lines are byte-identical to what the direct CLI prints, because
the daemon runs the same ``crawl.cli.main`` and captures its stdout.

The daemon holds the import chain and every process-wide budget (per-host
politeness, caches), so repeat calls skip interpreter imports entirely.
Requests are handled one at a time; batch URLs parallelize inside
``crawl_many`` exactly as they do for the direct CLI. The socket is 0600:
same-user only, the same trust boundary as running the CLI yourself.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import socket


def default_socket_path() -> str:
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "crawl-daemon.sock")


def request(socket_path: str, payload: dict) -> dict | None:
    """Client side. None = no live daemon answered (caller falls back)."""
    if not os.path.exists(socket_path):
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(10.0)  # connect + send must be prompt
            conn.connect(socket_path)
            conn.sendall((json.dumps(payload) + "\n").encode())
            conn.settimeout(None)  # the crawl itself takes as long as it takes
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = conn.recv(65536)
                if not chunk:
                    return None
                buf += chunk
        return json.loads(buf)
    except (OSError, json.JSONDecodeError):
        return None


def serve(socket_path: str | None = None) -> None:
    socket_path = socket_path or default_socket_path()
    from crawl.cli import main  # the heavy import happens once, here

    if os.path.exists(socket_path):
        os.unlink(socket_path)  # stale socket from a dead daemon
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(socket_path)
    os.chmod(socket_path, 0o600)
    server.listen(8)
    try:
        while True:
            conn, _ = server.accept()
            with conn:
                _handle(conn, main)
    finally:
        with contextlib.suppress(OSError):
            server.close()
            os.unlink(socket_path)


def _handle(conn: socket.socket, main) -> None:
    try:
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = conn.recv(65536)
            if not chunk:
                return
            buf += chunk
        payload = json.loads(buf)
        argv = [str(arg) for arg in payload.get("argv", [])]
        lines, err, rc = _run_main(argv, main)
        resp: dict = {"ok": True, "rc": rc, "lines": lines, "err": err}
    except Exception as exc:  # one bad request must not kill the daemon
        resp = {"ok": False, "rc": 1, "lines": [], "err": f"crawl daemon: {exc!r}"}
    with contextlib.suppress(OSError):
        conn.sendall((json.dumps(resp) + "\n").encode())


def _run_main(argv: list[str], main) -> tuple[list[str], str, int]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        try:
            rc = main(argv)
        except SystemExit as exc:
            # argparse usage errors (missing URLs, bad flags) exit via
            # SystemExit - a BaseException the generic handler below would
            # miss, killing the daemon on one malformed request. The usage
            # text is already on the captured stderr.
            code = exc.code
            if code is None:
                rc = 0
            elif isinstance(code, int):
                rc = code
            else:
                rc = 1
    return out_buf.getvalue().splitlines(), err_buf.getvalue(), rc
