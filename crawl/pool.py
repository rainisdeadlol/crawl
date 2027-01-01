from __future__ import annotations

import asyncio
import atexit
import inspect
import multiprocessing
import os
import shutil
import signal
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from crawl import config
from crawl.adapters.browser import BrowserHolder

# pebble is deferred to pool construction: it costs ~254 ms to import and a
# single-page crawl never builds a pool. Module-level imports here would tax
# every CLI one-shot and library import for a dependency only batches touch.

T = TypeVar("T")


class DeadlineExceeded(TimeoutError):
    """The task's remaining budget ran out."""


class WorkerCrash(OSError):
    """A worker died mid-task; ``exitcode`` is its process exit code."""

    def __init__(self, pid: int, exitcode: int) -> None:
        self.pid = pid
        self.exitcode = exitcode
        super().__init__(f"worker {pid} exited with code {exitcode}")


def _group_exit(signum: int, _frame: object) -> None:
    # pebble stops a timed-out or closing worker with SIGTERM; take its whole
    # process group down too so grandchildren a task spawned do not outlive
    # the deadline. Abort the worker's browser holder first: pebble's stop is
    # a bare terminate, so when the signal lands while the worker's loop is
    # still serving the last crawl, the graceful close must no-op and the
    # launcher's profile dir would be left behind. abort() is sync and
    # loop-state independent: kill the group, reap the temp profile.
    holder = getattr(multiprocessing.current_process(), "_crawl_browser_holder", None)
    if holder is not None:
        try:
            holder.abort()
        except Exception:
            pass
    try:
        os.killpg(os.getpgid(0), signal.SIGKILL)
    except OSError:
        os._exit(128 + signum)


def _worker_init() -> None:
    try:
        os.setsid()
    except OSError:
        pass  # already a group leader, so killpg stays scoped to this worker
    signal.signal(signal.SIGTERM, _group_exit)


def _worker_setup() -> None:
    """Per-worker state: session, signals, and the browser holder.

    The holder is created here, inside the worker, and carried to every
    submitted crawl as an argument, never as module state in the parent.
    """
    _worker_init()
    holder = BrowserHolder()
    atexit.register(holder.close)
    setattr(multiprocessing.current_process(), "_crawl_browser_holder", holder)


def _accepts_browser_holder(function: Callable[..., Any]) -> bool:
    try:
        parameter = inspect.signature(function).parameters.get("browser_holder")
    except (TypeError, ValueError):
        return False
    return parameter is not None and parameter.kind in (
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        inspect.Parameter.KEYWORD_ONLY,
    )


def _worker_dispatch[T](function: Callable[..., T], args: tuple, kwargs: dict) -> T:
    """Run a scheduled task, handing it this worker's browser holder.

    pebble's schedule() pickles the function and its arguments from the
    parent, so a worker-local holder cannot ride along as an argument. The
    initializer installs it on the worker's own process object; only
    functions that declare ``browser_holder`` (the crawl entry) receive it.
    """
    holder = getattr(multiprocessing.current_process(), "_crawl_browser_holder", None)
    if (
        holder is not None
        and "browser_holder" not in kwargs
        and _accepts_browser_holder(function)
    ):
        kwargs = {**kwargs, "browser_holder": holder}
    return function(*args, **kwargs)


class WorkerPool:
    """pebble pool sized from the request budgets, with a per-task deadline.

    ``deadline`` is optional: a reused pool (see crawl._WORKER_POOLS)
    passes ``None`` and every submit carries its own per-task timeout."""

    def __init__(
        self,
        deadline: float | None = None,
        *,
        max_workers: int = config.MAX_WORKERS,
        max_tasks: int = config.MAX_TASKS_PER_WORKER,
    ) -> None:
        self._deadline = deadline
        from pebble import ProcessPool
        from pebble.common import ProcessExpired

        self._process_expired = ProcessExpired
        self._pool = ProcessPool(
            max_workers=max_workers,
            max_tasks=max_tasks,
            initializer=_worker_setup,
            # Explicit forkserver: Python 3.14 defaults to it on Linux, but
            # 3.12/3.13 default to fork, which deadlocks a forked child of a
            # multi-threaded parent (the README promises forkserver).
            context=multiprocessing.get_context("forkserver"),
        )
        self._closed = False

    async def submit(
        self, function: Callable[..., T], *args: Any, timeout: float | None = None, **kwargs: Any
    ) -> T:
        if timeout is None:
            if self._deadline is not None:
                timeout = self._deadline - time.monotonic()
            else:
                # a reused pool has no batch deadline; pebble runs the task
                # unbounded unless the caller passes one
                raise DeadlineExceeded("no per-task timeout and no pool deadline")
        if timeout <= 0:
            raise DeadlineExceeded("request budget exhausted")
        # pebble starts this timeout when the worker begins the task
        future = self._pool.schedule(
            _worker_dispatch, args=(function, args, kwargs), timeout=timeout
        )
        try:
            return await asyncio.wrap_future(future)
        except TimeoutError as exc:
            # "Task timeout" is pebble's deadline marker, not a task-raised error
            if exc.args[:1] != ("Task timeout",):
                raise
            raise DeadlineExceeded("task exceeded the remaining budget") from exc
        except self._process_expired as exc:
            raise WorkerCrash(exc.pid or 0, exc.exitcode) from exc

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        await asyncio.to_thread(self._shutdown)

    def _shutdown(self) -> None:
        self._pool.close()
        self._pool.join()
        self._sweep_orphan_profiles()

    def _sweep_orphan_profiles(self) -> None:
        """Reap browser profile dirs whose owning worker is gone.

        A SIGKILLed worker cannot run its own rmtree (pebble's stop grace can
        cut the SIGTERM handler short), so the dir name carries the worker's
        pid and the parent reaps dirs of dead owners after join(). Dirs of
        live pools are untouched; dead-pid debris from any earlier run is
        cleaned here too.
        """
        for profile in Path(tempfile.gettempdir()).glob("crawl-browser-*"):
            parts = profile.name.split("-")
            try:
                owner = int(parts[2])
            except (IndexError, ValueError):
                continue
            try:
                os.kill(owner, 0)
            except ProcessLookupError:
                shutil.rmtree(profile, ignore_errors=True)
            except OSError:
                continue

    async def __aenter__(self) -> WorkerPool:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()
