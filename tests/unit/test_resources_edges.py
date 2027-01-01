"""Resource ledger edges: fallback kills, live/dead split, scope teardown."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys

import pytest

from crawl import resources


def test_alive_false_after_child_exits():
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait(timeout=5)

    assert not resources._alive(proc.pid)


def test_alive_false_when_kill_is_denied(monkeypatch):
    def denied(pid, sig):
        raise PermissionError("ptrace scope")

    monkeypatch.setattr(resources.os, "kill", denied)

    assert not resources._alive(os.getpid())


def test_kill_group_falls_back_to_direct_kill(monkeypatch):
    def no_group(pid):
        raise ProcessLookupError("group already gone")

    monkeypatch.setattr(resources.os, "getpgid", no_group)
    killed: list[tuple[int, int]] = []
    monkeypatch.setattr(resources.os, "kill", lambda pid, sig: killed.append((pid, sig)))

    resources._kill_group(4242)

    assert killed == [(4242, signal.SIGKILL)]


def test_kill_group_swallows_total_failure(monkeypatch):
    def blocked(*args):
        raise OSError("process table gone")

    monkeypatch.setattr(resources.os, "getpgid", blocked)
    monkeypatch.setattr(resources.os, "kill", blocked)

    resources._kill_group(4242)


def test_shutdown_splits_live_and_dead_pids(monkeypatch):
    monkeypatch.setattr(resources, "_alive", lambda pid: pid == 111)
    killed: list[int] = []
    monkeypatch.setattr(resources, "_kill_group", killed.append)

    async def go():
        ledger = resources.ResourceLedger("req-edge")
        ledger.register_process(111)
        ledger.register_process(222)
        await ledger.shutdown()
        await ledger.shutdown()
        return ledger

    ledger = asyncio.run(go())

    assert killed == [111, 222]
    assert ledger._pids == []
    assert len(ledger.events) == 1
    assert ledger.events[0]["event"] == "browser.killed"
    assert ledger.events[0]["pid"] == 111
    assert ledger.events[0]["request_id"] == "req-edge"


def test_record_rejects_unknown_event():
    ledger = resources.ResourceLedger("req-rec")

    with pytest.raises(ValueError, match="unknown event"):
        ledger.record("not.a.real.event")


def test_scope_kills_registered_process():
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True
    )
    try:

        async def go():
            async with resources.resource_scope("req-scope") as ledger:
                ledger.register_process(proc.pid)
            return ledger

        ledger = asyncio.run(go())
        proc.wait(timeout=5)
    finally:
        try:
            os.kill(proc.pid, signal.SIGKILL)
        except OSError:
            pass

    assert proc.returncode == -signal.SIGKILL
    assert ledger._pids == []
    assert ledger.request_id == "req-scope"
    assert ledger.events[0]["event"] == "browser.killed"
    assert ledger.events[0]["pid"] == proc.pid
