"""Discourse topic recovery through each forum's public JSON endpoint.

A Discourse topic ``/t/{id}/{slug}`` has a public ``/t/{id}.json`` twin
whose ``id`` and ``slug`` must match the requested numeric id. Only the
topic id is authoritative; the slug can be stale after a title edit.

Contract: ``fetch_text(url)`` returns a prose rendering of the exact
topic, or None. It never raises for bad input or network failures.
"""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse

from crawl._internal import plain_http

_API = "https://{host}/t/{topic_id}.json"
_ID_RE = re.compile(r"^\d{1,12}$")
_MAX_BODY = 2_000_000
_KNOWN_HOSTS = (
    "community.frame.work",
    "community.grafana.com",
    "community.homey.app",
    "community.openai.com",
    "discourse.haskell.org",
    "discourse.julialang.org",
    "discourse.mozilla.org",
    "discourse.nixos.org",
    "discourse.ubuntu.com",
    "discuss.ardupilot.org",
    "discuss.elastic.co",
    "discuss.huggingface.co",
    "discuss.kubernetes.io",
    "discuss.ocaml.org",
    "discuss.python.org",
    "discuss.pytorch.org",
    "discussion.fedoraproject.org",
    "forum.ansible.com",
    "forum.blender.org",
    "forum.djangoproject.com",
    "forum.obsidian.md",
    "forum.openwrt.org",
    "forums.docker.com",
    "internals.rust-lang.org",
    "community.openstreetmap.org",
    "meta.discourse.org",
    "users.rust-lang.org",
)


def parse_topic(url: str) -> tuple[str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host not in _KNOWN_HOSTS:
        return None
    match = re.search(r"/t/(?:[^/]+/)?(\d+)/?$", parts.path)
    if match is None or not _ID_RE.fullmatch(match.group(1)):
        return None
    return host, match.group(1)


_get = plain_http.getter("application/json", "crawl/0.1 (TRACE retrieval research)", _MAX_BODY)


def strip_html(value: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", value or "")).strip()


def render(topic: dict) -> str:
    lines = [f"Discourse topic {topic['id']}: {strip_html(str(topic.get('title', '')))}."]
    posts = (topic.get("post_stream") or {}).get("posts") or []
    for post in posts:
        body = strip_html(str(post.get("cooked") or ""))
        if body:
            lines.append(body)
    return "\n".join(lines)


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    topic = parse_topic(url)
    if topic is None:
        return None
    host, topic_id = topic
    try:
        raw, status = _get(_API.format(host=host, topic_id=topic_id), timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    if not isinstance(data, dict) or str(data.get("id")) != topic_id:
        return None
    text = render(data).strip()
    return text or None
