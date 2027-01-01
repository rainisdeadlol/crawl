"""One browser launcher: a single browser process group, contexts for pages."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from importlib import import_module, util
from pathlib import Path
from typing import Any, Literal, TypeVar

from crawl import appconfig, net
from crawl._internal.request_shape import BROWSER_UA
from crawl.ports import PortError

Engine = Literal["playwright", "patchright", "headless-shell", "clearcote"]
# patchright, not headless-shell: the full browser build has three fewer
# detection tells (plugins, window.chrome, Notification permission); it costs
# ~0.9s more per launch (1.9s vs 1.0s, measured 2026-12-09). The old default
# won the paired 15-URL gate on speed with zero extracted-content diffs.
_DEFAULT_ENGINE: Engine = "patchright"
_R = TypeVar("_R")

# Chrome131/Linux so the render lane stops advertising HeadlessChrome. UA-CH
# brands only follow userAgentMetadata: a bare UA override leaves sec-ch-ua
# claiming HeadlessChrome (measured). Fresh dict per call: the runtime bans
# shared mutable module state.
def _ua_metadata() -> dict[str, Any]:
    return {
        "brands": [
            {"brand": "Not:A-Brand", "version": "8"},
            {"brand": "Chromium", "version": "131"},
            {"brand": "Google Chrome", "version": "131"},
        ],
        "fullVersionList": [
            {"brand": "Not:A-Brand", "version": "8"},
            {"brand": "Chromium", "version": "131.0.6778.86"},
            {"brand": "Google Chrome", "version": "131.0.6778.86"},
        ],
        "fullVersion": "131.0.6778.86",
        "platform": "Linux",
        "platformVersion": "6.8.0",
        "architecture": "x86",
        "model": "",
        "mobile": False,
        "bitness": "64",
        "wow64": False,
    }


# Runs before every page script. The two tells a local detector still saw on
# the stealth engine: no window chrome (outer size == inner size) and a
# software WebGL renderer. The values describe a plausible Linux desktop, not
# this box; a wrong-looking spoof is itself a tell, so they stay boring.
_STEALTH_JS = """
(() => {
  const define = (name, value) => {
    try { Object.defineProperty(window, name, {get: () => value, configurable: true}); } catch (e) {}
  };
  define("outerWidth", window.innerWidth);
  define("outerHeight", window.innerHeight + 85);
  const patch = (proto) => {
    if (!proto) return;
    const original = proto.getParameter;
    proto.getParameter = function (param) {
      if (param === 37445) return "Intel Inc.";
      if (param === 37446) return "ANGLE (Intel, Mesa Intel(R) UHD Graphics 620 (KBL GT2), OpenGL 4.6)";
      return original.apply(this, arguments);
    };
  };
  patch(window.WebGLRenderingContext && WebGLRenderingContext.prototype);
  patch(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype);
})();
"""


def _driver_module(engine: Engine) -> str:
    # headless-shell and clearcote ship their own binaries but drive the same
    # patchright CDP client (the engine-gauntlet protocol).
    return "patchright" if engine in ("headless-shell", "clearcote") else engine


class BrowserError(PortError):
    """The browser process or its DevTools endpoint is unusable."""


def _install_hint(engine: Engine) -> str:
    if engine == "clearcote":
        return (
            "clearcote chromium is not installed; extract its release tarball to "
            "~/.local/share/crawl/clearcote (see README, Install)"
        )
    return (
        f"{engine} chromium is not installed; "
        f"run `{_driver_module(engine)} install chromium`"
    )


def chromium_path(engine: Engine) -> str | None:
    """Path to the engine's chromium build, or None when it is not installed."""
    if engine == "clearcote":
        candidate = Path.home() / ".local" / "share" / "crawl" / "clearcote" / "chrome"
        return str(candidate) if candidate.is_file() else None
    spec = util.find_spec(_driver_module(engine))
    if spec is None or spec.origin is None:
        return None
    browsers_json = Path(spec.origin).parent / "driver" / "package" / "browsers.json"
    browsers = json.loads(browsers_json.read_text())
    root = Path(
        os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
        or Path.home() / ".cache" / "ms-playwright"
    )
    if engine == "headless-shell":
        # Playwright's old-headless build lives in its own cache target.
        revision = next(
            b["revision"]
            for b in browsers["browsers"]
            if b["name"] == "chromium-headless-shell"
        )
        candidate = (
            root
            / f"chromium_headless_shell-{revision}"
            / "chrome-headless-shell-linux64"
            / "chrome-headless-shell"
        )
        return str(candidate) if candidate.is_file() else None
    revision = next(b["revision"] for b in browsers["browsers"] if b["name"] == "chromium")
    for folder in ("chrome-linux64", "chrome-linux"):
        candidate = root / f"chromium-{revision}" / folder / "chrome"
        if candidate.is_file():
            return str(candidate)
    return None


def kill_group(pid: int) -> None:
    """SIGKILL the whole session, not just the leader: every child inherits the
    group, so one call cannot orphan a renderer or helper.
    Same primitive as resources._kill_group; import-linter forbids adapters
    importing the resources layer, so the 5-line primitive is repeated here."""
    try:
        os.killpg(os.getpgid(pid), signal.SIGKILL)
    except OSError:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


# Chrome runs in its own session, so a killed worker's process group misses it.
# PR_SET_PDEATHSIG closes the gap: the kernel SIGKILLs chrome when the process
# that spawned it dies. The bootstrap execs chrome in the same pid, so the
# DevTools handshake and kill_group still see one browser process.
_PDEATHSIG_BOOTSTRAP = (
    "import ctypes, os, signal, sys\n"
    "libc = ctypes.CDLL(None, use_errno=True)\n"
    "if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0: os._exit(1)\n"
    "if os.getppid() != int(sys.argv[1]): os._exit(1)\n"
    "os.execv(sys.argv[2], sys.argv[2:])\n"
)


class BrowserLauncher:
    """Owns one browser process group. Pages live in contexts, never processes.

    The async API is loop-pinned: start(), new_context() and close() must be
    awaited on the same event loop that started playwright. The crawl drives
    everything from one loop per request; a test that starts in one loop and
    closes in another hangs on playwright's internal dispatcher.
    """

    def __init__(self, engine: Engine = _DEFAULT_ENGINE, *, headless: bool = True) -> None:
        self.engine: Engine = engine
        self.headless = headless
        self._process: subprocess.Popen | None = None
        self._playwright: Any = None
        self._browser: Any = None
        self._profile: Path | None = None

    @property
    def pid(self) -> int:
        if self._process is None:
            raise RuntimeError("launcher is not started")
        return self._process.pid

    @property
    def alive(self) -> bool:
        """The owned chromium still runs: False = crashed/killed/discarded."""
        return self._process is not None and self._process.poll() is None

    async def start(self) -> None:
        if self._process is not None:
            return
        if self.engine == "headless-shell" and not self.headless:
            raise BrowserError("headless-shell is a headless-only binary")
        executable = chromium_path(self.engine)
        if executable is None:
            raise BrowserError(_install_hint(self.engine))
        self._profile = Path(tempfile.mkdtemp(prefix=f"crawl-browser-{os.getpid()}-"))
        args = [executable]
        # chrome-headless-shell is the old-headless mode baked in: the gauntlet
        # protocol launches it without --headless.
        if self.headless and self.engine != "headless-shell":
            args.append("--headless")
        # Sandbox is ON for production pages. Tests that lack userns opt in
        # explicitly with CRAWL_BROWSER_NO_SANDBOX=1.
        if not appconfig.merged_value("browser.sandbox", True):
            # sandbox escape: CRAWL_BROWSER_NO_SANDBOX or [browser] sandbox=false
            args.append("--no-sandbox")
        args += [
            "--disable-gpu",
            "--disable-background-networking",
            "--disable-component-update",
            "--no-first-run",
            "--no-default-browser-check",
            # Without this, navigator.webdriver stays true and the page is
            # detectable as automated.
            "--disable-blink-features=AutomationControlled",
            "--remote-debugging-port=0",
            f"--user-data-dir={self._profile}",
            "about:blank",
        ]
        # start_new_session gives chrome its own group, so kill_group owns every
        # process it spawns; PDEATHSIG covers the case where nobody is left to
        # call it because this worker is SIGKILLed on deadline.
        self._process = subprocess.Popen(
            [sys.executable, "-c", _PDEATHSIG_BOOTSTRAP, str(os.getpid()), *args],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        endpoint = ""
        try:
            endpoint = self._endpoint()
            async_api = import_module(f"{_driver_module(self.engine)}.async_api")
            self._playwright = await async_api.async_playwright().start()
            self._browser = await self._playwright.chromium.connect_over_cdp(endpoint)
        except Exception as exc:
            await self.close()
            if isinstance(exc, BrowserError):
                raise
            if isinstance(exc, ModuleNotFoundError):
                raise BrowserError(
                    f"{self.engine} driver (patchright) is not installed; browser "
                    "rendering is an optional extra: pip install \"slash-crawl[render]\", "
                    "then run `patchright install chromium`"
                ) from exc
            raise BrowserError(f"{self.engine} could not connect to {endpoint}: {exc}") from exc

    async def new_context(self, **kwargs: Any):
        if self._browser is None:
            raise BrowserError("launcher is not started")
        return await self._browser.new_context(**kwargs)

    async def close(self) -> None:
        """Graceful teardown. Cleanup must not mask the crawl's own error."""
        if self._browser is not None:
            for context in list(self._browser.contexts):
                try:
                    await context.close()
                except Exception:
                    pass
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None
        self._discard_process()

    def kill(self) -> None:
        """Abrupt teardown for the timeout path: one killpg, no graceful step
        that a SIGKILL of the parent would have skipped anyway."""
        self._discard_process()

    def _discard_process(self) -> None:
        if self._process is not None:
            process, self._process = self._process, None
            kill_group(process.pid)
            # Reap the profile BEFORE waiting on the process: a SIGKILL from
            # the pool's stop grace can cut this teardown at any point, and a
            # dead worker cannot rmtree. Dying chromium holds only fds into
            # the removed dir, which the kernel reclaims.
            if self._profile is not None:
                shutil.rmtree(self._profile, ignore_errors=True)
                self._profile = None
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        if self._profile is not None:
            shutil.rmtree(self._profile, ignore_errors=True)
            self._profile = None

    def _endpoint(self) -> str:
        if self._process is None or self._profile is None:
            raise RuntimeError("launcher is not started")
        port_file = self._profile / "DevToolsActivePort"
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            returncode = self._process.poll()
            if returncode is not None:
                raise BrowserError(
                    f"{self.engine} chromium exited with code {returncode} "
                    "before DevTools was ready"
                )
            try:
                port = port_file.read_text().splitlines()[0]
            except (OSError, IndexError):
                time.sleep(0.05)
                continue
            return f"http://127.0.0.1:{port}"
        raise BrowserError(f"{self.engine} chromium never opened DevTools")


class BrowserHolder:
    """One launcher per pool worker, reused across that worker's crawls.

    Playwright's async API is loop-pinned (see BrowserLauncher), so the
    holder also owns the event loop the launcher lives on: every crawl it
    serves runs on that loop. The pool initializer creates it inside the
    worker; ``close()`` runs the graceful teardown when the worker retires.
    """

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._launcher: BrowserLauncher | None = None

    def run(self, coro: Awaitable[_R]) -> _R:
        """Run a crawl on the holder's loop, creating it on first use."""
        if self._loop is None:
            self._loop = asyncio.new_event_loop()
        return self._loop.run_until_complete(coro)

    async def get(self, engine: Engine = _DEFAULT_ENGINE) -> BrowserLauncher:
        """The worker's started launcher, launching it lazily on first render.

        A launcher whose chromium died (crash, external kill) is discarded and
        relaunched: the next crawl must never receive a dead handle.
        """
        if self._launcher is not None and not self._launcher.alive:
            dead, self._launcher = self._launcher, None
            try:
                await dead.close()
            except Exception:  # noqa: BLE001 - a dead launcher only needs reaping
                dead.kill()
        if self._launcher is None:
            launcher = BrowserLauncher(engine)
            await launcher.start()
            self._launcher = launcher
        return self._launcher

    def abort(self) -> None:
        """Signal-handler retire: sync, loop-state independent, no leak.

        A SIGTERM can land while the worker's loop is still serving the last
        crawl, where the graceful close must no-op. The abrupt primitive
        needs no loop and reaps both the process group and the temp profile.
        """
        launcher, self._launcher = self._launcher, None
        if launcher is not None:
            launcher.kill()

    def close(self) -> None:
        """Graceful retire: close the cached launcher on its own loop.

        A no-op while the loop is serving a crawl, so a signal-driven retire
        cannot re-enter a running loop; the abrupt path then leans on
        PDEATHSIG. Idempotent: a closed holder stays closed.
        """
        if self._loop is None or self._loop.is_running():
            return
        loop, self._loop = self._loop, None
        launcher, self._launcher = self._launcher, None
        if launcher is not None:
            try:
                loop.run_until_complete(launcher.close())
            except BaseException:
                # A wedged graceful stop must not strand the profile dir:
                # the abrupt primitive needs no loop and still reaps both
                # the process group and the temp profile.
                launcher.kill()
        loop.run_until_complete(loop.shutdown_default_executor())
        loop.close()


# Settle after DOMContentLoaded: wait for the DOM to go quiet, capped at the
# same budget the fixed wait spent unconditionally. A busy page pays the cap;
# a page that stops mutating early returns early. Cap/ticks come from the
# measured probe (Task 2 of the crawl speed plan).
_SETTLE_CAP_MS = 300
_SETTLE_TICKS = 2
_SETTLE_JS = """([capMs, ticks]) => new Promise(resolve => {
  let quiet = 0;
  let done = false;
  const observer = new MutationObserver(() => { quiet = 0; });
  observer.observe(document, {subtree: true, childList: true, attributes: true, characterData: true});
  const cap = setTimeout(() => finish(), capMs);
  const tick = setInterval(() => {
    quiet += 1;
    if (quiet >= ticks) finish();
  }, 100);
  function finish() {
    if (done) return;
    done = true;
    clearInterval(tick);
    clearTimeout(cap);
    observer.disconnect();
    resolve();
  }
})"""


async def render_html(
    url: str,
    *,
    deadline_s: float = 15.0,
    engine: Engine = _DEFAULT_ENGINE,
    pid_sink: Callable[[int], None] | None = None,
    allow_local_fixture: bool = False,
    launcher: BrowserLauncher | None = None,
) -> str:
    """One bounded browser render for JS-shell pages; returns the rendered HTML.

    Uses the async Playwright API so it stays inside the crawl's event loop;
    the synchronous API fails with "could not connect to the CDP port" here.

    Pass ``launcher`` to reuse a started browser (the holder owns it, so this
    call neither starts nor closes it and reports no pid for it). The default
    keeps the original per-render launcher, closed by this call.
    """
    if not allow_local_fixture and not net.is_public_url(url):
        raise PortError(f"refusing private target for browser render: {url}")
    own = launcher is None
    if own:
        launcher = BrowserLauncher(engine)
    try:
        if own:
            await launcher.start()
            if pid_sink is not None:
                pid_sink(launcher.pid)
        context = await launcher.new_context()
        try:
            # Before any page script runs, close the remaining detector tells.
            await context.add_init_script(_STEALTH_JS)

            # The render exists for the DOM, not the pixels: media requests
            # cost bandwidth and settle time and change no extracted field.
            async def _route(route):
                if route.request.resource_type in {"image", "media", "font"}:
                    await route.abort()
                else:
                    await route.continue_()

            await context.route("**/*", _route)
            page = await context.new_page()
            # UA-CH brands only follow userAgentMetadata; set it per page,
            # since new_context(user_agent=...) was measured to contradict.
            cdp = await context.new_cdp_session(page)
            await cdp.send(
                "Network.setUserAgentOverride",
                {
                    "userAgent": BROWSER_UA,
                    "acceptLanguage": "en-US,en",
                    "platform": "Linux x86_64",
                    "userAgentMetadata": _ua_metadata(),
                },
            )
            # The default is the bounded settle below: networkidle can hang on
            # pages with long-polling or beacons. CRAWL_RENDER_WAIT=networkidle
            # opts into the browser's own idle detection (still bounded by the
            # deadline timeout).
            wait_until = "networkidle" if str(appconfig.value("CRAWL_RENDER_WAIT", "")) == "networkidle" else "domcontentloaded"
            await page.goto(url, timeout=deadline_s * 1000, wait_until=wait_until)
            await page.evaluate(_SETTLE_JS, [_SETTLE_CAP_MS, _SETTLE_TICKS])
            return str(await page.content())
        finally:
            await context.close()
    finally:
        if own:
            await launcher.close()
