"""L14: one browser process group, contexts for pages, no orphan on any exit."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time

import pytest

from crawl.adapters.browser import BrowserLauncher, Engine, chromium_path, kill_group

# Child spawns a grandchild that outlives it, then sleeps. The grandchild is
# Stand-in for chrome: a browser with no pdeathsig.
_CHILD = (
    "import subprocess, sys, time\n"
    "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
    "print(g.pid, flush=True)\n"
    "time.sleep(120)\n"
)

ENGINES: list[Engine] = ["patchright", "playwright"]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _group_pids(pgid: int) -> list[int]:
    """Every live process in pgid; the group dies only when this list is empty."""
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            if os.getpgid(int(entry)) == pgid:
                found.append(int(entry))
        except OSError:
            continue
    return found


def test_group_kill():
    """Model the browser as a grandchild of a crashed child: kill the group,
    not just the child, or the grandchild is orphaned (a 232-chrome leak)."""
    child = subprocess.Popen(
        [sys.executable, "-c", _CHILD],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    grandchild: int | None = None
    try:
        assert child.stdout is not None
        grandchild = int(child.stdout.readline().strip())
        assert _alive(grandchild), "grandchild must start alive"
        kill_group(child.pid)
        child.wait(timeout=5)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and _alive(grandchild):
            time.sleep(0.1)
        assert not _alive(grandchild), "grandchild orphaned after group kill"
    finally:
        kill_group(child.pid)
        if grandchild is not None:
            try:
                os.kill(grandchild, signal.SIGKILL)
            except OSError:
                pass


def _require_binary(engine: Engine) -> None:
    if chromium_path(engine) is None:
        pytest.skip(
            f"{engine} chromium binary is not installed; "
            f"install it with `uv run {engine} install chromium`"
        )


@pytest.mark.parametrize("engine", ENGINES)
def test_contexts_not_processes(engine: Engine):
    """Two contexts and two pages must still be one browser process."""
    _require_binary(engine)

    async def go() -> int:
        launcher = BrowserLauncher(engine)
        await launcher.start()
        try:
            pgid = launcher.pid
            ctx_a, ctx_b = await launcher.new_context(), await launcher.new_context()
            page_a, page_b = await ctx_a.new_page(), await ctx_b.new_page()
            await page_a.set_content("<p>alpha</p>")
            await page_b.set_content("<p>beta</p>")
            assert await page_a.locator("p").inner_text() == "alpha"
            assert await page_b.locator("p").inner_text() == "beta"
            leaders = [pid for pid in _group_pids(pgid) if pid == pgid]
            assert leaders == [pgid], f"one browser process, got leaders={leaders}"
            await ctx_a.close()
            await ctx_b.close()
            return pgid
        finally:
            await launcher.close()

    pgid = asyncio.run(go())
    _wait_group_empty(pgid, "close()")


@pytest.mark.parametrize("engine", ENGINES)
def test_kill_takes_whole_group_down(engine: Engine):
    """The timeout/crash path: kill() must leave no live member of the group."""
    _require_binary(engine)

    async def go() -> int:
        launcher = BrowserLauncher(engine)
        await launcher.start()
        pgid = launcher.pid
        ctx = await launcher.new_context()
        page = await ctx.new_page()
        await page.set_content("<p>x</p>")
        assert _group_pids(pgid), "browser must be alive before kill"
        launcher.kill()
        _wait_group_empty(pgid, "kill()")
        await launcher.close()  # idempotent: a dead browser must not raise on close
        return pgid

    asyncio.run(go())


def _wait_group_empty(pgid: int, action: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and _group_pids(pgid):
        time.sleep(0.1)
    assert _group_pids(pgid) == [], f"{action} left live pids in group {pgid}"
