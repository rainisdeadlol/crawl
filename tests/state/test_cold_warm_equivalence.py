import asyncio

from crawl.adapters.extract import TrafilaturaExtractPort
from crawl.api import crawl as api_crawl
from crawl.schema import ExtractRecord


def test_repeated_calls_are_equivalent(local_page, make_request):
    # bypass: both calls must run the real extraction. Under read_write the
    # second call replays the result cache (correctness covered in
    # tests/unit/test_result_cache.py), which would make this assert vacuous.
    first = asyncio.run(api_crawl(make_request(local_page, "r1", cache_mode="bypass")))
    second = asyncio.run(api_crawl(make_request(local_page, "r2", cache_mode="bypass")))
    assert first.status == second.status == "ok"
    assert first.fields == second.fields
    assert first.fields["text"]


def test_equivalence_gate_detects_seeded_drift(local_page, make_request, monkeypatch):
    # bypass for the same reason: the drift must land in a real second
    # extraction, not be silently shielded by the result-cache replay.
    calls = {"n": 0}
    original = TrafilaturaExtractPort.extract

    def drifting(self, body, url):
        calls["n"] += 1
        record = original(self, body, url)
        if calls["n"] > 1:
            return ExtractRecord(
                title=record.title,
                text="DRIFT",
                markdown=record.markdown,
                tables=record.tables,
                fields=record.fields,
            )
        return record

    monkeypatch.setattr(TrafilaturaExtractPort, "extract", drifting)
    first = asyncio.run(api_crawl(make_request(local_page, "r1", cache_mode="bypass")))
    second = asyncio.run(api_crawl(make_request(local_page, "r2", cache_mode="bypass")))
    assert first.fields != second.fields


CHANGED_PAGE = (
    b"<html><head><title>Changed Fixture</title></head>"
    b"<body><p>This body was replaced between crawls, a second crawl fixture.</p>"
    b"</body></html>"
)


def test_changed_field_is_identical_on_replay(
    tmp_path, mutable_page, make_request, monkeypatch
):
    # The flag derives from stored state, so cold and warm must agree. A
    # per-run marker is the failure class that reddened these gates before.
    monkeypatch.setenv("CRAWL_CACHE_DIR", str(tmp_path / "cache"))
    url, state = mutable_page

    cold = asyncio.run(api_crawl(make_request(url, "r1")))
    warm = asyncio.run(api_crawl(make_request(url, "r2")))
    assert cold.fields["changed"] == warm.fields["changed"] is False

    state["body"] = CHANGED_PAGE
    changed = asyncio.run(api_crawl(make_request(url, "r3", cache_mode="miss_only")))
    replay = asyncio.run(api_crawl(make_request(url, "r4")))
    assert changed.fields["changed"] == replay.fields["changed"] is True
