"""Opt-in render through the user's already-running Chromium browser via raw CDP.

Set ``CRAWL_DESKTOP_CDP=<port>`` to a browser started with
``--remote-debugging-port=<port>``. A failure is always a ``PortError`` (never
a hang), so the caller keeps its static extraction.

Why raw CDP and not the driver: patchright/playwright ``connect_over_cdp``
times out against a real desktop browser (measured against Vivaldi 156).
Measured limits of this browser over CDP: per-tab websockets opened through
``/json/new`` time out on connect, and commands on flattened attached sessions
get no response. What does work is the existing page target's websocket with
plain ``Page.navigate`` + ``Runtime.evaluate``, so this lane drives one
existing tab and navigates it back afterwards (best effort). That is
intrusive by nature; it is why the lane is opt-in and desktop-only.
``curl_cffi`` is already a dependency, so this adds no ws library.
"""
from __future__ import annotations

import asyncio
import json
import urllib.request
import warnings

from curl_cffi.requests import AsyncSession

from crawl import appconfig
from crawl.ports import PortError


def desktop_cdp_port() -> int | None:
    """The configured desktop CDP port, or None when the lane is off."""
    raw = str(appconfig.value("CRAWL_DESKTOP_CDP", "")).strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _endpoint(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def _page_ws(port: int) -> str:
    req = urllib.request.Request(_endpoint(port) + "/json")
    with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 - localhost only
        targets = json.loads(resp.read().decode("utf-8", "replace"))
    pages = [t for t in (targets if isinstance(targets, list) else [])
             if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
    # a blank/dead tab's websocket accepts the handshake but never answers;
    # prefer a live http(s) target (measured: blank tabs time out)
    for target in pages:
        if str(target.get("url") or "").startswith(("http://", "https://")):
            return str(target["webSocketDebuggerUrl"])
    if pages:
        return str(pages[0]["webSocketDebuggerUrl"])
    raise PortError("desktop CDP: no page target")


class _Session:
    """Minimal id-multiplexed CDP client over one page websocket."""

    def __init__(self, ws, call_timeout: float):
        self.ws = ws
        self.next_id = 0
        self.timeout = call_timeout

    async def call(self, method: str, **params) -> dict:
        self.next_id += 1
        msg_id = self.next_id
        await self.ws.send_str(json.dumps({"id": msg_id, "method": method, "params": params}))
        async with asyncio.timeout(self.timeout):
            while True:
                raw, _ = await self.ws.recv()
                msg = json.loads(raw)
                if msg.get("id") == msg_id:
                    if "error" in msg:
                        raise PortError(f"desktop CDP {method}: {msg['error']}")
                    return msg.get("result") or {}

    async def evaluate(self, expression: str) -> object:
        res = await self.call("Runtime.evaluate", expression=expression, returnByValue=True)
        return (res.get("result") or {}).get("value")


async def _read_page(session: _Session, wait_s: float) -> str:
    """Poll readyState, then return the rendered HTML."""
    waited = 0.0
    while True:
        if await session.evaluate("document.readyState") == "complete" or waited >= wait_s:
            break
        await asyncio.sleep(0.5)
        waited += 0.5
    return str(await session.evaluate("document.documentElement.outerHTML") or "")


async def render_html_desktop(url: str, *, port: int, deadline_s: float = 15.0) -> str:
    """One bounded render through the running desktop browser."""
    try:
        async with asyncio.timeout(deadline_s):
            ws_url = await asyncio.to_thread(_page_ws, port)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                async with AsyncSession() as http:
                    async with http.ws_connect(ws_url) as ws:
                        session = _Session(ws, call_timeout=max(1.0, deadline_s - 2.0))
                        original = str(await session.evaluate("location.href") or "")
                        try:
                            await session.call("Page.navigate", url=url)
                            return await _read_page(session, max(1.0, deadline_s - 5.0))
                        finally:
                            if original.startswith(("http://", "https://")):
                                try:
                                    await session.call("Page.navigate", url=original)
                                except PortError:
                                    pass  # restoring the tab is best effort
    except PortError:
        raise
    except Exception as exc:  # noqa: BLE001 - a lane failure keeps the static result
        raise PortError(f"desktop CDP render failed for {url}: {type(exc).__name__}: {exc}") from exc
