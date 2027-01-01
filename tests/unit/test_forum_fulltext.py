"""Forum routes must return the whole discussion, not just the shell."""
import json


def test_stackoverflow_answers_are_part_of_question_document(monkeypatch):
    from crawl.adapters import stackoverflow as so_api

    url = "https://stackoverflow.com/questions/11227809/why-sorted-is-faster"
    question = {
        "items": [{
            "question_id": 11227809,
            "link": url,
            "title": "Why sorted?",
            "body": "<p>QUESTION_MARKER branch prediction question body</p>",
        }]
    }
    answers = {
        "items": [{
            "body": "<p>ANSWER_MARKER avoiding the cost of branch prediction</p>"
        }]
    }

    def fake_get(target, timeout):
        payload = answers if "/answers?" in target else question
        return json.dumps(payload).encode(), 200

    monkeypatch.setattr(so_api, "_get", fake_get)
    text = so_api.fetch_text(url, timeout=5)
    assert text and "QUESTION_MARKER" in text
    assert "ANSWER_MARKER" in text


def test_hackernews_comments_are_part_of_item_document(monkeypatch):
    from crawl.adapters import hackernews as hn_api

    url = "https://news.ycombinator.com/item?id=34665272"

    def fake_get(target, timeout):
        item_id = target.rsplit("/", 1)[-1].removesuffix(".json")
        if item_id == "34665272":
            payload = {
                "id": 34665272, "title": "Longer", "by": "alice",
                "score": 5, "descendants": 2, "kids": [11, 12],
            }
        else:
            payload = {
                "id": int(item_id),
                "text": f"COMMENT_MARKER_{item_id} " + "comment prose " * 8,
            }
        return json.dumps(payload).encode(), 200

    monkeypatch.setattr(hn_api, "_get", fake_get)
    text = hn_api.fetch_text(url, timeout=5)
    assert text and "COMMENT_MARKER_11" in text
    assert "COMMENT_MARKER_12" in text


def test_hackernews_nested_replies_are_part_of_item_document(monkeypatch):
    from crawl.adapters import hackernews as hn_api

    url = "https://news.ycombinator.com/item?id=999"

    def fake_get(target, timeout):
        item_id = target.rsplit("/", 1)[-1].removesuffix(".json")
        if item_id == "999":
            payload = {"id": 999, "title": "Thread", "kids": [11]}
        elif item_id == "11":
            payload = {"id": 11, "text": "TOP_MARKER " + "prose " * 10, "kids": [12]}
        else:
            payload = {"id": 12, "text": "REPLY_MARKER " + "prose " * 10}
        return json.dumps(payload).encode(), 200

    monkeypatch.setattr(hn_api, "_get", fake_get)
    text = hn_api.fetch_text(url, timeout=5)
    assert text and "TOP_MARKER" in text and "REPLY_MARKER" in text


def test_hackernews_lane_shares_the_crawl_deadline(monkeypatch):
    # The comment tree fetches ~36 API batches for a big thread; a fixed 10s
    # deadline under-carried the discussion (36K of 69K chars on a real
    # 290-comment thread). The lane must get the shared crawl deadline. The
    # API lane fires before any origin fetch for HN URLs, so the mocked
    # fetch_text is the only network the crawl touches.
    import asyncio

    from crawl import api as api_mod
    from crawl.adapters import hackernews as hn_api
    from crawl.schema import CrawlRequest

    seen_timeouts: list[float] = []

    def fake_fetch(url, *, timeout=10.0):
        seen_timeouts.append(timeout)
        return "Hacker News story 999 is titled Thread. " + "comment prose " * 20

    monkeypatch.setattr(hn_api, "fetch_text", fake_fetch)

    req = CrawlRequest(
        schema_version=1,
        url="https://news.ycombinator.com/item?id=999",
        request_id="hn-deadline",
        cache_mode="bypass",
    )
    result = asyncio.run(api_mod.crawl(req))
    assert result.status == "ok"
    assert seen_timeouts, "hn lane never fired"
    assert seen_timeouts[0] >= 25.0, (
        f"hn lane got {seen_timeouts[0]}s of the deadline; big threads under-carry"
    )


def test_discourse_renders_every_post_without_a_4k_cut():
    from crawl.adapters import discourse

    long_body = "x" * 5000
    topic = {
        "id": 1,
        "title": "Topic title",
        "post_stream": {
            "posts": [
                {"cooked": f"<p>POST{i}_MARKER {long_body}</p>"} for i in range(10)
            ]
        },
    }
    text = discourse.render(topic)
    assert text.count("_MARKER") == 10
    assert long_body in text


def test_discourse_route_covers_rust_internals_and_osm_community():
    from crawl.adapters import discourse

    assert discourse.parse_topic(
        "https://internals.rust-lang.org/t/safety/24418"
    ) == ("internals.rust-lang.org", "24418")
    assert discourse.parse_topic(
        "https://community.openstreetmap.org/t/name-de/142456"
    ) == ("community.openstreetmap.org", "142456")
    assert discourse.parse_topic("https://evil.example/t/x/24418") is None


def test_result_text_cap_is_env_overridable(monkeypatch):
    from crawl import pipeline

    monkeypatch.setenv("CRAWL_TEXT_CAP_CHARS", "1000000")
    assert pipeline._cap_trace_text("x" * 300000) == "x" * 300000
    monkeypatch.delenv("CRAWL_TEXT_CAP_CHARS")
    assert pipeline._cap_trace_text("x" * 300000) == "x" * 250000


def test_stackoverflow_question_matches_across_www_host():
    from crawl.adapters.stackoverflow import _matches

    item = {"question_id": "123", "link": "https://stackoverflow.com/questions/123/slug"}
    assert _matches(item, "123", "slug", "https://www.stackoverflow.com/questions/123/slug")
    assert not _matches(item, "123", "slug", "https://serverfault.com/questions/123/slug")
