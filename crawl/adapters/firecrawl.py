"""Free self-hosted Firecrawl scrape/map adapter.

Firecrawl's self-hosted dock is free, so it is an accepted capability. The
whole lane is opt-in via ``CRAWL_FIRECRAWL=1`` (consent: a self-hosted dock
still receives the target URL); ``CRAWL_FIRECRAWL_API_KEY`` authenticates a
cloud dock and is read from the environment only, never logged. One POST,
bounded by timeout and response size, no retries: any dock failure raises
``PortError`` for the caller to fall back from.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urljoin, urlsplit

from crawl import appconfig
from crawl.config import MAX_RESPONSE_BYTES
from crawl.net import is_public_url
from crawl.ports import ExtractRecord, PortError

DEFAULT_BASE_URL = "http://localhost:3002"
BASE_URL_ENV = "CRAWL_FIRECRAWL_URL"
API_KEY_ENV = "CRAWL_FIRECRAWL_API_KEY"
DEFAULT_TIMEOUT_S = 15.0
LINK_LIMIT = 300
# The lookbehind drops image syntax ![alt](src); only [text](href) is a link.
_MARKDOWN_LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")


class FirecrawlPort:
    """POST to a Firecrawl service: ``scrape`` for one page, ``map`` for site links."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
        max_bytes: int = MAX_RESPONSE_BYTES,
        allow_local_fixture: bool = False,
    ) -> None:
        self.base_url = base_url or str(appconfig.value(BASE_URL_ENV, DEFAULT_BASE_URL))
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.allow_local_fixture = allow_local_fixture
        key = str(appconfig.value(API_KEY_ENV, ""))
        self._auth = {"Authorization": f"Bearer {key}"} if key else {}

    def scrape(self, url: str) -> ExtractRecord:
        self._check_target(url)
        body = self._post("/v2/scrape", {"url": url, "formats": ["markdown"]})
        page = body.get("data")
        if not isinstance(page, dict):
            raise PortError(f"firecrawl /v2/scrape returned no data for {url}")
        meta = page.get("metadata")
        meta = meta if isinstance(meta, dict) else {}
        markdown = str(page.get("markdown") or page.get("content") or "")
        links = page.get("links")
        if not isinstance(links, list) or not links:
            # The self-hosted dock omits links, so lift anchors from its markdown.
            parts = urlsplit(url)
            links = _markdown_links(markdown, f"{parts.scheme}://{parts.netloc}")
        fields: dict[str, Any] = {"links": [str(link) for link in links][:LINK_LIMIT]}
        status = meta.get("statusCode")
        if status:
            try:
                fields["status_code"] = int(status)
            except (TypeError, ValueError):
                pass
        if meta.get("contentType"):
            fields["content_type"] = str(meta["contentType"]).split(";", 1)[0].strip()
        if meta.get("sourceURL"):
            fields["final_url"] = str(meta["sourceURL"])
        og = _og_fields(meta)
        if og:
            fields["og"] = og
        return ExtractRecord(
            title=str(meta.get("title") or ""),
            text=markdown,
            markdown=markdown,
            fields=fields,
        )

    def map(self, url: str) -> list[str]:
        self._check_target(url)
        body = self._post("/v2/map", {"url": url})
        links = body.get("links")
        return [str(link) for link in links] if isinstance(links, list) else []

    def _check_target(self, url: str) -> None:
        try:
            parts = urlsplit(url)
        except ValueError as exc:
            raise PortError(f"firecrawl: bad target URL: {url}") from exc
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise PortError(f"firecrawl: target must be an http(s) URL: {url}")
        if not is_public_url(url) and not self.allow_local_fixture:
            raise PortError(f"firecrawl: target is not a public URL: {url}")

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        request = urllib.request.Request(
            f"{self.base_url.rstrip('/')}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", **self._auth},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read(self.max_bytes + 1)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise PortError(
                f"firecrawl {path} unreachable at {self.base_url}: {exc}"
            ) from exc
        if len(raw) > self.max_bytes:
            raise PortError(f"firecrawl {path} response exceeds {self.max_bytes} bytes")
        try:
            body = json.loads(raw)
        except ValueError as exc:
            raise PortError(f"firecrawl {path} returned non-JSON") from exc
        if not isinstance(body, dict):
            raise PortError(f"firecrawl {path} returned {type(body).__name__}, not an object")
        if body.get("success") is False:
            raise PortError(f"firecrawl {path} rejected the request: {body.get('error')!r}")
        return body


def _og_fields(meta: dict[str, Any]) -> dict[str, Any]:
    """Pass through the og/twitter/language keys computed for the page."""
    og: dict[str, Any] = {}
    for key in (
        "og:title",
        "og:description",
        "og:image",
        "og:url",
        "og:type",
        "twitter:site",
        "description",
        "language",
        "keywords",
    ):
        if meta.get(key):
            og[key] = meta[key]
    for camel, dashed in (
        ("ogTitle", "og:title"),
        ("ogDescription", "og:description"),
        ("ogImage", "og:image"),
        ("ogUrl", "og:url"),
        ("ogType", "og:type"),
        ("twitterSite", "twitter:site"),
    ):
        if meta.get(camel) and not og.get(dashed):
            og[dashed] = meta[camel]
    return og


def _markdown_links(text: str, origin: str) -> list[str]:
    """[text](url) anchors as absolute URLs, bounded and deduped."""
    out: list[str] = []
    seen: set[str] = set()
    for match in _MARKDOWN_LINK.finditer(text):
        href = match.group(1)
        if href.startswith("#") or not href.startswith(("http://", "https://", "/")):
            continue
        link = urljoin(origin + "/", href)
        if link not in seen:
            seen.add(link)
            out.append(link)
        if len(out) >= LINK_LIMIT:
            break
    return out
