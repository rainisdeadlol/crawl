import asyncio
import os
import signal
import subprocess
import sys

from crawl.resources import resource_scope


def _spawn():
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        start_new_session=True,
    )


def _alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_cleanup_on_success():
    async def go():
        proc = _spawn()
        async with resource_scope("t") as scope:
            scope.register_process(proc.pid)
        return proc

    proc = asyncio.run(go())
    proc.wait(timeout=5)
    assert proc.returncode == -signal.SIGKILL
    assert not _alive(proc.pid)


def test_cleanup_on_exception():
    async def go():
        proc = _spawn()
        try:
            async with resource_scope("t") as scope:
                scope.register_process(proc.pid)
                raise RuntimeError("boom")
        except RuntimeError:
            pass
        return proc

    proc = asyncio.run(go())
    proc.wait(timeout=5)
    assert proc.returncode == -signal.SIGKILL
    assert not _alive(proc.pid)


def test_cleanup_on_cancel():
    async def go():
        proc = _spawn()
        try:
            async with resource_scope("t") as scope:
                scope.register_process(proc.pid)
                raise asyncio.CancelledError()
        except asyncio.CancelledError:
            pass
        return proc

    proc = asyncio.run(go())
    proc.wait(timeout=5)
    assert proc.returncode == -signal.SIGKILL
    assert not _alive(proc.pid)
