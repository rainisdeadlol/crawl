"""Unified social profile adapter: provenance schema, kill switches, GitHub lane.

Fixtures are recorded response bodies (see crawl/fixtures/social_profile/
manifest.json). No test performs a network call.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from crawl.schema import FetchRecord, PortError

FIXTURES = Path(__file__).resolve().parents[2] / "crawl" / "fixtures" / "social_profile"

FIELD_KEYS = {
    "value", "source_endpoint", "fetched_at", "http_status",
    "surface", "parser", "source_key",
}


class StubPort:
    """url -> (status, body), or a queue of those for repeated URLs."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    async def fetch(self, url):
        self.calls.append(url)
        entry = self.responses.get(url)
        if entry is None:
            raise PortError(f"no stub response for {url}")
        if isinstance(entry, list):
            if not entry:
                raise PortError(f"stub queue exhausted for {url}")
            entry = entry.pop(0)
        status, body = entry
        return FetchRecord(url=url, status=status, body=body, final_url=url)


class RefusePort:
    def __init__(self):
        self.calls = []

    async def fetch(self, url):
        self.calls.append(url)
        raise AssertionError(f"kill switch leaked a request to {url}")


def fixture(name):
    return (FIXTURES / name).read_bytes()


def assert_provenance(row, platform):
    assert row["platform"] == platform
    assert isinstance(row["handle"], str) and row["handle"]
    assert row["profile_url"].startswith("https://")
    assert row["observed_at"].endswith("Z")
    for name, field in row["fields"].items():
        assert set(field) == FIELD_KEYS, (name, sorted(field))
        assert field["source_endpoint"].startswith("https://")
        assert field["fetched_at"].endswith("Z")
        assert isinstance(field["http_status"], int)
        assert field["surface"]
        assert field["parser"]
        assert field["source_key"]
        # absent-key provenance may only ever carry null, never a made-up 0
        if field["source_key"].startswith("absent:"):
            assert field["value"] is None, name


RATE_URL = "https://api.github.com/rate_limit"
USER_URL = "https://api.github.com/users/user-india"


def test_github_row_ships_provenance_bound_fields():
    asyncio.run(_test_github_row_ships_provenance_bound_fields())


async def _test_github_row_ships_provenance_bound_fields():
    from crawl.adapters.social_profile import fetch_profile

    port = StubPort({
        RATE_URL: (200, fixture("github_rate_limit.json")),
        USER_URL: (200, fixture("github_user-india.json")),
    })
    row = await fetch_profile("github", "user-india", port)

    assert row["outcome"] == "ok"
    assert_provenance(row, "github")
    assert row["fields"]["followers"]["value"] == 333987
    assert row["fields"]["followers"]["source_key"] == "users[].followers"
    assert row["fields"]["following"]["value"] == 0  # real zero, from the body
    assert row["fields"]["posts_count"]["value"] == 13
    assert row["fields"]["display_name"]["value"] == "India User"
    assert row["fields"]["bio"]["value"] is None
    # GitHub has no verified field: provenance says so, the value stays null
    assert row["fields"]["verified"]["source_key"] == "absent:no-key"
    assert row["fields"]["verified"]["value"] is None
    assert row["rate"] == {"limit": 60, "remaining": 52, "reset": 1796494058}
    assert port.calls == [RATE_URL, USER_URL]


def test_github_rate_exhausted_never_spends_a_request():
    asyncio.run(_test_github_rate_exhausted_never_spends_a_request())


async def _test_github_rate_exhausted_never_spends_a_request():
    from crawl.adapters.social_profile import fetch_profile

    exhausted = json.dumps({"rate": {"limit": 60, "remaining": 0, "reset": 1796494058}})
    port = StubPort({RATE_URL: (200, exhausted.encode())})
    row = await fetch_profile("github", "user-india", port)

    assert row["outcome"] == "rate_limited"
    assert row["fields"] == {}
    assert row["rate"]["remaining"] == 0
    assert port.calls == [RATE_URL]


def test_github_missing_count_is_null_not_zero():
    asyncio.run(_test_github_missing_count_is_null_not_zero())


async def _test_github_missing_count_is_null_not_zero():
    from crawl.adapters.social_profile import fetch_profile

    user = json.loads(fixture("github_user-india.json"))
    del user["followers"]
    port = StubPort({
        RATE_URL: (200, fixture("github_rate_limit.json")),
        USER_URL: (200, json.dumps(user).encode()),
    })
    row = await fetch_profile("github", "user-india", port)

    field = row["fields"]["followers"]
    assert field["value"] is None
    assert not field["value"] == 0
    assert_provenance(row, "github")


def test_github_empty_body_is_a_failed_fetch():
    asyncio.run(_test_github_empty_body_is_a_failed_fetch())


async def _test_github_empty_body_is_a_failed_fetch():
    from crawl.adapters.social_profile import fetch_profile

    port = StubPort({
        RATE_URL: (200, fixture("github_rate_limit.json")),
        USER_URL: (200, b""),
    })
    row = await fetch_profile("github", "user-india", port)

    assert row["outcome"] == "all_surfaces_failed"
    assert row["fields"] == {}
    assert row["attempts"][-1] == {"endpoint": USER_URL, "http_status": 200}


def test_github_kill_switch_blocks_all_requests(monkeypatch):
    asyncio.run(_test_github_kill_switch_blocks_all_requests(monkeypatch))


async def _test_github_kill_switch_blocks_all_requests(monkeypatch):
    from crawl.adapters.social_profile import fetch_profile

    monkeypatch.setenv("CRAWL_SOCIAL_GITHUB", "0")
    port = RefusePort()
    row = await fetch_profile("github", "user-india", port)

    assert row["outcome"] == "disabled"
    assert row["fields"] == {}
    assert port.calls == []


# --- instagram ---------------------------------------------------------------

IG_URL = "https://www.instagram.com/user_juliet/"


def test_instagram_row_ships_bbox_fields():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        port = StubPort({IG_URL: (200, fixture("ig_profile_user_juliet_island.html"))})
        row = await fetch_profile("instagram", "user_juliet", port)
        assert row["outcome"] == "ok"
        assert_provenance(row, "instagram")
        assert row["fields"]["followers"]["value"] == 104244192
        assert row["fields"]["followers"]["source_key"] == (
            "__bbox.xig_user_by_username.follower_count"
        )
        assert row["fields"]["following"]["value"] == 91
        assert row["fields"]["posts_count"]["value"] == 5040
        # all_media_count is null in the body, so post count comes from og
        assert row["fields"]["posts_count"]["source_endpoint"] == IG_URL
        assert row["fields"]["verified"]["value"] is True
        assert row["fields"]["bio"]["value"].startswith("Making the seemingly")
        assert row["fields"]["is_private"]["value"] is False
        assert len(row["fields"]["links"]["value"]) == 5
        assert port.calls == [IG_URL]

    asyncio.run(run())


def test_instagram_og_only_never_stores_abbreviated_counts():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        body = fixture("ig_profile_user_juliet_island.html").decode()
        og_only = "\n".join(
            line for line in body.splitlines()
            if not line.lstrip().startswith("<script")
        ).encode()
        port = StubPort({IG_URL: (200, og_only)})
        row = await fetch_profile("instagram", "user_juliet", port)

        assert row["outcome"] == "ok"
        # "104M Followers" is round-trip evidence only, never a stored count
        assert row["fields"]["followers"]["value"] is None
        assert row["fields"]["following"]["value"] is None
        assert row["fields"]["followers"]["source_key"] == "absent:no-key"
        assert row["fields"]["posts_count"]["value"] == 5040  # exact in og
        assert row["fields"]["handle"]["value"] == "user_juliet"
        assert row["fields"]["avatar_url"]["value"].startswith("https://")
        assert_provenance(row, "instagram")

    asyncio.run(run())


def test_instagram_dead_page_returns_empty_row_not_an_error():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        port = StubPort({IG_URL: (404, b"<html>login shell</html>")})
        row = await fetch_profile("instagram", "user_juliet", port)

        assert row["outcome"] == "all_surfaces_failed"
        assert row["fields"] == {}
        assert row["attempts"] == [{"endpoint": IG_URL, "http_status": 404}]

    asyncio.run(run())


def test_instagram_kill_switch_blocks_all_requests(monkeypatch):
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        monkeypatch.setenv("CRAWL_SOCIAL_INSTAGRAM", "0")
        port = RefusePort()
        row = await fetch_profile("instagram", "user_juliet", port)

        assert row["outcome"] == "disabled"
        assert row["fields"] == {}
        assert port.calls == []

    asyncio.run(run())


# --- tiktok ------------------------------------------------------------------

TT_ISLAND_URL = "https://www.tiktok.com/@user_charlie"
TT_CHALLENGE_URL = TT_ISLAND_URL


def test_tiktok_profile_url_and_island_render():
    from crawl.adapters.social_profile import parse_profile_request, render_profile

    assert parse_profile_request("https://www.tiktok.com/@user_charlie") == "user_charlie"
    assert parse_profile_request("https://tiktok.com/@user_charlie/") == "user_charlie"
    assert parse_profile_request("https://www.tiktok.com/explore") is None
    assert parse_profile_request("http://www.tiktok.com/@user_charlie") is None
    assert parse_profile_request("https://evil.example/@user_charlie") is None

    info = render_profile(fixture("tiktok_island_user_charlie.html"), TT_ISLAND_URL)
    assert info is not None
    assert info["user"]["uniqueId"] == "user_charlie"
    assert info["stats"]["followerCount"] == 97500000
    assert info["statsV2"]["followerCount"] == "97463998"


def test_tiktok_row_stores_exact_counts_and_both_stat_shapes():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        port = StubPort({})  # rendered body means no HTTP request
        row = await fetch_profile(
            "tiktok", "tiktok", port,
            body=fixture("tiktok_island_user_charlie.html"),
        )

        assert row["outcome"] == "ok"
        assert row["auth_tier"] == "browser_render"
        assert_provenance(row, "tiktok")
        assert row["fields"]["followers"]["value"] == 97463998  # exact, statsV2
        assert row["fields"]["followers"]["source_key"].endswith(
            "statsV2.followerCount"
        )
        assert row["fields"]["following"]["value"] == 2
        assert row["fields"]["posts_count"]["value"] == 1525
        assert row["fields"]["total_likes"]["value"] == 471318214
        assert row["fields"]["verified"]["value"] is True
        assert row["fields"]["created_at"]["value"] == 1425144149
        # rounded stats and exact statsV2 both ship; neither is silently dropped
        assert row["raw"]["stats"]["followerCount"] == 97500000
        assert row["raw"]["statsV2"]["followerCount"] == "97463998"
        assert port.calls == []

    asyncio.run(run())


def test_tiktok_static_page_is_a_failed_fetch_not_an_empty_profile():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        challenge = b'<html><head><title>Just a moment</title></head></html>'
        port = StubPort({TT_CHALLENGE_URL: (200, challenge)})
        row = await fetch_profile("tiktok", "user_charlie", port)

        assert row["outcome"] == "all_surfaces_failed"
        assert row["fields"] == {}
        assert row["auth_tier"] == "unauth"
        assert row["attempts"] == [
            {"endpoint": TT_CHALLENGE_URL, "http_status": 200}
        ]

    asyncio.run(run())


def test_tiktok_kill_switch_blocks_all_requests(monkeypatch):
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        monkeypatch.setenv("CRAWL_SOCIAL_TIKTOK", "0")
        port = RefusePort()
        row = await fetch_profile(
            "tiktok", "tiktok", port, body=fixture("tiktok_island_user_charlie.html")
        )

        assert row["outcome"] == "disabled"
        assert row["fields"] == {}
        assert port.calls == []

    asyncio.run(run())


# --- x -----------------------------------------------------------------------

X_PROFILE_URL = "https://x.com/user_delta"


def test_x_profile_ssr_row():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        port = StubPort({X_PROFILE_URL: (200, fixture("x_profile_user_delta_trimmed.html"))})
        row = await fetch_profile("x", "user_delta", port)

        assert row["outcome"] == "ok"
        assert_provenance(row, "x")
        assert row["fields"]["followers"]["value"] == 12424179
        assert row["fields"]["followers"]["source_key"] == "ssr.followers"
        assert row["fields"]["following"]["value"] == 3
        assert row["fields"]["posts_count"]["value"] == 31283  # exact, not 31.3K
        assert row["fields"]["bio"]["value"] == "no state is the best state"
        assert row["fields"]["verified"]["value"] is True
        assert row["fields"]["created_at"]["value"] == "March 2006"
        assert row["fields"]["avatar_url"]["value"].startswith("https://")

    asyncio.run(run())


def test_x_og_only_does_not_store_abbreviated_post_count():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        body = fixture("x_profile_user_delta_trimmed.html").decode()
        meta_only = "\n".join(
            line for line in body.splitlines() if not line.lstrip().startswith("<script")
        ).encode()
        port = StubPort({X_PROFILE_URL: (200, meta_only)})
        row = await fetch_profile("x", "user_delta", port)

        assert row["outcome"] == "ok"
        assert row["fields"]["handle"]["value"] == "user_delta"
        assert row["fields"]["bio"]["value"] == "no state is the best state"
        # twitter:data1 is "31.3K", abbreviated: null, never 31300
        assert row["fields"]["posts_count"]["value"] is None
        assert row["fields"]["followers"]["value"] is None
        assert_provenance(row, "x")

    asyncio.run(run())


def test_x_kill_switch_blocks_profile_and_tweet_requests(monkeypatch):
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        monkeypatch.setenv("CRAWL_SOCIAL_X", "0")
        port = RefusePort()
        profile = await fetch_profile("x", "user_delta", port)

        assert profile["outcome"] == "disabled"
        assert port.calls == []

    asyncio.run(run())


# --- codeberg / gitlab -------------------------------------------------------

CB_URL = "https://codeberg.org/api/v1/users/user_bravo"
GL_URL = "https://gitlab.com/api/v4/users?username=gitlab"


def test_codeberg_full_user_row():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        port = StubPort({CB_URL: (200, fixture("codeberg_user_bravo_ff.json"))})
        row = await fetch_profile("codeberg", "user_bravo", port)

        assert row["outcome"] == "ok"
        assert_provenance(row, "codeberg")
        assert row["fields"]["followers"]["value"] == 558
        assert row["fields"]["followers"]["source_key"] == "users[].followers_count"
        assert row["fields"]["following"]["value"] == 0  # measured zero
        assert row["fields"]["display_name"]["value"] == "user_bravo"
        assert row["fields"]["bio"]["value"].startswith("Codeberg is a non-profit")
        assert row["fields"]["location"]["value"] == "distributed"
        assert row["fields"]["created_at"]["value"] == "2022-01-09T23:34:52+01:00"
        assert row["fields"]["links"]["value"] == ["https://codeberg.org"]
        # no user-level repo count on this surface: null, not a guessed 0
        assert row["fields"]["posts_count"]["value"] is None
        assert row["fields"]["verified"]["source_key"] == "absent:no-key"

    asyncio.run(run())


def test_codeberg_chrome_ua_is_a_graceful_failure():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        port = StubPort({CB_URL: (403, fixture("codeberg_user_bravo_chrome.txt"))})
        row = await fetch_profile("codeberg", "user_bravo", port)

        assert row["outcome"] == "all_surfaces_failed"
        assert row["fields"] == {}
        assert row["attempts"] == [{"endpoint": CB_URL, "http_status": 403}]

    asyncio.run(run())


def test_gitlab_unauth_row_reports_shallow_fields_as_null():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        port = StubPort({GL_URL: (200, fixture("gitlab_users_search.json"))})
        row = await fetch_profile("gitlab", "gitlab", port)

        assert row["outcome"] == "ok"
        assert row["auth_tier"] == "unauth"
        assert_provenance(row, "gitlab")
        assert row["fields"]["handle"]["value"] == "gitlab"
        assert row["fields"]["display_name"]["value"] == "GitLab"
        assert row["fields"]["id"]["value"] == "397121"
        assert row["fields"]["avatar_url"]["value"].startswith("https://")
        # unauth list route carries no counts: null, never fabricated zeros
        for name in ("followers", "following", "posts_count", "verified"):
            assert row["fields"][name]["value"] is None
            assert row["fields"][name]["source_key"] == "absent:no-key"

    asyncio.run(run())


def test_codeberg_and_gitlab_kill_switches(monkeypatch):
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        monkeypatch.setenv("CRAWL_SOCIAL_CODEBERG", "0")
        monkeypatch.setenv("CRAWL_SOCIAL_GITLAB", "0")
        port = RefusePort()
        codeberg = await fetch_profile("codeberg", "user_bravo", port)
        gitlab = await fetch_profile("gitlab", "gitlab", port)

        assert codeberg["outcome"] == "disabled"
        assert gitlab["outcome"] == "disabled"
        assert port.calls == []

    asyncio.run(run())


# --- bluesky -----------------------------------------------------------------

BSKY = "https://public.api.bsky.app/xrpc"


def test_bluesky_profile_row_ships_full_provenance():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        url = f"{BSKY}/app.bsky.actor.getProfile?actor=user_echo.com"
        port = StubPort({url: (200, fixture("bsky_profile_user_echo.json"))})
        row = await fetch_profile("bluesky", "user_echo.com", port)

        assert row["outcome"] == "ok"
        assert_provenance(row, "bluesky")
        assert row["profile_url"] == "https://bsky.app/profile/user_echo.com"
        assert row["fields"]["followers"]["value"] == 310255
        assert row["fields"]["followers"]["source_key"] == "getProfile.followersCount"
        assert row["fields"]["following"]["value"] == 725
        assert row["fields"]["posts_count"]["value"] == 40696
        assert row["fields"]["bio"]["value"] == "CTO at Bluesky. Not a nerd."
        assert row["fields"]["id"]["value"] == "did:plc:ragtjsm2j2vknwkz3zp4oxrd"
        assert row["fields"]["display_name"]["value"] == "P(aul) Frazee"
        assert row["fields"]["created_at"]["value"] == "2022-11-17T00:35:16.391Z"
        assert row["fields"]["verified"]["value"] is True
        assert row["fields"]["verified"]["source_key"] == (
            "getProfile.verification.verifiedStatus"
        )

    asyncio.run(run())


def test_bluesky_kill_switch_covers_profile_and_feed(monkeypatch):
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        monkeypatch.setenv("CRAWL_SOCIAL_BLUESKY", "0")
        port = RefusePort()
        profile = await fetch_profile("bluesky", "user_echo.com", port)

        assert profile["outcome"] == "disabled"
        assert port.calls == []

    asyncio.run(run())


# --- mastodon ----------------------------------------------------------------

MASTO = "https://mastodon.social"
MASTO_LOOKUP = f"{MASTO}/api/v1/accounts/lookup?acct=Gargron"


def test_mastodon_profile_row_strips_note_html():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        port = StubPort({MASTO_LOOKUP: (200, fixture("masto_lookup_user_alpha.json"))})
        row = await fetch_profile("mastodon", "Gargron", port)

        assert row["outcome"] == "ok"
        assert_provenance(row, "mastodon")
        assert row["profile_url"] == "https://mastodon.social/@Gargron"
        assert row["fields"]["handle"]["value"] == "Gargron"
        assert row["fields"]["display_name"]["value"] == "Alpha User"
        assert row["fields"]["followers"]["value"] == 381843
        assert row["fields"]["following"]["value"] == 770
        assert row["fields"]["posts_count"]["value"] == 83034
        bio = row["fields"]["bio"]["value"]
        assert "<" not in bio and "&amp;" not in bio
        assert "Strategy & Product Advisor" in bio
        assert row["fields"]["verified"]["value"] is None
        assert row["fields"]["verified"]["source_key"] == "absent:no-key"
        assert row["fields"]["created_at"]["value"] == "2016-03-16T00:00:00.000Z"

    asyncio.run(run())


def test_mastodon_instance_is_parameterized():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        url = "https://hachyderm.io/api/v1/accounts/lookup?acct=user_golf"
        port = StubPort({url: (200, fixture("masto_lookup_user_golf_hachyderm.json"))})
        row = await fetch_profile("mastodon", "user_golf", port, instance="hachyderm.io")

        assert row["outcome"] == "ok"
        assert row["handle"] == "user_golf"
        assert row["fields"]["followers"]["source_endpoint"] == url
        assert row["fields"]["followers"]["value"] == 0  # suspended account, measured
        assert row["profile_url"] == "https://hachyderm.io/@user_golf"

    asyncio.run(run())


def test_mastodon_kill_switch_covers_every_call(monkeypatch):
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        monkeypatch.setenv("CRAWL_SOCIAL_MASTODON", "0")
        port = RefusePort()
        profile = await fetch_profile("mastodon", "Gargron", port)

        assert profile["outcome"] == "disabled"
        assert port.calls == []

    asyncio.run(run())


# --- telegram ----------------------------------------------------------------

TG_P1 = "https://t.me/s/user_hotel"


def test_telegram_profile_row_ships_exact_and_rounded_counters():
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        port = StubPort({TG_P1: (200, fixture("telegram_user_hotel_p1.html"))})
        row = await fetch_profile("telegram", "user_hotel", port)

        assert row["outcome"] == "ok"
        assert_provenance(row, "telegram")
        assert row["profile_url"] == "https://t.me/user_hotel"
        assert row["fields"]["display_name"]["value"] == "Pavel Hotel User"
        assert "Founder/CEO" in row["fields"]["bio"]["value"]
        assert row["fields"]["avatar_url"]["value"].startswith("https://")
        assert row["fields"]["verified"]["value"] is True
        # 9.8M is abbreviated: null count plus the raw label, never 9800000
        assert row["fields"]["followers"]["value"] is None
        assert row["fields"]["followers"]["source_key"] == (
            "rounded:tgme_channel_info_counter.subscribers"
        )
        assert row["fields"]["subscribers_label"]["value"] == "9.8M"
        assert row["fields"]["photos"]["value"] == 107
        assert row["fields"]["videos"]["value"] == 47
        assert row["fields"]["links"]["value"] == 207
        assert row["fields"]["posts_count"]["source_key"] == "absent:no-key"

    asyncio.run(run())


def test_telegram_kill_switch_covers_profile_and_posts(monkeypatch):
    async def run():
        from crawl.adapters.social_profile import fetch_profile

        monkeypatch.setenv("CRAWL_SOCIAL_TELEGRAM", "0")
        port = RefusePort()
        profile = await fetch_profile("telegram", "user_hotel", port)

        assert profile["outcome"] == "disabled"
        assert port.calls == []

    asyncio.run(run())


def test_parse_social_routes_profile_roots():
    from crawl.adapters.social_profile import parse_social

    cases = {
        "https://github.com/user-india": ("github", "user-india", None),
        "https://www.instagram.com/user_juliet/": ("instagram", "user_juliet", None),
        "https://www.tiktok.com/@scout2015": ("tiktok", "scout2015", None),
        "https://x.com/user_delta": ("x", "user_delta", None),
        "https://twitter.com/user_delta": ("x", "user_delta", None),
        "https://codeberg.org/forgejo": ("codeberg", "forgejo", None),
        "https://gitlab.com/inkscape": ("gitlab", "inkscape", None),
        "https://bsky.app/profile/bsky.app": ("bluesky", "bsky.app", None),
        "https://mastodon.social/@Gargron": ("mastodon", "Gargron", "mastodon.social"),
        "https://t.me/user_hotel": ("telegram", "user_hotel", None),
    }
    for url, expected in cases.items():
        assert parse_social(url) == expected, url


def test_parse_social_rejects_posts_and_non_profile_urls():
    from crawl.adapters.social_profile import parse_social

    for url in (
        "https://x.com/jack/status/20",
        "https://github.com/user-india/linux",
        "https://www.tiktok.com/@scout2015/video/712345",
        "https://bsky.app/profile/bsky.app/post/abc",
        "http://github.com/user-india",
        "https://github.com/user-india?tab=repositories",
        "https://example.com/user-india",
    ):
        assert parse_social(url) is None, url


def test_fetch_row_routes_a_profile_url_through_the_port():
    async def run():
        from crawl.adapters.social_profile import fetch_row

        port = StubPort({
            RATE_URL: (200, fixture("github_rate_limit.json")),
            USER_URL: (200, fixture("github_user-india.json")),
        })
        row = await fetch_row("https://github.com/user-india", port)

        assert row is not None
        assert row["platform"] == "github"
        assert row["fields"]["followers"]["value"] == 333987
        assert port.calls == [RATE_URL, USER_URL]
        assert await fetch_row("https://example.com/", port) is None

    asyncio.run(run())

