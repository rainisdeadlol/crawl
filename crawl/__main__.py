"""Thin launcher: daemon client first, full CLI on fallback.

Module-level imports stay stdlib-only so ``python -m crawl <url>`` with a
live daemon skips the heavy crawl.api import chain entirely (the daemon
holds it warm and returns byte-identical output, because it runs the same
crawl.cli.main and captures its stdout). The heavy CLI lives in crawl.cli
and is imported here only on fallback. CRAWL_DAEMON=0 disables forwarding.
"""
from __future__ import annotations

import os
import sys

_FLAG_ONLY = ("--version", "--help", "--print-config", "--check-config")


def _daemon_socket() -> str:
    # crawl/__init__ is light (lazy API exports), so the config layer is safe
    # to import here; the daemon fast path must stay free of crawl.api.
    from crawl import appconfig

    configured = str(appconfig.value("CRAWL_DAEMON_SOCKET", ""))
    if configured:
        return configured
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "crawl-daemon.sock")


def _serve_socket(argv: list[str]) -> str:
    for i, arg in enumerate(argv):
        if arg == "--socket" and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--socket="):
            return arg.split("=", 1)[1]
    return _daemon_socket()


def _try_daemon(argv: list[str]) -> int | None:
    """Forward one crawl to the daemon; None = fall back to in-process."""
    from crawl import appconfig  # noqa: PLC0415 - stdlib-only module level

    if str(appconfig.value("CRAWL_DAEMON", "")) == "0":
        return None
    if not argv or argv[0] in _FLAG_ONLY or argv[0] == "serve":
        return None
    if all(arg.startswith("-") for arg in argv):
        return None  # no URL on the command line: nothing to forward
    from crawl.daemon import request

    resp = request(_daemon_socket(), {"op": "main", "argv": argv})
    if resp is None or not resp.get("ok"):
        return None
    if resp.get("err"):
        sys.stderr.write(resp["err"])
    for line in resp.get("lines", ()):
        print(line)
    return int(resp.get("rc", 1))


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "serve":
        from crawl.daemon import serve

        serve(_serve_socket(argv[1:]))
        return 0
    forwarded = _try_daemon(argv)
    if forwarded is not None:
        return forwarded
    from crawl.cli import main as cli_main

    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main())  # pragma: no cover
