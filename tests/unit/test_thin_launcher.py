"""Unit tests for the thin launcher (crawl/__main__) - in-process.

The daemon integration tests exercise this module only through
subprocesses, which coverage does not see; these pin the launcher's
branching directly: the kill switch, flag-only and no-URL skips, the
forward-print path, fallback on dead/failed daemon, and socket parsing.
"""
from __future__ import annotations

import pytest

from crawl import __main__ as launcher

DEAD_URL = "http://127.0.0.1:1/launcher-probe"
CRAWL_ARGS = ["--allow-local-fixture", "--cache-mode", "bypass"]


def test_kill_switch_returns_none_without_contact(monkeypatch):
    monkeypatch.setenv("CRAWL_DAEMON", "0")
    from crawl import daemon as daemon_mod

    def boom(*a, **k):
        raise AssertionError("request() must not run with CRAWL_DAEMON=0")

    monkeypatch.setattr(daemon_mod, "request", boom)
    assert launcher._try_daemon([DEAD_URL]) is None


def test_flag_only_argv_returns_none(monkeypatch):
    from crawl import daemon as daemon_mod

    def boom(*a, **k):
        raise AssertionError("config/version verbs must not contact the daemon")

    monkeypatch.setattr(daemon_mod, "request", boom)
    assert launcher._try_daemon(["--version"]) is None
    assert launcher._try_daemon(["--print-config"]) is None
    assert launcher._try_daemon(["serve", "--socket", "/tmp/x.sock"]) is None


def test_no_url_argv_falls_back(monkeypatch):
    # A flag-value pair with no URL is a usage error the daemon-side CLI
    # reports identically; with no daemon the launcher falls back.
    from crawl import daemon as daemon_mod

    monkeypatch.setattr(daemon_mod, "request", lambda path, payload: None)
    assert launcher._try_daemon(["--cache-mode", "bypass"]) is None


def test_all_flags_argv_skips_the_daemon(monkeypatch):
    from crawl import daemon as daemon_mod

    def boom(*a, **k):
        raise AssertionError("flag-only argv must not contact the daemon")

    monkeypatch.setattr(daemon_mod, "request", boom)
    assert launcher._try_daemon(["--no-retry"]) is None


def test_forward_prints_lines_and_returns_rc(monkeypatch, capsys):
    from crawl import daemon as daemon_mod

    monkeypatch.setattr(daemon_mod, "request",
                        lambda path, payload: {"ok": True, "rc": 0,
                                               "lines": ['{"url": "x"}'],
                                               "err": "warn text"})
    rc = launcher._try_daemon([DEAD_URL])
    captured = capsys.readouterr()
    assert rc == 0
    assert '{"url": "x"}' in captured.out
    assert "warn text" in captured.err


def test_failed_or_dead_daemon_falls_back(monkeypatch):
    from crawl import daemon as daemon_mod

    monkeypatch.setattr(daemon_mod, "request", lambda path, payload: None)
    assert launcher._try_daemon([DEAD_URL]) is None
    monkeypatch.setattr(daemon_mod, "request",
                        lambda path, payload: {"ok": False, "rc": 1,
                                               "lines": [], "err": ""})
    assert launcher._try_daemon([DEAD_URL]) is None


def test_fallback_runs_the_cli_in_process(monkeypatch, capsys):
    monkeypatch.setenv("CRAWL_DAEMON", "0")
    rc = launcher.main([DEAD_URL, *CRAWL_ARGS])
    assert rc == 1
    assert capsys.readouterr().out.strip()


def test_serve_socket_parsing():
    assert launcher._serve_socket(["--socket", "/tmp/a.sock"]) == "/tmp/a.sock"
    assert launcher._serve_socket(["--socket=/tmp/b.sock"]) == "/tmp/b.sock"
    assert launcher._serve_socket([]).endswith("crawl-daemon.sock")


def test_daemon_socket_env_override(monkeypatch):
    monkeypatch.setenv("CRAWL_DAEMON_SOCKET", "/custom/d.sock")
    assert launcher._daemon_socket() == "/custom/d.sock"
    monkeypatch.delenv("CRAWL_DAEMON_SOCKET")
    assert launcher._daemon_socket().endswith("crawl-daemon.sock")


def test_main_serve_dispatches_without_crawling(monkeypatch):
    called = {}
    from crawl import daemon as daemon_mod

    def fake_serve(path):
        called["path"] = path
        raise SystemExit(0)

    monkeypatch.setattr(daemon_mod, "serve", fake_serve)
    with pytest.raises(SystemExit):
        launcher.main(["serve", "--socket", "/tmp/s.sock"])


def test_main_forwards_through_the_daemon(monkeypatch, capsys):
    from crawl import daemon as daemon_mod

    monkeypatch.setattr(daemon_mod, "request",
                        lambda path, payload: {"ok": True, "rc": 0,
                                               "lines": ["row"], "err": ""})
    assert launcher.main([DEAD_URL]) == 0
    assert "row" in capsys.readouterr().out
