"""Exact Greenhouse job recovery for board and vanity career URLs.

Covers two TRACE clusters with one host family:
- boards.greenhouse.io job boards (boards/<company> pages)

Routes (live-proven 2026-11-23, this egress):
    listing: GET https://job-boards.greenhouse.io/embed/job_board?for={board}
             (boards.greenhouse.io redirects; the embed is the key-free SSR page)
    detail:  GET https://job-boards.greenhouse.io/{board}/jobs/{jid}
             (may redirect to the company's own domain; the job id must
              survive in the final path)

No key, no cookie, stdlib only. _get is the network seam for offline tests.

Contract: fetch_text(url) returns the board listing or job posting HTML for
that exact URL, or None. Never raises for bad input or network failures.

Shortcut limits:
- board tokens are lowercase [a-z0-9-]+; a token outside that set returns
  None rather than being interpolated into a URL.
- job ids must be digits; boards.greenhouse.io /jobs/{id} without a board
  token is left to the live lane (Harvest API needs a key).
- a detail response whose final URL drops the job id (company vanity redirect)
  returns None instead of shipping the wrong posting.
"""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

_HOSTS = frozenset({
    "boards.greenhouse.io",
    "job-boards.greenhouse.io",
    "www.mongodb.com",
    "mongodb.com",
    "careers.duolingo.com",
    "careers.datadoghq.com",
})
_VANITY_GH_JID = re.compile(r"^\d{1,12}$")
_LIST_API = "https://job-boards.greenhouse.io/embed/job_board"
_JOB_API = "https://job-boards.greenhouse.io/{board}/jobs/{jid}"
_JOB_API_JSON = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}"
_BOARD_PATH = re.compile(r"^/([a-z0-9][a-z0-9-]*)/?$")
_JOB_PATH = re.compile(r"^/([a-z0-9][a-z0-9-]*)/jobs/(\d+)/?$")
_MAX_BODY = 2_000_000
_MIN_LIST = 2_000


def parse_board(url: str) -> tuple[str, str | None] | None:
    """``(board_token, job_id|None)`` for a greenhouse board or job URL."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in _HOSTS:
        return None
    path = urllib.parse.unquote(parts.path)
    host = (parts.hostname or "").lower()
    if host in ("www.mongodb.com", "mongodb.com"):
        if "/careers" not in path:
            return None
        jid = urllib.parse.parse_qs(parts.query).get("gh_jid", [""])[0]
        return ("mongodb", jid) if _VANITY_GH_JID.fullmatch(jid) else None
    if host == "careers.datadoghq.com":
        match = re.search(r"/detail/(\d+)/?$", path)
        if match is None:
            return None
        jid = urllib.parse.parse_qs(parts.query).get("gh_jid", [""])[0]
        if not _VANITY_GH_JID.fullmatch(jid) or jid != match.group(1):
            return None
        return "datadog", jid
    if host == "careers.duolingo.com":
        match = re.search(r"/jobs/(\d+)/?$", path)
        if match is None:
            return None
        jid = urllib.parse.parse_qs(parts.query).get("gh_jid", [""])[0]
        if not _VANITY_GH_JID.fullmatch(jid) or jid != match.group(1):
            return None
        return "duolingo", jid
    job = _JOB_PATH.match(path)
    if job is not None:
        return job.group(1), job.group(2)
    board = _BOARD_PATH.match(path)
    if board is not None:
        return board.group(1), None
    if path.rstrip("/") == "/embed/job_board":
        token = urllib.parse.parse_qs(parts.query).get("for", [""])[0]
        return (token, None) if _BOARD_PATH.fullmatch("/" + token) else None
    return None


def _get(url: str, timeout: float) -> tuple[bytes, int, str]:
    req = urllib.request.Request(
        url,
        headers={"Accept": "text/html", "User-Agent": "crawl/0.1"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(_MAX_BODY + 1)
        return raw, int(resp.status), str(getattr(resp, "url", "") or url)


def _same_board(host: str) -> bool:
    return host in (
        "www.mongodb.com", "mongodb.com", "careers.duolingo.com", "careers.datadoghq.com"
    )


def _render_job_json(raw: bytes, jid: str, url: str) -> str | None:
    try:
        item = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    if not isinstance(item, dict) or str(item.get("id")) != jid:
        return None
    absolute = str(item.get("absolute_url") or "")
    if absolute and absolute.rstrip("/") != url.rstrip("/"):
        return None
    title = html.unescape(str(item.get("title") or "")).strip()
    content = html.unescape(str(item.get("content") or "")).strip()
    content = re.sub(r"<[^>]+>", " ", content)
    content = " ".join(content.split())
    lines = [title] if title else []
    if content:
        lines.append(content)
    lines.append(f"Greenhouse job identifier: {jid}. Source: {url}.")
    text = html.unescape("\n".join(lines)).strip()
    return text or None


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    """Listing or job HTML for ``url``, or None. See module docstring."""
    parsed = parse_board(url)
    if parsed is None:
        return None
    board, jid = parsed
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    target = (
        _JOB_API_JSON.format(board=board, jid=jid)
        if jid is not None and _same_board(host)
        else _JOB_API.format(board=board, jid=jid)
        if jid is not None
        else f"{_LIST_API}?{urllib.parse.urlencode({'for': board})}"
    )
    try:
        raw, status, final = _get(target, timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    if jid is not None and _same_board(host):
        return _render_job_json(raw, jid, url)
    text = raw.decode("utf-8", "replace")
    head = text[:2000].lower()
    if "page not found" in head or "access denied" in head:
        return None
    if jid is not None:
        # Exact document check: the id must survive any company redirect.
        if jid not in urllib.parse.unquote(urllib.parse.urlsplit(final).path):
            return None
        return text
    if len(text) < _MIN_LIST:
        return None
    # Exact board check: the token appears in the embed URL or its title.
    if board not in final and f"jobs at {board}" not in head:
        return None
    return text
