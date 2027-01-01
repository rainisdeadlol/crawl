"""CRAWL_LOOP_DEBUG: the loop-instrumentation steal (zuvloop's idea)."""

import asyncio
import logging
import time

from crawl.api import run_with_diagnostics


async def _loop_is_debug() -> bool:
    return asyncio.get_running_loop().get_debug()


def test_flag_enables_debug_mode(monkeypatch):
    monkeypatch.setenv("CRAWL_LOOP_DEBUG", "1")
    assert run_with_diagnostics(_loop_is_debug()) is True


def test_default_runs_without_debug(monkeypatch):
    monkeypatch.delenv("CRAWL_LOOP_DEBUG", raising=False)
    assert run_with_diagnostics(_loop_is_debug()) is False


def test_debug_mode_catches_slow_callbacks(monkeypatch):
    """The point of the steal: a blocking callback is surfaced, not silent."""
    monkeypatch.setenv("CRAWL_LOOP_DEBUG", "1")
    records: list[logging.LogRecord] = []

    class _Grab(logging.Handler):
        def emit(self, record):
            records.append(record)

    logging.getLogger("asyncio").addHandler(_Grab())

    async def _stall():
        loop = asyncio.get_running_loop()
        loop.slow_callback_duration = 0.01
        time.sleep(0.05)  # blocking inside the loop: exactly the bug class

    run_with_diagnostics(_stall())
    assert any("took" in r.getMessage() and "seconds" in r.getMessage()
               for r in records), records
