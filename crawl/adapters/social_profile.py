"""Unified free-by-default social profile adapter.

One schema, one entry point, one kill switch per platform. Every shipped
field is a provenance bundle::

    {value, source_endpoint, fetched_at, http_status, surface, parser, source_key}

Rules the callers rely on:

- A field ships with a value only when a named native key in a real response
  body produced it. A key the surface does not carry ships as ``value: None``
  with ``source_key: "absent:..."``. Nothing is ever defaulted to 0, "" or
  False.
- A field is absent when no surface succeeded at all. ``outcome`` says which.
- ``CRAWL_SOCIAL_<PLATFORM>=0`` disables a branch before any request.
- No paid path exists in this module. Any future lane that costs money must
  be opt-in and labeled; it must not be added here as a default step.
"""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from html import unescape
from typing import Any
from urllib.parse import quote, urlsplit

from crawl.adapters import tiktok_island as _tiktok_island

PARSER = "social_profile/1"

_CORE = (
    "handle", "display_name", "id", "bio", "avatar_url",
    "followers", "following", "posts_count", "verified",
)


def _now() -> str:
    return (
        datetime.now(UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _field(
    value: Any,
    endpoint: str,
    fetched_at: str,
    status: int,
    surface: str,
    source_key: str,
) -> dict:
    return {
        "value": value,
        "source_endpoint": endpoint,
        "fetched_at": fetched_at,
        "http_status": status,
        "surface": surface,
        "parser": PARSER,
        "source_key": source_key,
    }


def _row(
    platform: str,
    handle: str,
    profile_url: str,
    fields: dict[str, dict],
    *,
    outcome: str,
    attempts: list[dict] | None = None,
    rate: dict | None = None,
    auth_tier: str = "unauth",
    raw: dict | None = None,
    note: str | None = None,
) -> dict:
    out = {
        "platform": platform,
        "handle": handle,
        "profile_url": profile_url,
        "observed_at": _now(),
        "outcome": outcome,
        "auth_tier": auth_tier,
        "attempts": attempts or [],
        "fields": fields,
    }
    if rate is not None:
        out["rate"] = rate
    if raw is not None:
        out["raw"] = raw
    if note:
        out["note"] = note
    return out


def _enabled(platform: str) -> bool:
    """Kill switch: CRAWL_SOCIAL_<PLATFORM>=0 disables the branch.

    Read through the config layer so a crawl.toml [social] value applies when
    the environment does not name the switch (challenger r3-02).
    """
    from crawl import appconfig

    return appconfig.env_flag(f"CRAWL_SOCIAL_{platform.upper()}", True)


async def _fetch(port, url: str) -> tuple[int, bytes]:
    """(status, body); status 0 is a transport failure, not an HTTP status."""
    try:
        record = await port.fetch(url)
    except Exception:  # noqa: BLE001 - a dead surface must never kill the chain
        return 0, b""
    return int(record.status), bytes(record.body or b"")


def _fields_from(
    values: dict[str, Any],
    keys: dict[str, str],
    endpoint: str,
    fetched_at: str,
    status: int,
    surface: str,
) -> dict[str, dict]:
    """Bind the core field set to one parsed surface; missing keys -> null."""
    out: dict[str, dict] = {}
    for name in _CORE:
        source_key = keys.get(name, "absent:no-key")
        out[name] = _field(
            values.get(name), endpoint, fetched_at, status, surface, source_key
        )
    return out


async def fetch_profile(
    platform: str,
    handle: str,
    port,
    *,
    body: bytes | None = None,
    instance: str | None = None,
) -> dict:
    """Fetch one public profile row. ``None`` values mean unknown, never zero.

    ``body`` is a browser-rendered page (TikTok's island path); when given,
    no HTTP request is made. ``instance`` selects a Mastodon host.
    """
    if not isinstance(handle, str) or not handle.strip():
        raise ValueError("handle must be a non-empty string")
    clean = handle.strip().lstrip("@")
    branch = {
        "github": _github,
        "instagram": _instagram,
        "tiktok": _tiktok,
        "x": _x,
        "codeberg": _codeberg,
        "gitlab": _gitlab,
        "bluesky": _bluesky,
        "mastodon": _mastodon,
        "telegram": _telegram,
    }.get(platform)
    if branch is None:
        raise ValueError(f"unsupported social platform: {platform}")
    if not _enabled(platform):
        return _row(
            platform, clean, _profile_url(platform, clean, instance), {},
            outcome="disabled", note=f"CRAWL_SOCIAL_{platform.upper()}=0",
        )
    return await branch(clean, port, body, instance)


def _profile_url(platform: str, handle: str, instance: str | None = None) -> str:
    if platform == "mastodon":
        return f"https://{instance or 'mastodon.social'}/@{handle}"
    return {
        "github": f"https://github.com/{handle}",
        "instagram": f"https://www.instagram.com/{handle}/",
        "tiktok": f"https://www.tiktok.com/@{handle}",
        "x": f"https://x.com/{handle}",
        "codeberg": f"https://codeberg.org/{handle}",
        "gitlab": f"https://gitlab.com/{handle}",
        "bluesky": f"https://bsky.app/profile/{handle}",
        "telegram": f"https://t.me/{handle}",
    }[platform]


def git_port(*, firefox: bool = False, timeout: float = 15.0):
    """HttpFetchPort shaped for the git APIs, cookies off.

    Codeberg must use a Firefox-family fingerprint: it answers Chrome/131 with
    ``403 Access denied, old Chrome version.`` and 200s Firefox (S4 measured
    0/5 then 5/5; with curl_cffi, firefox135 verified live 200 vs chrome131
    403 on 2026-12-05). GitHub and GitLab take either shape.
    """
    from curl_cffi.requests import AsyncSession

    from crawl.adapters.http import HttpFetchPort, SessionPool

    impersonate = "firefox135" if firefox else "chrome131"
    pool = SessionPool(
        2, lambda: AsyncSession(impersonate=impersonate, timeout=max(1, int(timeout)), trust_env=False)
    )
    return HttpFetchPort(timeout=timeout, pool=pool)


# --- github -----------------------------------------------------------------

_GH_RATE = "https://api.github.com/rate_limit"
_GH_USER = "https://api.github.com/users/{login}"
_GH_KEYS = (
    ("handle", "users[].login"),
    ("display_name", "users[].name"),
    ("id", "users[].id"),
    ("bio", "users[].bio"),
    ("avatar_url", "users[].avatar_url"),
    ("followers", "users[].followers"),
    ("following", "users[].following"),
    ("posts_count", "users[].public_repos"),
)


async def _github(handle: str, port, body: bytes | None = None, instance: str | None = None) -> dict:
    attempts: list[dict] = []
    rate: dict | None = None
    status, body = await _fetch(port, _GH_RATE)
    attempts.append({"endpoint": _GH_RATE, "http_status": status})
    if status == 200 and body:
        try:
            data = json.loads(body)
            raw_rate = data.get("rate") or (data.get("resources") or {}).get("core") or {}
        except (ValueError, AttributeError):
            raw_rate = {}
        if isinstance(raw_rate, dict) and raw_rate.get("limit") is not None:
            rate = {
                "limit": raw_rate.get("limit"),
                "remaining": raw_rate.get("remaining"),
                "reset": raw_rate.get("reset"),
            }
    profile_url = _profile_url("github", handle)
    if rate is not None and rate.get("remaining") == 0:
        return _row(
            "github", handle, profile_url, {}, outcome="rate_limited",
            attempts=attempts, rate=rate,
        )
    endpoint = _GH_USER.format(login=quote(handle, safe=""))
    status, body = await _fetch(port, endpoint)
    attempts.append({"endpoint": endpoint, "http_status": status})
    if status == 200 and body:
        try:
            user = json.loads(body)
        except ValueError:
            user = None
        if isinstance(user, dict) and user.get("login"):
            ts = _now()
            values = {
                "handle": user.get("login"),
                "display_name": user.get("name"),
                "id": None if user.get("id") is None else str(user["id"]),
                "bio": user.get("bio"),
                "avatar_url": user.get("avatar_url"),
                "followers": user.get("followers"),
                "following": user.get("following"),
                "posts_count": user.get("public_repos"),
                "verified": None,
            }
            fields = _fields_from(
                values, dict(_GH_KEYS), endpoint, ts, status, "user_obj"
            )
            for name, key, value in (
                ("location", "users[].location", user.get("location")),
                ("created_at", "users[].created_at", user.get("created_at")),
            ):
                fields[name] = _field(
                    value, endpoint, ts, status, "user_obj", key
                )
            blog = str(user.get("blog") or "").strip()
            fields["links"] = _field(
                [blog] if blog else [], endpoint, ts, status, "user_obj",
                "users[].blog",
            )
            return _row(
                "github", str(values["handle"]), profile_url, fields,
                outcome="ok", attempts=attempts, rate=rate,
            )
    return _row(
        "github", handle, profile_url, {}, outcome="all_surfaces_failed",
        attempts=attempts, rate=rate,
    )


# --- instagram ---------------------------------------------------------------

async def _instagram(handle: str, port, body: bytes | None = None, instance: str | None = None) -> dict:
    profile_url = _profile_url("instagram", handle)
    endpoint = f"https://www.instagram.com/{quote(handle, safe='')}/"
    status, body = await _fetch(port, endpoint)
    attempts = [{"endpoint": endpoint, "http_status": status}]
    if status != 200 or not body:
        return _row(
            "instagram", handle, profile_url, {},
            outcome="all_surfaces_failed", attempts=attempts,
        )
    page = body.decode("utf-8", "replace")
    ts = _now()
    user = _ig_user(page)
    og = _og_meta(page)
    og_counts = _og_counts(og.get("og:description", ""))
    surface = "profile_page_emb"
    values: dict[str, Any] = {
        "handle": _og_handle(og.get("og:title", "")),
        "display_name": None,
        "id": None,
        "bio": None,
        "avatar_url": og.get("og:image") or None,
        "followers": None,
        "following": None,
        "posts_count": og_counts["posts"],
        "verified": None,
    }
    keys: dict[str, str] = {
        "handle": "og:title.handle",
        "avatar_url": "og:image",
        "posts_count": "og:description.posts",
    }
    if user is not None:
        # bbox carries exact counts; og counts are abbreviated and lose to it
        values.update({
            "handle": user.get("username"),
            "display_name": user.get("full_name"),
            "id": None if user.get("pk") is None else str(user["pk"]),
            "bio": user.get("biography"),
            "avatar_url": user.get("profile_pic_url") or og.get("og:image"),
            "followers": user.get("follower_count"),
            "following": user.get("following_count"),
            "verified": user.get("is_verified"),
        })
        keys.update({
            "handle": "__bbox.xig_user_by_username.username",
            "display_name": "__bbox.xig_user_by_username.full_name",
            "id": "__bbox.xig_user_by_username.pk",
            "bio": "__bbox.xig_user_by_username.biography",
            "avatar_url": "__bbox.xig_user_by_username.profile_pic_url",
            "followers": "__bbox.xig_user_by_username.follower_count",
            "following": "__bbox.xig_user_by_username.following_count",
            "verified": "__bbox.xig_user_by_username.is_verified",
        })
        exact_posts = user.get("all_media_count")
        if isinstance(exact_posts, int) and exact_posts >= 0:
            values["posts_count"] = exact_posts
            keys["posts_count"] = "__bbox.xig_user_by_username.all_media_count"
    fields = _fields_from(values, keys, endpoint, ts, status, surface)
    fields["is_private"] = _field(
        user.get("is_private") if user is not None else None,
        endpoint, ts, status, surface,
        "__bbox.xig_user_by_username.is_private"
        if user is not None else "absent:no-key",
    )
    links = None
    if user is not None:
        raw_links = user.get("bio_links") or []
        found = [
            str(item["url"]) for item in raw_links
            if isinstance(item, dict) and item.get("url")
        ]
        links = found or None
    fields["links"] = _field(
        links, endpoint, ts, status, surface,
        "__bbox.xig_user_by_username.bio_links[].url"
        if links else "absent:no-key",
    )
    return _row(
        "instagram", str(values["handle"] or handle), profile_url, fields,
        outcome="ok", attempts=attempts,
    )


_IG_SCRIPT_JSON = re.compile(
    r'<script[^>]*type="application/json"[^>]*>(.*?)</script>', re.DOTALL
)
_IG_META = re.compile(
    r'<meta\s+(?:property|name)="([^"]+)"\s+content="([^"]*)"', re.IGNORECASE
)
_IG_OG_COUNTS = re.compile(
    r"([\d.,]+[KMB]?) Followers,\s*([\d.,]+[KMB]?) Following,\s*([\d.,]+) Posts"
)


def _og_meta(page: str) -> dict[str, str]:
    return {
        match.group(1): unescape(match.group(2))
        for match in _IG_META.finditer(page)
    }


def _og_counts(description: str) -> dict[str, int | None]:
    match = _IG_OG_COUNTS.search(description)
    if match is None:
        return {"followers": None, "following": None, "posts": None}
    try:
        posts = int(match.group(3).replace(",", ""))
    except ValueError:
        posts = None
    return {"followers": None, "following": None, "posts": posts}


def _og_handle(title: str) -> str | None:
    match = re.search(r"@([A-Za-z0-9._]+)", unescape(title))
    return match.group(1) if match else None


def _ig_user(page: str) -> dict | None:
    """Walk application/json scripts for __bbox.xig_user_by_username."""
    for match in _IG_SCRIPT_JSON.finditer(page):
        if "xig_user_by_username" not in match.group(1):
            continue
        try:
            data = json.loads(match.group(1))
        except ValueError:
            continue
        stack = [data]
        while stack:
            obj = stack.pop()
            if isinstance(obj, dict):
                user = obj.get("xig_user_by_username")
                if isinstance(user, dict) and user.get("username"):
                    return user
                stack.extend(obj.values())
            elif isinstance(obj, list):
                stack.extend(obj)
    return None


# --- tiktok ------------------------------------------------------------------

_TT_HOSTS = ("www.tiktok.com", "tiktok.com")
_TT_PATH = re.compile(r"^/@([A-Za-z0-9._]{2,24})/?$")


def parse_profile_request(url: str) -> str | None:
    """Handle from an https TikTok profile URL, else None."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https":
        return None
    if (parts.hostname or "").lower() not in _TT_HOSTS:
        return None
    if parts.query or parts.fragment:
        return None
    match = _TT_PATH.fullmatch(parts.path)
    return match.group(1) if match else None


def render_profile(body: bytes, url: str) -> dict | None:
    """userInfo.{user,stats,statsV2} from a browser-rendered profile page.

    The island regex is tiktok_island's; this branch reads the profile
    scope key the homepage branch does not touch.
    """
    if parse_profile_request(url) is None:
        return None
    match = _tiktok_island._ISLAND.search(body.decode("utf-8", "replace"))
    if match is None:
        return None
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return None
    scope = data.get("__DEFAULT_SCOPE__") if isinstance(data, dict) else None
    if not isinstance(scope, dict):
        return None
    detail = scope.get("webapp.user-detail")
    if not isinstance(detail, dict):
        return None
    info = detail.get("userInfo")
    if not isinstance(info, dict):
        return None
    user = info.get("user")
    if not isinstance(user, dict) or not user.get("uniqueId"):
        return None
    stats = info.get("stats")
    stats_v2 = info.get("statsV2")
    return {
        "user": user,
        "stats": stats if isinstance(stats, dict) else {},
        "statsV2": stats_v2 if isinstance(stats_v2, dict) else {},
    }


def _exact(stats: dict, stats_v2: dict, key: str) -> tuple[int | None, str]:
    """Exact integer from statsV2, else the rounded stats shape, else None."""
    if stats_v2.get(key) is not None:
        container, label = stats_v2, "statsV2"
    else:
        container, label = stats, "stats"
    value = container.get(key)
    if isinstance(value, str):
        try:
            value = int(value)
        except ValueError:
            value = None
    if isinstance(value, bool) or not isinstance(value, int):
        value = None
    return value, f"webapp.user-detail.userInfo.{label}.{key}"


async def _tiktok(handle: str, port, body: bytes | None = None, instance: str | None = None) -> dict:
    profile_url = _profile_url("tiktok", handle)
    endpoint = f"https://www.tiktok.com/@{quote(handle, safe='')}"
    attempts: list[dict] = []
    auth_tier = "browser_render"
    if body is None:
        auth_tier = "unauth"
        status, body = await _fetch(port, endpoint)
        attempts.append({"endpoint": endpoint, "http_status": status})
        if status != 200 or not body:
            return _row(
                "tiktok", handle, profile_url, {},
                outcome="all_surfaces_failed", attempts=attempts,
                auth_tier=auth_tier,
                note="static GET serves a WAF challenge; render the island",
            )
    info = render_profile(body, endpoint)
    if info is None:
        return _row(
            "tiktok", handle, profile_url, {},
            outcome="all_surfaces_failed", attempts=attempts,
            auth_tier=auth_tier,
            note="no webapp.user-detail island in the response",
        )
    user, stats, stats_v2 = info["user"], info["stats"], info["statsV2"]
    ts = _now()
    status = 200
    surface = "island_browser_render"
    prefix = "webapp.user-detail.userInfo"
    followers, followers_key = _exact(stats, stats_v2, "followerCount")
    following, following_key = _exact(stats, stats_v2, "followingCount")
    posts_count, posts_key = _exact(stats, stats_v2, "videoCount")
    total_likes, likes_key = _exact(stats, stats_v2, "heart")
    values = {
        "handle": user.get("uniqueId"),
        "display_name": user.get("nickname"),
        "id": None if user.get("id") is None else str(user["id"]),
        "bio": user.get("signature"),
        "avatar_url": user.get("avatarLarger"),
        "followers": followers,
        "following": following,
        "posts_count": posts_count,
        "verified": user.get("verified"),
    }
    keys = {
        "handle": f"{prefix}.user.uniqueId",
        "display_name": f"{prefix}.user.nickname",
        "id": f"{prefix}.user.id",
        "bio": f"{prefix}.user.signature",
        "avatar_url": f"{prefix}.user.avatarLarger",
        "followers": followers_key,
        "following": following_key,
        "posts_count": posts_key,
        "verified": f"{prefix}.user.verified",
    }
    fields = _fields_from(values, keys, endpoint, ts, status, surface)
    for name, key, value in (
        ("total_likes", likes_key, total_likes),
        ("is_private", f"{prefix}.user.privateAccount", user.get("privateAccount")),
        ("created_at", f"{prefix}.user.createTime", user.get("createTime")),
    ):
        fields[name] = _field(value, endpoint, ts, status, surface, key)
    return _row(
        "tiktok", str(values["handle"] or handle), profile_url, fields,
        outcome="ok", attempts=attempts, auth_tier=auth_tier,
        raw={"stats": stats, "statsV2": stats_v2},
    )


# --- x -----------------------------------------------------------------------


def _grab(html: str, pattern: str, converter: Any = str):
    match = re.search(pattern, html)
    if match is None:
        return None
    try:
        return converter(match.group(1))
    except (TypeError, ValueError):
        return None


def _bool_token(value: str | None) -> bool | None:
    if value in ("!0", "true", "True"):
        return True
    if value in ("!1", "false", "False"):
        return False
    return None


def _x_profile_values(html: str) -> tuple[dict, dict]:
    """SSR profile object, degrading to meta tags when the script is gone."""
    meta = _og_meta(html)
    screen = _grab(html, r'screenName:"([^"]+)"')
    description = _grab(html, r'description:"([^"]*)"')
    avatar = _grab(html, r'avatarUrl:"([^"]+)"')
    meta_bio = meta.get("description") or meta.get("twitter:description")
    og_handle = _og_handle(meta.get("og:title", ""))
    values = {
        "handle": screen or og_handle,
        "display_name": _grab(html, r'name:"([^"]*)"'),
        "id": _grab(html, r'restId:"(\d+)"'),
        "bio": description if description else meta_bio,
        "avatar_url": avatar or meta.get("og:image"),
        "followers": _grab(html, r"followers:(\d+)", int),
        "following": _grab(html, r"following:(\d+)", int),
        "posts_count": _grab(html, r"tweets:(\d+)", int),
        "verified": _bool_token(_grab(html, r"isBlueVerified:(!0|!1|true|false)")),
    }
    keys = {
        "handle": "ssr.screenName" if screen else "og:title.handle",
        "display_name": "ssr.name",
        "id": "ssr.restId",
        "bio": "ssr.description" if description else "meta[name=description]",
        "avatar_url": "ssr.avatarUrl" if avatar else (
            "og:image" if meta.get("og:image") else "absent:no-key"
        ),
        "followers": "ssr.followers",
        "following": "ssr.following",
        "posts_count": "ssr.tweets",
        "verified": "ssr.isBlueVerified",
    }
    return values, keys


async def _x(handle: str, port, body: bytes | None = None, instance: str | None = None) -> dict:
    profile_url = _profile_url("x", handle)
    endpoint = f"https://x.com/{quote(handle, safe='')}"
    status, page = await _fetch(port, endpoint)
    attempts = [{"endpoint": endpoint, "http_status": status}]
    if status != 200 or not page:
        return _row(
            "x", handle, profile_url, {}, outcome="all_surfaces_failed",
            attempts=attempts,
        )
    html = page.decode("utf-8", "replace")
    ts = _now()
    values, keys = _x_profile_values(html)
    fields = _fields_from(values, keys, endpoint, ts, status, "profile_ssr")
    location = _grab(html, r'location:"([^"]*)"')
    protected = _grab(html, r'"protected":(true|false)')
    for name, key, value in (
        ("location", "ssr.location", location or None),
        ("created_at", "meta[name=twitter:data2]", _grab(
            html, r'twitter:data2" content="([^"]*)"'
        )),
        ("is_private", "ssr.protected", _bool_token(protected)),
    ):
        fields[name] = _field(value, endpoint, ts, status, "profile_ssr", key)
    return _row(
        "x", str(values["handle"] or handle), profile_url, fields,
        outcome="ok", attempts=attempts,
    )


# --- codeberg / gitlab -------------------------------------------------------

_CB_USER = "https://codeberg.org/api/v1/users/{login}"
_GL_USERS = "https://gitlab.com/api/v4/users?username={login}"


async def _codeberg(handle: str, port, body: bytes | None = None, instance: str | None = None) -> dict:
    profile_url = _profile_url("codeberg", handle)
    endpoint = _CB_USER.format(login=quote(handle, safe=""))
    status, raw = await _fetch(port, endpoint)
    attempts = [{"endpoint": endpoint, "http_status": status}]
    note = None
    if status == 403:
        note = "Codeberg 403s Chrome/131; call through git_port(firefox=True)"
    if status == 200 and raw:
        try:
            user = json.loads(raw)
        except ValueError:
            user = None
        login = None
        if isinstance(user, dict):
            login = user.get("login") or user.get("username")
        if isinstance(user, dict) and login:
            ts = _now()
            values = {
                "handle": login,
                "display_name": user.get("full_name"),
                "id": None if user.get("id") is None else str(user["id"]),
                "bio": user.get("description"),
                "avatar_url": user.get("avatar_url"),
                "followers": user.get("followers_count"),
                "following": user.get("following_count"),
                "posts_count": None,
                "verified": None,
            }
            keys = {
                "handle": "users[].login",
                "display_name": "users[].full_name",
                "id": "users[].id",
                "bio": "users[].description",
                "avatar_url": "users[].avatar_url",
                "followers": "users[].followers_count",
                "following": "users[].following_count",
                "posts_count": "absent:no-key",
                "verified": "absent:no-key",
            }
            fields = _fields_from(values, keys, endpoint, ts, status, "user_obj")
            website = str(user.get("website") or "").strip()
            for name, key, value in (
                ("location", "users[].location", user.get("location") or None),
                ("created_at", "users[].created", user.get("created")),
                ("links", "users[].website", [website] if website else None),
            ):
                fields[name] = _field(value, endpoint, ts, status, "user_obj", key)
            return _row(
                "codeberg", str(login), profile_url, fields, outcome="ok",
                attempts=attempts, note=note,
            )
    return _row(
        "codeberg", handle, profile_url, {}, outcome="all_surfaces_failed",
        attempts=attempts, note=note,
    )


async def _gitlab(handle: str, port, body: bytes | None = None, instance: str | None = None) -> dict:
    profile_url = _profile_url("gitlab", handle)
    endpoint = _GL_USERS.format(login=quote(handle, safe=""))
    status, raw = await _fetch(port, endpoint)
    attempts = [{"endpoint": endpoint, "http_status": status}]
    if status == 200 and raw:
        try:
            listing = json.loads(raw)
        except ValueError:
            listing = None
        user = None
        if isinstance(listing, list):
            for candidate in listing:
                if isinstance(candidate, dict) and str(
                    candidate.get("username") or ""
                ).casefold() == handle.casefold():
                    user = candidate
                    break
            if user is None:
                user = next(
                    (c for c in listing if isinstance(c, dict) and c.get("username")),
                    None,
                )
        if isinstance(user, dict) and user.get("username"):
            ts = _now()
            values = {
                "handle": user.get("username"),
                "display_name": user.get("name"),
                "id": None if user.get("id") is None else str(user["id"]),
                "bio": None,
                "avatar_url": user.get("avatar_url"),
                "followers": None,
                "following": None,
                "posts_count": None,
                "verified": None,
            }
            keys = {
                "handle": "users[].username",
                "display_name": "users[].name",
                "id": "users[].id",
                "avatar_url": "users[].avatar_url",
            }
            fields = _fields_from(values, keys, endpoint, ts, status, "users_search")
            return _row(
                "gitlab", str(values["handle"]), profile_url, fields,
                outcome="ok", attempts=attempts,
                note="unauth list route carries no counts; a free PAT lane would",
            )
    return _row(
        "gitlab", handle, profile_url, {}, outcome="all_surfaces_failed",
        attempts=attempts,
    )


# --- bluesky / mastodon / telegram (S5 lanes) --------------------------------

_BSKY = "https://public.api.bsky.app/xrpc"
_TG_HOST = "https://t.me"


def _as_int(value):
    """Exact integer or None; abbreviated labels like \"2.5M\" become None."""
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _strip_html(value):
    if not isinstance(value, str):
        return value
    plain = unescape(re.sub(r"<[^>]+>", " ", value))
    return re.sub(r"\s+", " ", plain).strip() or None


async def _bluesky(
    handle: str, port, body: bytes | None = None, instance: str | None = None
) -> dict:
    profile_url = _profile_url("bluesky", handle)
    endpoint = f"{_BSKY}/app.bsky.actor.getProfile?actor={quote(handle, safe='')}"
    status, raw = await _fetch(port, endpoint)
    attempts = [{"endpoint": endpoint, "http_status": status}]
    if status == 200 and raw:
        try:
            profile = json.loads(raw)
        except ValueError:
            profile = None
        if isinstance(profile, dict) and (profile.get("handle") or profile.get("did")):
            ts = _now()
            verification = profile.get("verification")
            verified = None
            verified_key = "absent:getProfile.verification"
            if isinstance(verification, dict) and "verifiedStatus" in verification:
                verified = verification["verifiedStatus"] == "valid"
                verified_key = "getProfile.verification.verifiedStatus"
            values = {
                "handle": profile.get("handle") or handle,
                "display_name": profile.get("displayName"),
                "id": profile.get("did"),
                "bio": profile.get("description"),
                "avatar_url": profile.get("avatar"),
                "followers": profile.get("followersCount"),
                "following": profile.get("followsCount"),
                "posts_count": profile.get("postsCount"),
                "verified": verified,
            }
            keys = {
                "handle": ("getProfile.handle" if profile.get("handle") is not None
                           else "absent:getProfile.handle"),
                "display_name": "getProfile.displayName",
                "id": "getProfile.did",
                "bio": "getProfile.description",
                "avatar_url": "getProfile.avatar",
                "followers": "getProfile.followersCount",
                "following": "getProfile.followsCount",
                "posts_count": "getProfile.postsCount",
                "verified": verified_key,
            }
            fields = _fields_from(values, keys, endpoint, ts, status, "getProfile")
            created = profile.get("createdAt")
            fields["created_at"] = _field(
                created, endpoint, ts, status, "getProfile",
                ("getProfile.createdAt" if created is not None
                 else "absent:getProfile.createdAt"),
            )
            return _row(
                "bluesky", str(values["handle"]), profile_url, fields,
                outcome="ok", attempts=attempts,
            )
    return _row(
        "bluesky", handle, profile_url, {}, outcome="all_surfaces_failed",
        attempts=attempts,
    )


async def _mastodon(
    handle: str, port, body: bytes | None = None, instance: str | None = None
) -> dict:
    host = instance or "mastodon.social"
    profile_url = _profile_url("mastodon", handle, host)
    endpoint = (
        f"https://{host}/api/v1/accounts/lookup?acct={quote(handle, safe='')}"
    )
    status, raw = await _fetch(port, endpoint)
    attempts = [{"endpoint": endpoint, "http_status": status}]
    if status == 200 and raw:
        try:
            account = json.loads(raw)
        except ValueError:
            account = None
        if isinstance(account, dict) and (account.get("acct") or account.get("username")):
            ts = _now()
            values = {
                "handle": account.get("acct") or account.get("username"),
                "display_name": account.get("display_name"),
                "id": None if account.get("id") is None else str(account["id"]),
                "bio": _strip_html(account.get("note")),
                "avatar_url": account.get("avatar"),
                "followers": _as_int(account.get("followers_count")),
                "following": _as_int(account.get("following_count")),
                "posts_count": _as_int(account.get("statuses_count")),
                "verified": None,
            }
            keys = {
                "handle": "accounts[].acct",
                "display_name": "accounts[].display_name",
                "id": "accounts[].id",
                "bio": "accounts[].note",
                "avatar_url": "accounts[].avatar",
                "followers": "accounts[].followers_count",
                "following": "accounts[].following_count",
                "posts_count": "accounts[].statuses_count",
                "verified": "absent:no-key",
            }
            fields = _fields_from(values, keys, endpoint, ts, status, "accounts_lookup")
            created = account.get("created_at")
            fields["created_at"] = _field(
                created, endpoint, ts, status, "accounts_lookup",
                ("accounts[].created_at" if created is not None
                 else "absent:accounts[].created_at"),
            )
            return _row(
                "mastodon", str(values["handle"]), profile_url, fields,
                outcome="ok", attempts=attempts,
            )
    return _row(
        "mastodon", handle, profile_url, {}, outcome="all_surfaces_failed",
        attempts=attempts,
    )


def _tg_sel(name: str, tag: str = "*") -> str:
    return f'{tag}[contains(concat(" ",normalize-space(@class)," ")," {name} ")]'


def _tg_tree(raw: bytes):
    from lxml import html as lxml_html

    return lxml_html.fromstring(raw)


def _tg_text(node) -> str | None:
    parts = [t.strip() for t in node.itertext() if t and t.strip()]
    return "\n".join(parts) if parts else None


def _tg_first(tree, xpath_expr: str) -> str | None:
    found = tree.xpath(xpath_expr)
    if not found or not isinstance(found[0], str):
        return None
    return found[0].strip() or None


def _tg_counters(tree) -> dict:
    out = {}
    for node in tree.xpath(f'//{_tg_sel("tgme_channel_info_counter", "div")}'):
        label = _tg_first(
            node, f'.//{_tg_sel("counter_type", "span")}/text()'
        )
        value = _tg_first(
            node, f'.//{_tg_sel("counter_value", "span")}/text()'
        )
        if label:
            out[label] = value
    return out


async def _telegram(
    handle: str, port, body: bytes | None = None, instance: str | None = None
) -> dict:
    profile_url = _profile_url("telegram", handle)
    endpoint = f"{_TG_HOST}/s/{quote(handle, safe='')}"
    if body is not None:
        status, raw = 200, body
        attempts: list[dict] = []
    else:
        status, raw = await _fetch(port, endpoint)
        attempts = [{"endpoint": endpoint, "http_status": status}]
    if status == 200 and raw:
        try:
            tree = _tg_tree(raw)
        except Exception:  # noqa: BLE001 - a malformed page is a dead surface
            tree = None
        if tree is not None:
            ts = _now()
            title = _tg_first(
                tree, f'//{_tg_sel("tgme_channel_info_header_title", "div")}//span/text()'
            )
            username = _tg_first(
                tree, f'//{_tg_sel("tgme_channel_info_header_username", "div")}//a/text()'
            )
            bio_nodes = tree.xpath(
                f'//{_tg_sel("tgme_channel_info_description", "div")}'
            )
            bio = _tg_text(bio_nodes[0]) if bio_nodes else None
            avatars = tree.xpath(
                f'//{_tg_sel("tgme_page_photo_image", "*")}//img/@src'
            )
            avatar = avatars[0].strip() if avatars and avatars[0].strip() else None
            counters = _tg_counters(tree)
            verified_nodes = tree.xpath(
                f'//{_tg_sel("tgme_channel_info_header_labels", "div")}'
                f'//{_tg_sel("verified-icon", "i")}'
            )
            handle_value = (username.lstrip("@") if username else handle)
            subscribers = counters.get("subscribers")
            values = {
                "handle": handle_value,
                "display_name": title,
                "id": None,
                "bio": bio,
                "avatar_url": avatar,
                "followers": None,
                "following": None,
                "posts_count": None,
                "verified": True if verified_nodes else None,
            }
            keys = {
                "handle": ("tgme_channel_info_header_username" if username
                           else "absent:tgme_channel_info_header_username"),
                "display_name": ("tgme_channel_info_header_title" if title
                                 else "absent:tgme_channel_info_header_title"),
                "id": "absent:no-key",
                "bio": ("tgme_channel_info_description" if bio
                        else "absent:tgme_channel_info_description"),
                "avatar_url": ("tgme_page_photo_image.@src" if avatar
                               else "absent:tgme_page_photo_image"),
                # subscribers arrive abbreviated ("9.8M"): label only, count null
                "followers": ("rounded:tgme_channel_info_counter.subscribers" if subscribers
                              else "absent:tgme_channel_info_counter.subscribers"),
                "following": "absent:no-key",
                "posts_count": "absent:no-key",
                "verified": ("tgme_channel_info_header_labels.verified-icon"
                             if verified_nodes
                             else "absent:tgme_channel_info_header_labels"),
            }
            fields = _fields_from(values, keys, endpoint, ts, status, "tme_preview")
            for name in ("photos", "videos", "links"):
                raw_value = counters.get(name)
                fields[name] = _field(
                    _as_int(raw_value), endpoint, ts, status, "tme_preview",
                    (f"tgme_channel_info_counter.{name}" if raw_value is not None
                     else f"absent:tgme_channel_info_counter.{name}"),
                )
            fields["subscribers_label"] = _field(
                subscribers, endpoint, ts, status, "tme_preview",
                ("tgme_channel_info_counter.subscribers" if subscribers is not None
                 else "absent:tgme_channel_info_counter.subscribers"),
            )
            parsed = title is not None or bio is not None or bool(counters)
            return _row(
                "telegram", handle_value, profile_url, fields,
                outcome="ok" if parsed else "all_surfaces_failed",
                attempts=attempts,
            )
    return _row(
        "telegram", handle, profile_url, {}, outcome="all_surfaces_failed",
        attempts=attempts,
    )


# --- URL routing -------------------------------------------------------------

# Profile roots only: post, video, repo and tab sub-paths fall through to the
# normal page pipeline. Mastodon matches its default instance alone;
# shortcut: one instance, extend to a host list when another is needed.
_PROFILE_ROUTES = (
    ("github", ("github.com",), re.compile(r"^/([A-Za-z0-9-]{1,39})/?$")),
    ("instagram", ("instagram.com", "www.instagram.com"),
     re.compile(r"^/([A-Za-z0-9._]{1,30})/?$")),
    ("tiktok", _TT_HOSTS, _TT_PATH),
    ("x", ("x.com", "www.x.com", "twitter.com", "www.twitter.com"),
     re.compile(r"^/([A-Za-z0-9_]{1,15})/?$")),
    ("codeberg", ("codeberg.org",), re.compile(r"^/([A-Za-z0-9._-]{1,39})/?$")),
    ("gitlab", ("gitlab.com",), re.compile(r"^/([A-Za-z0-9._-]{1,255})/?$")),
    ("bluesky", ("bsky.app",), re.compile(r"^/profile/([A-Za-z0-9.:_-]{1,253})/?$")),
    ("mastodon", ("mastodon.social",), re.compile(r"^/@([A-Za-z0-9_]{1,64})/?$")),
    ("telegram", ("t.me",), re.compile(r"^/([A-Za-z0-9_]{4,32})/?$")),
)


def parse_social(url: str) -> tuple[str, str, str | None] | None:
    """(platform, handle, instance) for a supported profile URL, else None."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https" or parts.query or parts.fragment:
        return None
    host = (parts.hostname or "").lower()
    for platform, hosts, pattern in _PROFILE_ROUTES:
        if host not in hosts:
            continue
        match = pattern.fullmatch(parts.path)
        if match is not None:
            return platform, match.group(1), host if platform == "mastodon" else None
    return None


async def fetch_row(url: str, port=None, *, body: bytes | None = None) -> dict | None:
    """One profile row for a profile URL; None when the URL is not one.

    ``port`` defaults to git_port (Firefox for Codeberg, see there). ``body``
    skips the HTTP request on the TikTok island path.
    """
    parsed = parse_social(url)
    if parsed is None:
        return None
    platform, handle, instance = parsed
    if port is None:
        port = git_port(firefox=platform == "codeberg")
    return await fetch_profile(platform, handle, port, body=body, instance=instance)

