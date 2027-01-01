"""Optional FlareSolverr adapter, a FREE self-hosted challenge solver.

FlareSolverr is free (not a paid CAPTCHA solver) and optional: the normal fetch
runs first, and this port is only called when ``is_challenge(body)`` says the
origin served an anti-bot interstitial. Any failure here must leave the
caller's original result untouched, so ``fetch`` raises ``PortError`` and the
caller falls back.

Start the service once with Docker:

    docker run -d -p 8191:8191 ghcr.io/flaresolverr/flaresolverr:latest
"""

from __future__ import annotations

import asyncio
import json
import urllib.request
from functools import lru_cache

from crawl import appconfig
from crawl.ports import FetchPort, FetchRecord, PortError

ENDPOINT_ENV = "CRAWL_FLARESOLVERR_URL"
DEFAULT_ENDPOINT = "http://127.0.0.1:8191"

_CHALLENGE_MARKERS = (
    "cf-chl",
    "challenge-platform",
    "just a moment",
    "cf-browser-verification",
    "attention required",
    "checking your browser",
    # Small anti-bot interstitials seen on the live TRACE v6 corpus. Require
    # two markers below, so a real article quoting one phrase stays content.
    "javascript is disabled",
    "enable javascript and then reload",
    "please enable javascript",
    "triggerinterstitialchallenge",
    "request could not be satisfied",
    "request has been flagged as potentially automated",
    "verify you are not a robot",
    "making sure you're not a bot",
    # Cloudflare's managed-challenge copy, captured 2026-12-28 off the TRACE
    # v6 dec-18 sample: 23 rows shipped this 200-carried interstitial as
    # successful content because none of the markers above matched it.
    "performing security verification",
    "protect against malicious bots",
    # The Anubis challenge names its own infrastructure; a captured body
    # (crawl/fixtures/anubis_challenge.html) carries both.
    "within.website",
    "anubis",
    "403 error",
    "access denied",
    # Vendor block-page strings (trawl's soft-block catalog). Specific vendor
    # tokens unlikely in prose, and still subject to the two-marker rule.
    "akam_blocked",
    "pardon our interruption",
    "dd-captcha",
    "px-captcha",
    "/recaptcha/api.js",
    # The WAF script bundle names these routes; the function name alone can be
    # shipped on a healthy page, so require a route marker as corroboration.
    "_sec/verify",
    "verify?provider=interstitial",
)

# Interstitials are small; never scan a large article body for markers.
_CHALLENGE_MAX_BYTES = 512_000


def is_challenge(body: bytes) -> bool:
    """Detect a Cloudflare/anti-bot interstitial.

    Documented shortcut: string markers only, and only on small bodies, since
    interstitials are small and a large article page is never a challenge. A bare
    403/503 is not enough; misses rebranded challenges, upgrade when a real
    interstitial sample comes back False.
    """
    return _is_challenge_uncached(body)


@lru_cache(maxsize=8)
def _is_challenge_uncached(body: bytes) -> bool:
    # the recovery ladder calls is_challenge up to 12x per record on the SAME
    # body (measured 13.4 ms/record re-decoding + re-lowering 141 KB each
    # time); the function is pure, so a small memo collapses that to one
    # decode. Bounded at 8 entries so big bodies are not retained forever.
    if len(body) > _CHALLENGE_MAX_BYTES:
        return False
    text = body.decode("utf-8", "ignore").lower()
    # One marker appears in ordinary articles ("just a moment"); requiring two
    # different interstitial markers avoids swapping a live page for an archive.
    return sum(marker in text for marker in _CHALLENGE_MARKERS) >= 2


class FlareSolverrPort(FetchPort):
    """Best-effort ``request.get`` against a local FlareSolverr endpoint."""

    def __init__(self, endpoint: str | None = None, timeout: float = 60.0) -> None:
        # An explicit endpoint wins, then the config layer (env > file), then localhost.
        self.endpoint = (
            endpoint
            or str(appconfig.value(ENDPOINT_ENV, DEFAULT_ENDPOINT)).strip()
            or DEFAULT_ENDPOINT
        )
        self.timeout = timeout

    async def fetch(self, url: str) -> FetchRecord:
        return await asyncio.to_thread(self._fetch_blocking, url)

    def _fetch_blocking(self, url: str) -> FetchRecord:
        payload = json.dumps(
            {"cmd": "request.get", "url": url, "maxTimeout": int(self.timeout * 1000)}
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.endpoint.rstrip('/')}/v1",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except OSError as exc:
            raise PortError(f"FlareSolverr unreachable at {self.endpoint}: {exc}") from exc
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("status") != "ok":
                raise PortError(f"FlareSolverr failed for {url}: {data!r}")
            solution = data["solution"]
            return FetchRecord(
                url=url,
                status=int(solution["status"]),
                body=str(solution["response"]).encode("utf-8"),
                final_url=str(solution["url"]),
            )
        except PortError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise PortError(f"bad FlareSolverr response for {url}: {exc}") from exc
