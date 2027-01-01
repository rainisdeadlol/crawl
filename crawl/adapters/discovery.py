"""Sitemap, RSS and Atom discovery."""

from __future__ import annotations

import re
import time
from collections import deque
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from crawl._internal.sitemap import gunzip, sitemap_from_str
from crawl._internal.url import normalize
from crawl.ports import DiscoveryPort

MAX_URLS = 100_000
MAX_DOCS = 100_000
DEFAULT_TIMEOUT_S = 10.0
DEFAULT_MAX_DOC_BYTES = 50 * 1024 * 1024

_SITEMAP_DIRECTIVE = re.compile(r"^sitemap:\s*(\S+)\s*$", re.IGNORECASE | re.MULTILINE)
_LLMS_LINK = re.compile(r"\]\(([^)\s]+)")


class _RobotsRules:
    """robots.txt rules with explicit, spec-shaped precedence.

    urllib.robotparser's Allow/Disallow precedence has varied across CPython
    versions, which made the same robots.txt judge differently on different
    machines. These rules are deterministic: the longest matching path wins,
    and Allow wins a tie (the de-facto Google/Bing semantics). Patterns may
    use '*' wildcards and a trailing '$' anchor, like real crawlers.
    """

    __slots__ = ("_rules", "_delay")

    def __init__(self, text: str, agent: str) -> None:
        self._rules: list[tuple[bool, str]] = []
        self._delay: str | None = None
        star: list[tuple[bool, str]] = []
        star_delay: str | None = None
        group_uses_star = False
        group_names_us = False
        last_was_ua = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            key, _, value = line.partition(":")
            key = key.strip().lower()
            value = value.strip()
            if key == "user-agent":
                if not last_was_ua:
                    # consecutive user-agent lines share one group
                    group_uses_star = False
                    group_names_us = False
                ua = value.lower()
                if ua == "*":
                    group_uses_star = True
                elif ua and agent.lower().startswith(ua):
                    group_names_us = True
                last_was_ua = True
                continue
            last_was_ua = False
            if key == "crawl-delay":
                if group_names_us:
                    self._delay = value
                elif group_uses_star and star_delay is None:
                    star_delay = value
            elif key in ("allow", "disallow") and value:
                rule = (key == "allow", value)
                if group_names_us:
                    self._rules.append(rule)
                elif group_uses_star:
                    star.append(rule)
        # a group naming our agent outranks the '*' group entirely
        if not self._rules and not self._delay:
            self._rules = star
            self._delay = star_delay

    @staticmethod
    def _applies(pattern: str, path: str) -> bool:
        anchored = pattern.endswith("$")
        body = pattern[:-1] if anchored else pattern
        pos = 0
        for i, part in enumerate(body.split("*")):
            if not part:
                continue
            if i == 0:
                if not path.startswith(part):
                    return False
                pos = len(part)
            else:
                idx = path.find(part, pos)
                if idx == -1:
                    return False
                pos = idx + len(part)
        return pos == len(path) if anchored else True

    def allowed(self, path: str) -> bool:
        # RFC 9309: robots.txt is how these rules were learned, so no rule may
        # block it; and the crawler compares the decoded path, which is why
        # /%62%61%7A matches a rule written for /baz. The query stays raw: it
        # is a rule value, not part of the path percent-decoding.
        path_part, mark, query = path.partition("?")
        decoded = unquote(path_part)
        if decoded == "/robots.txt":
            return True
        path = decoded + (mark + query if mark else "")
        verdict = True
        best = -1
        for allow, pattern in self._rules:
            if not self._applies(pattern, path):
                continue
            if len(pattern) > best:
                best, verdict = len(pattern), allow
            elif len(pattern) == best and allow:
                verdict = True
        return verdict

    def delay(self) -> str | None:
        return self._delay


_GZIP_MAGIC = b"\x1f\x8b"
_LLMS_PATH = "/llms.txt"
_ROBOTS_PATH = "/robots.txt"
_ROBOTS_AGENT = "crawl-discovery"


class SitemapDiscoveryPort(DiscoveryPort):
    """Fetch and parse sitemap documents with the built-in sitemap parser.

    The seed document is parsed first. If it yields nothing, the seed
    origin's robots.txt and /sitemap.xml are probed, which is how a plain
    page URL reaches a site's sitemap.
    """

    def __init__(
        self,
        max_urls: int = MAX_URLS,
        max_docs: int = MAX_DOCS,
        timeout: float = DEFAULT_TIMEOUT_S,
        max_doc_bytes: int = DEFAULT_MAX_DOC_BYTES,
        respect_robots: bool = True,
    ) -> None:
        self.max_urls = max_urls
        self.max_docs = max_docs
        self.timeout = timeout
        self.max_doc_bytes = max_doc_bytes
        self.respect_robots = respect_robots
        self._robots_by_origin: dict[str, _RobotsRules] = {}
        self._delays: dict[str, float] = {}
        self._last_fetch: dict[str, float] = {}

    def urls(self, seed: str) -> list[str]:
        seed = normalize(seed)
        if not seed:
            return []
        origin = _origin(seed)
        out: list[str] = []
        seen_pages: set[str] = set()
        seen_docs: set[str] = set()
        frontier: deque[str] = deque([seed])
        seed_done = False
        probed_origin = False

        while (
            frontier
            and len(out) < self.max_urls
            and len(seen_docs) < self.max_docs
        ):
            doc = frontier.popleft()
            if doc in seen_docs:
                continue
            seen_docs.add(doc)
            if doc == seed:
                seed_done = True
            text = self._get(doc)
            if text is not None:
                directives = _SITEMAP_DIRECTIVE.findall(text)
                if directives:
                    for child in directives:
                        self._offer(
                            frontier, seen_docs, normalize(urljoin(doc, child)), origin
                        )
                else:
                    if doc.endswith(_LLMS_PATH):
                        for url in _llms_links(text, origin, self.max_urls - len(out)):
                            if url not in seen_pages:
                                seen_pages.add(url)
                                out.append(url)
                                if len(out) >= self.max_urls:
                                    return out
                        continue
                    try:
                        sitemap = sitemap_from_str(text)
                    except Exception:
                        sitemap = None
                    if sitemap is not None:
                        for page in sitemap.pages:
                            url = normalize(page.url)
                            if not url or url in seen_pages:
                                continue
                            seen_pages.add(url)
                            out.append(url)
                            if len(out) >= self.max_urls:
                                return out
                        # sitemap_from_str cannot fetch children, so each
                        # child sitemap is offered back as a frontier URL.
                        for sub in sitemap.sub_sitemaps:
                            self._offer(frontier, seen_docs, normalize(sub.url), origin)

            if seed_done and not probed_origin and not out and not frontier:
                probed_origin = True
                for path in (_ROBOTS_PATH, "/sitemap.xml", _LLMS_PATH):
                    self._offer(frontier, seen_docs, origin + path, origin)

        return out

    def allowed(self, url: str) -> bool:
        """Whether the URL's origin robots.txt permits fetching this URL."""
        if not self.respect_robots:
            return True
        parts = urlsplit(url)
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        return self._robots_for(_origin(url)).allowed(path)

    def _robots_for(self, origin: str) -> _RobotsRules:
        rp = self._robots_by_origin.get(origin)
        if rp is None:
            self._get(origin + _ROBOTS_PATH)
            # _get is status-blind, so a 403/5xx robots.txt is treated like a
            # 404 (allow-all); upgrade to a status-aware fetch if that matters.
            rp = self._robots_by_origin.get(origin)
            if rp is None:
                rp = _RobotsRules("", _ROBOTS_AGENT)
                self._robots_by_origin[origin] = rp
        return rp

    def _remember_robots(self, url: str, text: str) -> None:
        rp = _RobotsRules(text, _ROBOTS_AGENT)
        origin = _origin(url)
        self._robots_by_origin[origin] = rp
        delay = rp.delay()
        if delay:
            try:
                self._delays[origin] = float(delay)
            except ValueError:
                pass  # malformed Crawl-delay: ignore, never kill discovery

    def _offer(
        self,
        frontier: deque[str],
        seen_docs: set[str],
        child: str | None,
        origin: str,
    ) -> None:
        # Sitemap documents are untrusted input: same origin only, so a
        # hostile index cannot point the crawler at private addresses.
        if (
            not child
            or child in seen_docs
            or len(seen_docs) >= self.max_docs
            or len(frontier) >= self.max_docs
            or not _same_origin(origin, child)
        ):
            return
        frontier.append(child)

    def _get(self, url: str) -> str | None:
        origin = _origin(url)
        delay = self._delays.get(origin)
        last = self._last_fetch.get(origin)
        if delay and last is not None:
            wait = delay - (time.monotonic() - last)
            if wait > 0:
                time.sleep(wait)
        self._last_fetch[origin] = time.monotonic()
        request = Request(url, headers={"User-Agent": "crawl-discovery/0.1"})
        try:
            with urlopen(request, timeout=self.timeout) as response:
                data = response.read(self.max_doc_bytes + 1)
        except (HTTPError, URLError, OSError, ValueError):
            return None
        if len(data) > self.max_doc_bytes:
            return None
        if data.startswith(_GZIP_MAGIC):
            try:
                data = gunzip(data, max_output_bytes=self.max_doc_bytes)
            except Exception:
                return None
        text = data.decode("utf-8-sig", errors="replace")
        if urlsplit(url).path == _ROBOTS_PATH:
            self._remember_robots(url, text)
        return text



def _llms_links(text: str, origin: str, limit: int) -> list[str]:
    """llms.txt markdown links: absolute http(s) or origin-relative only."""
    out: list[str] = []
    seen: set[str] = set()
    for match in _LLMS_LINK.finditer(text):
        href = match.group(1)
        if href.startswith("#") or not href.startswith(("http://", "https://", "/")):
            continue
        url = normalize(urljoin(origin + "/", href))
        if not url or url in seen:
            continue
        # llms.txt stays inside the seed's origin like every discovery lane.
        if (urlsplit(url).hostname or "").lower() != (urlsplit(origin).hostname or "").lower():
            continue
        seen.add(url)
        out.append(url)
        if len(out) >= limit:
            break
    return out


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, "", "", ""))


def _same_origin(left: str, right: str) -> bool:
    # Both sides come from normalize(), so scheme and netloc are already
    # lowercase with default ports and credentials removed.
    a, b = urlsplit(left), urlsplit(right)
    return (a.scheme, a.netloc) == (b.scheme, b.netloc)
