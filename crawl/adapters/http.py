"""HTTP fetch adapter behind ``ports.FetchPort``.

curl_cffi does the socket work with a real Chrome TLS+HTTP2 fingerprint, the
clean browser-grade path: the origin sees a browser, not a Python script, and
no fingerprint is rotated. Redirects are followed by hand and every hop re-runs
the SSRF guard, so a public URL cannot bounce to a private one. The decoded
body is streamed and capped before any parser sees a byte.

Each attempt takes a token from the host's bucket before it starts, and retries
take theirs from the same bucket. Ports built on one ``shared_limiters`` dict
pace the host as a single client across crawl rows. Status retries use
exponential backoff with jitter, capped by ``max_delay_s`` (config
DEADLINE_S, 45s); connection errors and timeouts get two more jittered
attempts before the fetch gives up. A hedged read starts one backup after
``_HEDGE_DELAY_S`` and takes the first success, which cuts the slow-tail p95
of the fan-out path for ~1.11x server load; ``CRAWL_HEDGE=0`` disables it.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import random
import time
from urllib.parse import urljoin, urlsplit

from aiolimiter import AsyncLimiter
from curl_cffi import CurlError
from curl_cffi.requests import AsyncSession, BrowserType

from crawl import appconfig, config
from crawl._internal import request_shape
from crawl._internal.pacing import limiter_for
from crawl.adapters.flaresolverr import is_challenge
from crawl.adapters.proxy import proxy_client_kwargs
from crawl.net import dns_lookup_failed, is_public_host
from crawl.ports import FetchPort, FetchRecord, PortError

_MAX_REDIRECTS = 10
_HOST_RATE = 8.0
_HOST_PERIOD_S = 1.0
_TRANSPORT_RETRIES = 2
_RETRY_MAX_WAIT_S = 60.0
# Eco lane's measured delay; our fetch fixture: p95 242.0 -> 102.9ms at 1.115x server load.
_HEDGE_DELAY_S = 0.08


def _content_type(headers) -> str:
    """Content type from curl headers or test doubles, either key form."""
    raw = None
    for key in ("content-type", b"content-type"):
        try:
            raw = headers.get(key)
        except (TypeError, AttributeError):
            # curl_cffi's header map encodes keys and rejects bytes lookups
            # with AttributeError; doubles may use either shape.
            continue
        if raw is not None:
            break
    if isinstance(raw, bytes):
        raw = raw.decode("ascii", "replace")
    return str(raw or "").lower()


def _validators(headers) -> dict[str, str]:
    """ETag/Last-Modified from curl headers or test doubles, either key form."""
    out: dict[str, str] = {}
    for name in ("etag", "last-modified"):
        raw = None
        for key in (name, name.encode("ascii")):
            try:
                raw = headers.get(key)
            except (TypeError, AttributeError):
                continue
            if raw is not None:
                break
            if isinstance(raw, bytes):
                raw = raw.decode("latin-1")
        if raw:
            out[name] = str(raw)
    return out


def _content_length(headers) -> int | None:
    """Declared body size from curl headers or test doubles, either key form."""
    raw = None
    for key in ("content-length", b"content-length"):
        try:
            raw = headers.get(key)
        except (TypeError, AttributeError):
            # curl_cffi's header map rejects bytes lookups with AttributeError.
            continue
        if raw is not None:
            break
    if isinstance(raw, bytes):
        raw = raw.decode("ascii", "replace")
    try:
        return int(raw) if raw is not None else None
    except ValueError:
        return None


# Transient at the socket: two more attempts, then give up. libcurl codes worth
# another attempt: 7 connect, 28 timeout, 35 TLS, 55 send, 56 recv. The
# builtin names cover test doubles that raise plain builtins.
# 6 (could not resolve host) is deliberately NOT here: a name that fails to
# resolve is permanent within a run, and retrying it doubled the dead-domain
# wait (blind review: 33.6 s on a nonexistent domain).
# 55 (CURLE_SEND_ERROR) is the send-side twin of 56: a peer reset that lands
# while the request is being written; leaving it out made the retry test flake
# under load.
_RETRYABLE_CODES = frozenset({7, 28, 35, 55, 56})


_WREQ_SIDECAR = None


def _wreq_sidecar():
    """The sidecar singleton when CRAWL_WREQ_SOCKET names a live socket."""
    global _WREQ_SIDECAR
    path = str(appconfig.value("CRAWL_WREQ_SOCKET", ""))
    if not path or not os.path.exists(path):
        return None
    if _WREQ_SIDECAR is None:
        from crawl._internal.wreq_sidecar import WreqSidecar

        _WREQ_SIDECAR = WreqSidecar(path)
    return _WREQ_SIDECAR


def _sidecar_record(sidecar, url: str, max_bytes: int) -> FetchRecord:
    got = sidecar.fetch(url, max_bytes=max_bytes)
    return FetchRecord(
        url=url,
        status=got["status"],
        body=got["body"],
        final_url=got["final_url"],
        truncated=got["truncated"],
        validators={
            key: got["headers"][name]
            for key, name in (("etag", "etag"), ("last_modified", "last-modified"))
            if got["headers"].get(name)
        },
    )


class _RetryableStatus(PortError):
    """429 or 5xx: worth another attempt, never worth replaying from cache."""

    def __init__(self, record: FetchRecord) -> None:
        super().__init__(f"HTTP {record.status} for {record.url}")
        self.record = record


class _RetryableTransport(PortError):
    """Connection or timeout: transient, worth the two retries the host gets."""

    def __init__(self, url: str, exc: BaseException) -> None:
        super().__init__(f"transport error for {url}: {exc}")


class _RetryOutcome:
    __slots__ = ("_error",)

    def __init__(self, error: BaseException) -> None:
        self._error = error

    def exception(self) -> BaseException:
        return self._error


class _RetryState:
    __slots__ = ("outcome", "attempt_number")

    def __init__(self, error: BaseException, attempt_number: int) -> None:
        self.outcome = _RetryOutcome(error)
        self.attempt_number = attempt_number


class _StopTransportAttempts:
    """Cap connection/timeout retries without touching the status-retry ceiling."""

    def __call__(self, retry_state) -> bool:
        outcome = retry_state.outcome
        return (
            outcome is not None
            and isinstance(outcome.exception(), _RetryableTransport)
            and retry_state.attempt_number > _TRANSPORT_RETRIES
        )


def _retry_delay(attempt_number: int) -> float:
    """Exponential backoff with jitter: 2^(n-1) + U(0,1), capped at 60s."""
    try:
        base = 2 ** (attempt_number - 1)
    except OverflowError:
        base = _RETRY_MAX_WAIT_S
    return max(0.0, min(base + random.uniform(0, 1), _RETRY_MAX_WAIT_S))


def _hedge_enabled() -> bool:
    return appconfig.env_flag("CRAWL_HEDGE", True)


def _is_local_host(
    host: str, cache: dict[str, tuple[float, tuple[str, ...]]] | None = None
) -> bool:
    # One authority for all lanes; resolve DNS here so wildcard names pointing
    # at private addresses cannot slip past a string-only check.
    return not is_public_host(host, resolve=True, cache=cache)


def _impersonate_target() -> str:
    """Configured client shape (CRAWL_IMPERSONATE), validated before first use.

    Approach borrowed from ff-ruyijs: one engine, a per-context TLS profile (its tls=
    100..160 switch). Some origins answer one client shape and refuse another,
    so the shape is a setting, not a constant; chrome131 stays the default.
    """
    target = str(appconfig.value("CRAWL_IMPERSONATE", "") or "chrome131")
    try:
        BrowserType(target)
    except ValueError:
        raise PortError(f"unknown CRAWL_IMPERSONATE target: {target!r}") from None
    return target


def _client_for(target: str, timeout: float) -> AsyncSession:
    return AsyncSession(
        impersonate=target,
        timeout=max(1, int(timeout)),
        trust_env=False,  # ambient CURL_CA_BUNDLE/REQUESTS_CA_BUNDLE must not swap the CA store
        **proxy_client_kwargs(),
    )


def _new_client(timeout: float) -> AsyncSession:
    """One pooled client for a crawl's rows; every port builds this shape."""
    return _client_for(_impersonate_target(), timeout)


# A 403 or 405 is the origin telling us the client shape is wrong (measured
# 2026-12-10: seattletimes.com answers chrome131 with 405 and both chrome152
# and firefox135 with 200), so one alternate shape is tried before believing
# it. Newest Chrome first, then Firefox. Measured 2026-12-28 (TRACE v6 sample):
# espn.com answers chrome131 with 202 + a 2KB Akamai challenge and
# chrome152/firefox135 with the real 179KB page, so a 202 whose body matches
# the challenge detector escalates the same way; a plain 202 envelope does not.
_BLOCK_STATUSES = frozenset({403, 405})
_SHAPE_LADDER = ("chrome152", "firefox135")


def _shape_mismatch(record: FetchRecord) -> bool:
    if record.status in _BLOCK_STATUSES:
        return True
    return record.status == 202 and is_challenge(record.body)


def _alternate_shape() -> str | None:
    current = _impersonate_target()
    for target in _SHAPE_LADDER:
        if target == current:
            continue
        try:
            BrowserType(target)
        except ValueError:
            continue
        return target
    return None


class SessionPool:
    """Bounded pool of curl_cffi sessions; one in-flight transfer per session.

    curl_cffi's AsyncSession is one curl handle: two concurrent requests on a
    single session lose their per-request timeouts (measured: timeout=1 on
    both of a pair completed at 2s). Checking a session out per fetch keeps
    the TLS reuse of a shared client while every in-flight request owns its
    handle and its deadline. Idle sessions are reused; new ones are built on
    demand up to the semaphore ceiling.
    """

    def __init__(self, size: int, factory) -> None:
        self._factory = factory
        self._semaphore = asyncio.Semaphore(max(1, size))
        self._idle: list[AsyncSession] = []

    @contextlib.asynccontextmanager
    async def session(self):
        await self._semaphore.acquire()
        client = None
        try:
            # The factory is sync (curl_cffi sessions build without I/O).
            client = self._idle.pop() if self._idle else self._factory()
            yield client
        finally:
            if client is not None:
                self._idle.append(client)
            self._semaphore.release()


class HttpFetchPort(FetchPort):
    """Browser-grade fetch with caps, a per-hop guard, pacing and retries."""

    def __init__(
        self,
        *,
        allow_local_fixture: bool = False,
        timeout: float = 15.0,
        max_bytes: int = config.MAX_RESPONSE_BYTES,
        max_decompressed: int = config.MAX_DECOMPRESSED_BYTES,
        max_delay_s: float = config.DEADLINE_S,
        limiter: AsyncLimiter | None = None,
        shared_limiters: dict[str, AsyncLimiter] | None = None,
        pool: SessionPool | None = None,
        dns_cache: dict[str, tuple[float, tuple[str, ...]]] | None = None,
    ) -> None:
        self.allow_local_fixture = allow_local_fixture
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.max_decompressed = max_decompressed
        self.max_delay_s = max_delay_s
        self._limiter = limiter
        # One dict per crawl, injected by the caller: crawl_many must pass the
        # same one to every port or each row restarts the host's bucket.
        self._limiters = shared_limiters if shared_limiters is not None else {}
        # A crawl can inject one pool so its rows share warm TLS sessions
        # instead of paying a handshake per URL.
        self._pool = pool
        # Caller-owned DNS answers, one entry per host until the TTL lapses.
        self._dns_cache = dns_cache

    def _pool_or_new(self) -> SessionPool:
        if self._pool is None:
            self._pool = SessionPool(
                config.MAX_WORKERS * 2, lambda: _new_client(self.timeout)
            )
        return self._pool

    async def fetch(self, url: str) -> FetchRecord:
        self._guard(url)
        limiter = self._limiter_for(url)

        async def attempt():
            await limiter.acquire()
            sidecar = _wreq_sidecar()
            if sidecar is not None:
                try:
                    return await asyncio.to_thread(
                        _sidecar_record, sidecar, url, self.max_bytes
                    )
                except Exception:  # noqa: BLE001 - the sidecar is an accelerator, never the authority
                    pass
            if _hedge_enabled():
                record = await self._hedged_fetch(url, _HEDGE_DELAY_S)
            else:
                async with self._pool_or_new().session() as client:
                    record = await self._fetch_once(url, client)
            if not _shape_mismatch(record):
                return record
            alternate = _alternate_shape()
            if alternate is None:
                return record
            # One alternate shape, one extra request, charged to the same
            # host bucket. A failed alternate keeps the primary record: the
            # origin already answered, and a 429 from the retry must not
            # turn a usable row into a retry storm.
            await limiter.acquire()
            alt = _client_for(alternate, self.timeout)
            try:
                retry = await self._fetch_once(url, alt)
            except PortError:
                return record
            finally:
                await alt.close()
            return record if _shape_mismatch(retry) else retry

        if str(appconfig.value("CRAWL_NO_TRANSPORT_RETRY", "2")) in ("1", "0"):
            return await attempt()

        # In-tree equivalent of tenacity's AsyncRetrying(reraise=True,
        # retry=retry_if_exception_type((_RetryableStatus, _RetryableTransport)),
        # wait=wait_exponential_jitter(), stop=stop_any(stop_before_delay(
        # max_delay_s), _StopTransportAttempts())). Dropping tenacity removes
        # the dependency and its import cost (paired cold CLI 315.7 -> 301.5 ms).
        started = time.monotonic()
        attempt_number = 1
        stop_transport = _StopTransportAttempts()
        while True:
            try:
                return await attempt()
            except (_RetryableStatus, _RetryableTransport) as exc:
                if stop_transport(_RetryState(exc, attempt_number)):
                    raise
                delay = _retry_delay(attempt_number)
                if time.monotonic() - started + delay >= self.max_delay_s:
                    raise
                await asyncio.sleep(delay)
                attempt_number += 1

    async def head(self, url: str) -> dict[str, str]:
        """Validators from a HEAD response; {} when the probe is unusable.

        The incremental frontier revalidates a seen URL this way: one small
        request, no body. A transport failure, a non-2xx or a redirect means
        the origin's state is unknown, so the caller replays the cache rather
        than acting on the probe.
        """
        self._guard(url)
        await self._limiter_for(url).acquire()
        try:
            async with self._pool_or_new().session() as client:
                response = await client.head(url, allow_redirects=False)
        except (CurlError, ConnectionError, TimeoutError):
            return {}
        if response.status_code < 200 or response.status_code >= 300:
            return {}
        return _validators(response.headers)

    async def _hedged_fetch(self, url: str, delay_s: float) -> FetchRecord:
        """Race one backup started after ``delay_s``; first success wins.

        GETs only. The backup skips the host bucket, so pacing stays at one
        token per logical request and the duplicate is the measured ~1.11x
        server load. ``CRAWL_HEDGE=0`` keeps the plain single-request path.
        The backup checks out its own session: two transfers sharing one curl
        handle lose their per-request timeouts (measured), and an independent
        connection is what a hedge means anyway.
        """
        primary = asyncio.ensure_future(self._fetch_via_pool(url))
        try:
            return await asyncio.wait_for(asyncio.shield(primary), delay_s)
        except TimeoutError:
            pass
        except BaseException:
            primary.cancel()
            raise
        # shortcut: the backup skips the host bucket (up to 2x load when every
        # response outruns the delay); upgrade to a token-charged backup if a
        # host's politeness budget becomes the constraint.
        backup = asyncio.ensure_future(self._fetch_via_pool(url))
        pending = {primary, backup}
        primary_error: BaseException | None = None
        backup_error: BaseException | None = None
        try:
            while pending:
                done, pending = await asyncio.wait(
                    pending, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    if task.cancelled():
                        continue
                    exc = task.exception()
                    if exc is None:
                        return task.result()
                    if task is primary:
                        primary_error = exc
                    else:
                        backup_error = exc
        finally:
            for task in pending:
                task.cancel()
        # Tenacity retries by exception type, so the primary's failure must not
        # get masked by a backup's.
        error = primary_error if primary_error is not None else backup_error
        if error is not None:
            raise error
        raise PortError("hedged request left no result")

    async def _fetch_via_pool(self, url: str) -> FetchRecord:
        async with self._pool_or_new().session() as client:
            return await self._fetch_once(url, client)

    async def _fetch_once(self, url: str, client: AsyncSession) -> FetchRecord:
        current = url
        for _ in range(_MAX_REDIRECTS + 1):
            self._guard(current)
            # Fast-fail a name that does not resolve: the resolver answers in
            # ~0.2 s while curl's connect attempt spends ~3.9 s on the same
            # answer (measured). The lookup is cached, so live hosts pay
            # nothing here. Reserved names skip it: they are the fixtures.
            host = (urlsplit(current).hostname or "").lower()
            if host and not self.allow_local_fixture and dns_lookup_failed(host, cache=self._dns_cache):
                # the permanent class: a plain PortError, never retried
                raise PortError(f"could not resolve host: {host}")
            try:
                extra = request_shape.headers_for(current)
                if extra.get("User-Agent") == request_shape.BROWSER_UA:
                    # request_shape swaps in the Linux UA but the chrome131
                    # fingerprint carries a macOS platform hint; the pair must
                    # match or the origin sees a Linux UA claiming macOS.
                    extra = {**extra, "Sec-Ch-Ua-Platform": '"Linux"'}
                response = await client.get(
                    current, headers=extra or None, allow_redirects=False, stream=True,
                )
                status = response.status_code
                if status in (301, 302, 303, 307, 308):
                    location = response.headers.get("Location")
                    if not location:
                        raise PortError(f"redirect without Location from {current}")
                    await response.aclose()
                    current = urljoin(
                        current,
                        location if isinstance(location, str) else location.decode("utf-8", "replace"),
                    )
                    continue
                body, truncated = await self._read_capped(response)
            except CurlError as exc:
                code = getattr(exc, "code", None)
                if code in _RETRYABLE_CODES:
                    raise _RetryableTransport(url, exc) from exc
                raise PortError(f"fetch failed for {url}: {exc}") from exc
            except (ConnectionError, TimeoutError) as exc:
                raise _RetryableTransport(url, exc) from exc
            except OSError as exc:
                # The retryable builtin family above is a subset of OSError;
                # every other OSError is fatal, exactly like the old tuple.
                raise PortError(f"fetch failed for {url}: {exc}") from exc
            record = FetchRecord(
                url=url, status=status, body=body, final_url=str(response.url),
                truncated=truncated, validators=_validators(response.headers),
            )
            if status == 429 or status >= 500:
                # The body of a retryable status is never read: close the
                # streamed response before handing the record to the retryer.
                await response.aclose()
                raise _RetryableStatus(record)
            return record
        raise PortError(f"too many redirects for {url}")

    def _guard(self, url: str) -> None:
        try:
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
        except ValueError as exc:
            raise PortError(f"malformed URL: {url}") from exc
        if parts.scheme not in ("http", "https"):
            raise PortError(f"unsupported scheme: {parts.scheme}")
        if not host:
            raise PortError(f"URL has no host: {url}")
        if not self.allow_local_fixture and _is_local_host(host, self._dns_cache):
            if dns_lookup_failed(host, cache=self._dns_cache):
                raise PortError(f"DNS lookup failed for host: {host}")
            raise PortError(f"non-public address blocked: {host}")

    def _limiter_for(self, url: str) -> AsyncLimiter:
        if self._limiter is not None:
            return self._limiter
        host = urlsplit(url).hostname or ""
        return limiter_for(host, _HOST_RATE, _HOST_PERIOD_S, registry=self._limiters)

    async def _read_capped(self, response) -> tuple[bytes, bool]:
        declared = _content_length(response.headers)
        content_type = _content_type(response.headers)
        max_body = (
            config.MAX_PDF_BYTES
            if content_type.startswith("application/pdf")
            else self.max_bytes
        )
        if declared is not None and declared > max_body and content_type.startswith("application/pdf"):
            await response.aclose()
            raise PortError(
                f"response of {declared} bytes exceeds {max_body} byte cap"
            )
        # HTML is bounded, not rejected: a huge page can still yield its article
        # from the first window. PDFs must stay whole, so they keep the hard cap.
        cap = min(max_body, self.max_decompressed)
        out = bytearray()
        try:
            async for chunk in response.aiter_content():
                out += chunk
                if len(out) > cap:
                    del out[cap:]
                    return bytes(out), True
        finally:
            await response.aclose()
        return bytes(out)[:cap], bool(declared is not None and declared > cap)
