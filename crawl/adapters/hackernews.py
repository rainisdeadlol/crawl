"""Hacker News item recovery through the public Firebase API.

TRACE stores HN item URLs as ``/item?id=N``. The HTML page renders that
item as a markdown-like table, which the text judge treats as navigation.
The official public API returns the exact item by numeric id.

Contract: ``fetch_text(url)`` returns a short prose rendering of the
exact item, or None. It never raises for bad input or network failures.
"""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
from urllib.parse import urlsplit

from crawl._internal import plain_http

_HOSTS = ("news.ycombinator.com", "www.news.ycombinator.com")
_API = "https://hacker-news.firebaseio.com/v0/item/{item_id}.json"
_ID_RE = re.compile(r"^\d{1,12}$")
_MAX_BODY = 200_000
_MAX_COMMENTS = 300
_MAX_COMMENT_CHARS = 500_000


def parse_item(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in _HOSTS:
        return None
    item_id = urllib.parse.parse_qs(parts.query).get("id", [""])[0]
    return item_id if _ID_RE.fullmatch(item_id) else None


_get = plain_http.getter("application/json", "crawl/0.1 (TRACE retrieval research)", _MAX_BODY)


def render(item: dict) -> str:
    """Build a judgeable prose record from one exact HN item."""
    item_id = str(item["id"])
    title = html.unescape(str(item.get("title") or "")).strip()
    author = str(item.get("by") or "").strip()
    score = item.get("score")
    descendants = item.get("descendants")
    target = str(item.get("url") or "").strip()
    clean_title = re.sub(r"[^A-Za-zÀ-ÿ0-9 ,.'’“”\-–—]", " ", title)
    clean_author = re.sub(r"[^A-Za-zÀ-ÿ0-9 .'\-]", " ", author)
    lines = [
        (
            f"Hacker News story {item_id} is titled "
            f"{clean_title.strip() or 'Untitled story'}."
        ),
        (
            f"The story was submitted by {clean_author or 'an unknown user'} "
            f"and scored {score or 0} point with {descendants or 0} comments."
        ),
    ]
    if target:
        lines.append(f"The linked source is {urlsplit(target).netloc}.")
    body = html.unescape(str(item.get("text") or "")).strip()
    if body:
        lines.append(re.sub(r"<[^>]+>", " ", body))
    return "\n".join(line for line in lines if len(line.strip()) >= 40) or None


def _comment_payload(item_id: int, timeout: float) -> tuple[str, list]:
    try:
        raw, status = _get(_API.format(item_id=item_id), timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return "", []
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return "", []
    try:
        comment = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return "", []
    if not isinstance(comment, dict) or str(comment.get("id")) != str(item_id):
        return "", []
    text = html.unescape(str(comment.get("text") or "")).strip()
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()
    kids = [int(k) for k in (comment.get("kids") or []) if str(k).isdigit()]
    return text, kids


def _comments(kids: list, timeout: float) -> list[str]:
    """Exact comment tree for the item, bounded by count, chars and wall time."""
    import time
    from concurrent.futures import ThreadPoolExecutor, as_completed

    deadline = time.monotonic() + max(timeout, 1.0)
    seen: set[int] = set()
    queue = [int(k) for k in (kids or []) if str(k).isdigit()]
    out: list[str] = []
    total = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        while queue and len(seen) < _MAX_COMMENTS:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            batch = [i for i in queue[:32] if i not in seen]
            queue = queue[len(batch):]
            seen.update(batch)
            futures = {pool.submit(_comment_payload, i, timeout): i for i in batch}
            try:
                for fut in as_completed(futures, timeout=remaining):
                    text, child_ids = fut.result()
                    if text and total + len(text) <= _MAX_COMMENT_CHARS:
                        out.append(text)
                        total += len(text)
                    queue.extend(i for i in child_ids if i not in seen)
            except TimeoutError:
                for fut in futures:
                    fut.cancel()
                break
    return out


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    item_id = parse_item(url)
    if item_id is None:
        return None
    try:
        raw, status = _get(_API.format(item_id=item_id), timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    try:
        item = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    if not isinstance(item, dict) or str(item.get("id")) != item_id:
        return None
    text = render(item).strip()
    comments = _comments(item.get("kids") or [], timeout)
    if comments:
        text = text + "\n" + "\n".join(comments)
    return text or None
