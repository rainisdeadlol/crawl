import asyncio
import os
import time

from crawl.api import crawl_many
from crawl.pool import WorkerPool


def _urls(local_page, n):
    base = local_page.rsplit("/", 1)[0]
    return [f"{base}/p{i}" for i in range(n)]


def test_crawl_many_one_result_per_request(local_page, make_request):
    urls = _urls(local_page, 3)
    reqs = [make_request(u, f"r{i}") for i, u in enumerate(urls)]
    results = asyncio.run(crawl_many(reqs))
    assert len(results) == 3
    assert [r.request_id for r in results] == [q.request_id for q in reqs]
    assert all(r.status == "ok" for r in results)
    assert all(r.fields["text"] for r in results)


def test_crawl_many_empty():
    assert asyncio.run(crawl_many([])) == []


def test_crawl_many_packages_errors_without_losing_others(local_page, make_request):
    good = make_request(local_page, "good")
    bad = make_request("http://127.0.0.1:1/", "bad")
    results = asyncio.run(crawl_many([good, bad]))
    by_id = {r.request_id: r for r in results}
    assert by_id["good"].status == "ok"
    assert by_id["bad"].status == "error"
    assert by_id["bad"].errors


def test_fresh_and_persistent_workers_agree(local_page, make_request):
    urls = _urls(local_page, 4)
    reqs = [make_request(u, f"r{i}") for i, u in enumerate(urls)]
    fresh = asyncio.run(crawl_many(reqs, worker_mode="fresh", max_workers=2))
    persistent = asyncio.run(crawl_many(reqs, worker_mode="persistent", max_workers=2))
    assert [r.status for r in fresh] == [r.status for r in persistent]
    assert [r.fields for r in fresh] == [r.fields for r in persistent]


def test_fresh_mode_recycles_workers_and_persistent_reuses():
    # Fork-safe (explicit forkserver, no monkeypatch inheritance): a fresh worker
    # per task must give distinct pids, a persistent worker reused across tasks
    # must give one. This recycle is what keeps warm state from accumulating
    # across URLs; if it broke, the distinct-pid assertion would fail.
    async def pids(max_tasks):
        async with WorkerPool(
            deadline=time.monotonic() + 30, max_workers=1, max_tasks=max_tasks
        ) as pool:
            return [await pool.submit(os.getpid) for _ in range(4)]

    fresh = asyncio.run(pids(1))
    persistent = asyncio.run(pids(25))
    assert len(set(fresh)) == 4, fresh
    assert len(set(persistent)) == 1, persistent


def test_workers_come_from_the_forkserver():
    """The documented start method is explicit, not Python's default.

    Python 3.14 defaults to forkserver on Linux, 3.12/3.13 default to fork:
    a forked child of a multi-threaded parent can deadlock, and CI hit the
    45 s per-URL deadline on every batch test under 3.12 and 3.13. A
    forkserver worker's parent is the forkserver process, not this process.
    """
    async def worker_ppid():
        async with WorkerPool(
            deadline=time.monotonic() + 30, max_workers=1, max_tasks=1
        ) as pool:
            return await pool.submit(os.getppid)

    assert asyncio.run(worker_ppid()) != os.getpid()
