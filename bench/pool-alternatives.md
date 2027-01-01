# Pool alternatives for /crawl (pebble replacement evaluation)

Date: 2026-10-20. Evidence: source reading (no long benchmarks). /crawl baseline: pebble 5.2.3 in `.venv`, `crawl/pool.py` wraps `ProcessPool(max_workers, max_tasks, initializer=_worker_setup)` with per-task `timeout` (DeadlineExceeded), `ProcessExpired` → `WorkerCrash(pid, exitcode)`, `_group_exit` SIGTERM handler that aborts the browser holder and SIGKILLs the whole process group (so chrome grandchildren die), `max_tasks` recycling, forkserver start method. The per-child re-import cost: each forkserver child re-imported `crawl.pipeline` (~870 ms), scaling with worker count; pool reuse (shipped) removed it.

License gate: only Apache/MIT/BSD/ISC/MPL-2.0-class for INTEGRATE/STEAL-CODE.

---

## 1. cjrh/deadpool — verdict: STEAL-CODE (not INTEGRATE as drop-in)

**What it is.** `deadpool-executor`, a concurrent.futures `Executor` implementation (not asyncio-native; integrates via `asyncio.wrap_future` exactly like pebble's `schedule()`). Apache-2.0 **or** AGPL-3.0, your choice. Version 2026.11.4, released 2026-12-02 (very fresh). Python 3.10+, classifiers through 3.14. Linux-only. Dev status 3-Alpha. Deps: `psutil`, `setproctitle`.

**Most valuable for /crawl:**
1. **Task timeout → SIGKILL of the whole process tree, built in.** This is exactly what /crawl hand-rolled as `_group_exit` (SIGTERM → `holder.abort()` → `os.killpg(SIGKILL)`). Deadpool makes the hard kill native, and guarantees the finalizer does *not* run on it (same semantics /crawl already assumes: the sweeper, not the holder, cleans up after hard kills).
2. **"The pool must never enter a broken state."** This is its raison d'être, motivated by pebble's known RuntimeError issue (#42) that bricks the pool. A killed worker is simply replaced; tasks raise `ProcessError`. /crawl's WorkerCrash mapping is the minimal version of this.
3. **`max_tasks_per_child`, `initializer`, `finalizer`** — same parameter shape /crawl already passes to pebble.

**Honest downsides:** alpha status, single-maintainer, Linux-only, two extra deps (`setproctitle` has no path to /crawl). It defaults to forkserver — **it does not fix the per-child re-import cost**. It only avoids the tax if you switch it to `fork`, which the author explicitly advises against (propagating threads/locks via fork). `submit()` can block when the backlog fills (default 1000) and the README warns against calling it from the event-loop thread.

**Next step if adopted.** Port ~60 lines: task-timeout → SIGKILL process tree + never-broken worker replacement into `crawl/pool.py`. Keep pebble. What deliberately not to take: `setproctitle` dep, the remote executor, RSS/trim machinery, the TLA+ model.

**What breaks first.** `holder.abort()` on hard kill: deadpool's SIGKILL leaves no finalizer hook, so orphan `crawl-browser-*` dirs must be swept by pid as today (`_sweep_orphan_profiles`) — which /crawl already has, so no loss.

---

## 2. joblib/loky — verdict: REJECT (integration), STEAL-IDEA (the reusable-executor pattern)

**What it is.** The joblib process pool. BSD-3-Clause. Version 3.7.0, 2026-09-29, actively maintained (joblib core dependency). Python 3.11+, 3.14 classifier present. Deps: `cloudpickle` (+ optional psutil). Start method `loky` = **fork + exec on POSIX** (re-imports the module, like forkserver).

**Most valuable for /crawl:**
1. **The reusable-executor singleton is exactly the per-child re-import fix.** `get_reusable_executor()` keeps one executor alive across calls, resizes dynamically, and shuts idle workers down after a configurable timeout. Child cold-start is amortized across *all* batches in the process, not paid per batch. That is the pool-REUSE move, packaged by someone who maintained it for years.
2. Worker recycling via `max_tasks_per_child` is supported by the loky backend.
3. Cloudpickle pickling is more forgiving than pebble's.

**Why REJECT as integration:** **no per-task timeout kill.** Loky's `timeout` param is the *idle worker* timeout, not a task deadline — there is no mechanism to terminate a running task's worker on deadline. Also `fork` start method exists but is explicitly warned against, same hazard as /crawl. Crash handling is coarser than pebble's per-task `ProcessExpired`.

**Next step if adopted.** None — do not integrate. Instead copy the singleton-reuse shape into `crawl/pool.py` (see summary).

**What breaks first.** N/A (not adopted). If someone insists: the missing per-task kill is the first thing you re-implement by hand, i.e. you're back to building pebble.

---

## 3. celery/billiard — verdict: REJECT

**What it is.** Celery's multiprocessing fork (Python 2.7 heritage, with Pool improvements). BSD-3-Clause. Latest 4.3.2, 2026-11-02, actively maintained by the Celery team. Pure-Python wheel, no C deps.

**Most valuable for /crawl:** fork support (its Pool uses `fork` on POSIX — children inherit parent memory, so the 870 ms re-import tax disappears) and `maxtasksperchild` recycling.

**Why REJECT:** the API is a Pool/map model, not a futures `submit()` model — /crawl's `WorkerPool.submit()` with per-task deadlines and `asyncio.wrap_future` has no shape to attach to. Its timeout semantics are **cooperative soft timeouts** (`SoftTimeLimitExceeded` raised inside the worker via SIGUSR1); the hard timeout only terminates the worker process, not a process tree — browser grandchildren would survive a hard timeout. It is celery-specific code, and /crawl needs neither.

**Next step if adopted.** None.

**What breaks first.** N/A.

---

## 4. python/cpython `concurrent.futures.ProcessPoolExecutor` — verdict: REJECT

**What it is.** The stdlib executor. PSF license (no dependency to integrate; permissive class). Python 3.13/3.14 verified against `Lib/concurrent/futures/process.py` source:

- **3.13:** `max_tasks_per_child` parameter added (recycling).
- **3.14:** forkserver became the **default** start method on Unix (gh-84559), replacing fork; `terminate_workers()` / `kill_workers()` added (gh-130849); `InterpreterPoolExecutor` added (subinterpreters — irrelevant for a browser pool).
- **No `WorkerContext` class exists in 3.13/3.14** (searched both sources and docs).
- **Timeout kill semantics: NO, still NO.** A timed-out `future.result()` / `map(timeout)` raises `TimeoutError` to the *caller*; the running task keeps executing in the worker. Verified in source: the timeout path only sets an exception on the future, no signal is sent to the running task.

**Why REJECT:** (1) no per-task hard kill at all — the single hardest /crawl requirement; (2) a killed worker poisons the *entire* pool with `BrokenProcessPool` — the opposite of pebble's restart-the-worker-and-keep-going; (3) `max_tasks_per_child` **explicitly requires a non-`fork` start method** (docstring: "Requires a non-'fork' mp_context start method"), so you cannot combine fork (no re-import tax) with recycling in one object; (4) `fork` + asyncio/threads in the parent is the hazard the /crawl README documents. Zero dependencies is the only thing it offers, and it cannot cover the requirements.

**Next step if adopted.** None. (Note: 3.14 making forkserver the PPE default validates /crawl's existing forkserver choice — the ecosystem is moving the same direction.)

**What breaks first.** N/A.

---

## 5. sybrenjansen/mpire (was kaelzhang/mpire) — verdict: REJECT

**What it is.** MPIRE, a map-oriented multiprocessing pool. MIT. Version 2.10.2, **2024-05-07 — 2.5 years stale** (today is 2026-10). Repo moved to `sybrenjansen/mpire`. Linux/macOS/Windows.

**Most valuable for /crawl:** `start_method` control (fork default on Linux — kills the re-import tax), `worker_lifespan` recycling, `keep_alive` for reusing workers across map calls.

**Why REJECT:** (1) API is `map`/`imap_unordered`, not futures `submit` — `/crawl`'s async per-task deadline model has no hook; (2) task timeout escalates: the worker is interrupted, and on exception handling the pool **terminates all workers** — a single row's deadline kills the batch, the opposite of /crawl's per-row `error_result` contract; (3) no asyncio integration (would need `to_thread` bridging); (4) maintenance is stalled (last release May 2024); (5) even with fork it offers nothing over what a reused pebble pool gives.

**Next step if adopted.** None.

**What breaks first.** N/A.

---

## Summary table

| Repo | License | Version / last release | Per-task hard kill | Worker recycle | Crash survival | Fork start (no re-import) | Python 3.14 | Verdict |
|---|---|---|---|---|---|---|---|---|
| pebble (incumbent) | BSD-3 | 5.2.3 | yes, via /crawl `_group_exit` | yes, `max_tasks` | yes, per-task `ProcessExpired` | no (forkserver) | yes | keep |
| deadpool | Apache-2.0 **or** AGPL | 2026.11.4 (2026-12-02) | **yes, native whole-tree SIGKILL** | yes, `max_tasks_per_child` | **yes, pool never breaks** | yes but advised against | yes | **STEAL-CODE** |
| loky | BSD-3 | 3.7.0 (2026-09-29) | **no** (timeout = idle only) | yes | partial (executor flags broken) | fork+exec re-imports | yes | **REJECT, STEAL-IDEA** (reuse singleton) |
| billiard | BSD-3 | 4.3.2 (2026-11-02) | **no** (soft/cooperative; tree not killed) | yes | yes | yes (fork default) | yes | **REJECT** |
| CPython PPE | PSF | 3.13/3.14 | **no, verified absent** | yes (3.13) | no (BrokenProcessPool poisons pool) | yes but **cannot combine with max_tasks_per_child** | yes | **REJECT** |
| mpire | MIT | 2.10.2 (**2024-05-07, stale**) | pool-wide terminate on timeout | yes | partial | yes (fork default) | yes | **REJECT** |

## Is a pool replacement the right fix for the per-child re-import cost, or is pool REUSE of pebble the smaller move?

**Pool REUSE of pebble is the smaller, correct move.**

The re-import tax was **per child per pool lifetime**: each forkserver child re-imports `crawl.pipeline` (~870 ms), and short batches dominate because each `crawl_many` builds a *new* `WorkerPool`, whose children are fresh. The fix is to keep **one** pebble `WorkerPool` alive across `crawl_many` calls (module-level lazy singleton, sized on first use, shut down on idle/exit). Pebble's `ProcessPool` already reuses workers across `schedule()` calls within its lifetime and enforces `max_tasks` recycling on top — so the ~870 ms × worker-count tax is paid **once per pool**, not once per batch. Same effect as loky's reusable executor, without changing the dependency.

Why not replace with a fork-based pool instead? Because the two candidates that actually have fork support (billiard, mpire, and CPython-with-explicit-fork) either match /crawl's API shape poorly (map-only pools) or lose the exact trio pebble provides: per-task hard kill with whole-process-group destruction (the `_group_exit` browser-holder contract), per-task crash detection without pool poisoning, and recycling. Deadpool is the only one that matches all three natively (and is the STEAL-CODE candidate), but it keeps forkserver by default, so it does not fix the per-child re-import cost, and switching it to fork reintroduces the multithread-asyncio hazard the README documents. The stdlib additionally cannot combine fork with `max_tasks_per_child` at all.

**What breaks first in the reuse move** (the concrete next step): the `WorkerPool(deadline=...)` pool-level deadline becomes per-call in a reused pool — pass per-task `timeout=r.deadline_s` (already the case at `api.py:155`); `worker_mode="fresh"` (`max_tasks=1` per batch) must either restart the pool or be reconciled with persistent reuse; long-idle browsers between batches need the existing `atexit`/sweep cleanup; and unit tests that assume a fresh pool per `crawl_many` call.

Deliberately not taken from anywhere: deadpool's `setproctitle` dependency and never-breaks-invariant (port the kill-wholetree semantics only), loky's cloudpickle pickler, billiard's Python-2-era Pool, CPython's zero-dependency promise, mpire's fork default.

---

*Skipped/not verified: actually running any of the five libraries (probes kept to source/API/license reading as scoped); billiard's Windows kill-processtree path (Linux-only repo); loky's joblib-level Parallel timeout semantics (out of /crawl's shape).*
