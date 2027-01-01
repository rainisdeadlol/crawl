from __future__ import annotations

import os
import signal

from crawl import events


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _kill_group(pid: int) -> None:
    try:
        os.killpg(os.getpgid(pid), signal.SIGKILL)
    except (OSError, ProcessLookupError):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


class ResourceLedger:
    """Owns real per-request resources and guarantees cleanup on every path."""

    def __init__(self, request_id: str) -> None:
        self.request_id = request_id
        self._pids: list[int] = []
        self.events: list[dict] = []

    def register_process(self, pid: int) -> None:
        self._pids.append(pid)

    def record(self, name: str, **fields: object) -> None:
        self.events.append(events.emit(name, request_id=self.request_id, **fields))

    async def shutdown(self) -> None:
        for pid in self._pids:
            if _alive(pid):
                self.record("browser.killed", pid=pid)
            _kill_group(pid)
        self._pids.clear()


class ResourceScope:
    def __init__(self, request_id: str) -> None:
        self.ledger = ResourceLedger(request_id)

    async def __aenter__(self) -> ResourceLedger:
        return self.ledger

    async def __aexit__(self, _exc_type, _exc, _tb) -> None:
        await self.ledger.shutdown()


def resource_scope(request_id: str) -> ResourceScope:
    return ResourceScope(request_id)
