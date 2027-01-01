from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

from crawl import config
from crawl.net import is_public_host

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


SchemaVersion = Literal[1]
WorkerMode = Literal["fresh", "persistent"]
CacheMode = Literal["bypass", "read_write", "hit_only", "miss_only"]


def _is_local_host(host: str) -> bool:
    # Offline validation: literal checks only. The live fetch lane re-checks
    # with DNS resolution through the same authority.
    return not is_public_host(host, resolve=False)


@dataclass(frozen=True, slots=True)
class CrawlRequest:
    schema_version: SchemaVersion
    url: str
    request_id: str
    cache_mode: CacheMode = "read_write"
    deadline_s: float = 45.0
    allow_local_fixture: bool = False
    query: str = ""
    retry_on_error: bool = True
    # "standard": no third-party enrichment is contacted. "enhanced":
    # explicitly authorized; individual providers can still be switched off.
    consent: str = "standard"

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported schema_version")
        if self.consent not in ("standard", "enhanced"):
            raise ValueError("consent must be 'standard' or 'enhanced'")
        if (
            not self.request_id
            or not _REQUEST_ID_RE.fullmatch(self.request_id)
            or ".." in self.request_id
        ):
            raise ValueError("request_id must be 1-128 safe characters [A-Za-z0-9._-]")
        if not 0 < self.deadline_s <= config.DEADLINE_S:
            raise ValueError("deadline_s out of budget")
        parts = urlsplit(self.url)
        if parts.scheme not in {"http", "https"}:
            raise ValueError("only http and https URLs are allowed")
        if not parts.hostname:
            raise ValueError("URL has no host")
        # A URL with whitespace in it is a typo, not a target: urlsplit keeps
        # the space in the host/path and the fetch then goes somewhere
        # unintended (the red-team finding: silently networked).
        if any(ch.isspace() for ch in self.url):
            raise ValueError("URL contains whitespace")
        if _is_local_host(parts.hostname) and not self.allow_local_fixture:
            raise ValueError("local address requires allow_local_fixture")


@dataclass(frozen=True, slots=True)
class CrawlResult:
    schema_version: int
    request_id: str
    url: str
    status: str
    fields: dict[str, Any]
    errors: list[str]


class PortError(Exception):
    """Typed boundary error for any adapter failure."""


@dataclass(frozen=True, slots=True)
class FetchRecord:
    url: str
    status: int
    body: bytes
    final_url: str = ""
    truncated: bool = False
    validators: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ExtractRecord:
    title: str = ""
    text: str = ""
    markdown: str = ""
    tables: list[dict[str, Any]] = field(default_factory=list)
    fields: dict[str, Any] = field(default_factory=dict)
    blocks: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


def error_result(request: CrawlRequest, errors: list[str]) -> CrawlResult:
    """Package a failed request; result construction stays in schema."""
    return CrawlResult(
        schema_version=request.schema_version,
        request_id=request.request_id,
        url=request.url,
        status="error",
        fields={},
        errors=errors,
    )
