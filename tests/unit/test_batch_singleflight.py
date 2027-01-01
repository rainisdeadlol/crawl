"""Single-flight batch dedupe: identical rows crawl once, every position answers.

Steal: crawler-buddy's single-flight crawl cache keyed (url, crawler, handler)
- duplicate requests must not duplicate fetches. The 2.0 shape: crawl_many
groups rows by every result-affecting field (request_id is an identifier, not
behavior) and expands the first occurrence's result back to each position.
"""

from crawl.api import _dedupe_requests
from crawl.schema import CrawlRequest


def _row(
    url: str,
    request_id: str = "r1",
    *,
    deadline_s: float = 45.0,
    cache_mode: str = "bypass",
) -> CrawlRequest:
    return CrawlRequest(
        schema_version=1,
        url=url,
        request_id=request_id,
        cache_mode=cache_mode,  # type: ignore[arg-type]
        deadline_s=deadline_s,
    )


def test_identical_rows_share_one_crawl():
    reqs = [_row("http://127.0.0.1.test/a"), _row("http://127.0.0.1.test/a")]
    unique, slots = _dedupe_requests(reqs)
    assert len(unique) == 1
    assert slots == [0, 0]


def test_row_differing_only_in_request_id_shares_one_crawl():
    reqs = [_row("http://127.0.0.1.test/a", request_id="one"),
            _row("http://127.0.0.1.test/a", request_id="two")]
    unique, slots = _dedupe_requests(reqs)
    assert len(unique) == 1
    assert slots == [0, 0]


def test_row_differing_in_behavior_stays_separate():
    reqs = [
        _row("http://127.0.0.1.test/a"),
        _row("http://127.0.0.1.test/a", deadline_s=10.0),
        _row("http://127.0.0.1.test/a", cache_mode="read_write"),
        _row("http://127.0.0.1.test/b"),
    ]
    unique, slots = _dedupe_requests(reqs)
    assert len(unique) == 4
    assert slots == [0, 1, 2, 3]


def test_first_seen_order_preserved():
    reqs = [
        _row("http://127.0.0.1.test/b"),
        _row("http://127.0.0.1.test/a"),
        _row("http://127.0.0.1.test/b"),
    ]
    unique, slots = _dedupe_requests(reqs)
    assert [r.url for r in unique] == [
        "http://127.0.0.1.test/b", "http://127.0.0.1.test/a"
    ]
    assert slots == [0, 1, 0]
