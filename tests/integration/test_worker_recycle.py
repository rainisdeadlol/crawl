import asyncio
import multiprocessing
import os
import time
from collections import Counter

import pytest

from crawl.pool import DeadlineExceeded, WorkerCrash, WorkerPool


def cpu_task(n: int):
    """Trivial CPU task: returns the worker pid and a small checksum."""
    total = 0
    for i in range(10_000):
        total += i * n
    return os.getpid(), total


def cpu_hog(seconds: float):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pass
    return os.getpid()


def spawn_child_then_hang(pidfile: str, seconds: float):
    child = os.fork()
    if child == 0:
        time.sleep(60)
        os._exit(0)
    with open(pidfile, "w") as fh:
        fh.write(str(child))
    time.sleep(seconds)
    return child


def crash_worker():
    os._exit(7)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_recycle_after_25():
    async def go():
        async with WorkerPool(time.monotonic() + 60) as pool:
            return [await pool.submit(cpu_task, i) for i in range(1, 102)]

    pids = [pid for pid, _ in asyncio.run(go())]
    counts = Counter(pids)
    assert len(counts) >= 5, counts  # initial 4 plus a replacement: recycle happened
    assert max(counts.values()) == 25, counts  # no worker ran past the 25-task cap


def test_deadline_enforced():
    async def go():
        async with WorkerPool(time.monotonic() + 5) as pool:
            started = time.monotonic()
            pid = await pool.submit(cpu_hog, 0.05)  # comfortably inside the budget
            quick = time.monotonic() - started
        async with WorkerPool(time.monotonic() + 0.5) as pool:
            started = time.monotonic()
            with pytest.raises(DeadlineExceeded):
                await pool.submit(cpu_hog, 30)
            late = time.monotonic() - started
        return pid, quick, late

    pid, quick, late = asyncio.run(go())
    assert pid > 0
    assert quick < 5, quick
    assert 0.4 <= late <= 5, late


def test_process_group_kill_on_timeout(tmp_path):
    pidfile = tmp_path / "child.pid"

    async def go():
        async with WorkerPool(time.monotonic() + 0.5) as pool:
            with pytest.raises(DeadlineExceeded):
                await pool.submit(spawn_child_then_hang, str(pidfile), 30)
            assert multiprocessing.active_children(), "workers should still be alive"
            for _ in range(200):
                if pidfile.exists() and pidfile.read_text():
                    break
                await asyncio.sleep(0.01)
            child = int(pidfile.read_text())
            for _ in range(200):
                if not _alive(child):
                    return child
                await asyncio.sleep(0.01)
            return child

    child = asyncio.run(go())
    assert not _alive(child), f"task child {child} outlived its worker group"
    assert multiprocessing.active_children() == [], "pool leaked worker processes"


def test_crash_exit_code_capture():
    async def go():
        async with WorkerPool(time.monotonic() + 30) as pool:
            with pytest.raises(WorkerCrash) as info:
                await pool.submit(crash_worker)
            pid, _ = await pool.submit(cpu_task, 7)  # pool survives the crash
            return info.value, pid

    crash, pid = asyncio.run(go())
    assert crash.exitcode == 7
    assert crash.pid > 0
    assert pid > 0
