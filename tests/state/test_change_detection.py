"""Change detection: did this URL's body differ from the last stored version?

The per-URL index row holds the body hash of the last stored version. A crawl
compares its fresh body hash against it; the flag is stored in the result row
so a warm replay returns the same value it shipped cold.
"""

from __future__ import annotations

import asyncio
import hashlib

from crawl.adapters.cache import DiskCachePort
from crawl.pipeline import run
from crawl.resources import resource_scope
from crawl.state import CrawlContext

CHANGED_PAGE = (
    b"<html><head><title>Changed Fixture</title></head>"
    b"<body><p>This body was replaced between crawls, a second crawl fixture.</p>"
    b"</body></html>"
)


def _run(request, cache_port):
    async def go():
        async with resource_scope(request.request_id) as scope:
            return await run(
                request,
                CrawlContext(request_id=request.request_id),
                scope,
                cache_port=cache_port,
            )

    return asyncio.run(go())


def test_changed_tracks_body_change(tmp_path, mutable_page, make_request):
    url, state = mutable_page
    port = DiskCachePort(tmp_path / "cache")
    first = _run(make_request(url, "r1"), port)
    assert first.fields["changed"] is False  # first sight

    state["body"] = CHANGED_PAGE
    # miss_only re-fetches; read_write would replay the old body forever.
    second = _run(make_request(url, "r2", cache_mode="miss_only"), port)
    assert second.fields["changed"] is True

    # Warm replay: fetch and result both hit, the flag must not flip.
    third = _run(make_request(url, "r3"), port)
    assert third.fields["changed"] is True


def test_unchanged_content_is_not_changed(tmp_path, local_page, make_request):
    port = DiskCachePort(tmp_path / "cache")
    first = _run(make_request(local_page, "r1"), port)
    second = _run(make_request(local_page, "r2"), port)
    assert first.fields["changed"] is False
    assert second.fields["changed"] is False


def test_corrupt_index_is_first_sight(tmp_path, local_page, make_request):
    port = DiskCachePort(tmp_path / "cache")
    port._cache.set(f"index:{local_page}", {"body_hash": 1})
    result = _run(make_request(local_page, "r1"), port)
    assert result.fields["changed"] is False
    # The crawl replaces the corrupt row with a clean one.
    assert port.index_get(local_page) is not None


def test_historical_result_row_survives_a_change(tmp_path, mutable_page, make_request):
    url, state = mutable_page
    port = DiskCachePort(tmp_path / "cache")
    first = _run(make_request(url, "r1"), port)
    old_hash = hashlib.sha256(state["body"]).hexdigest()

    state["body"] = CHANGED_PAGE
    second = _run(make_request(url, "r2", cache_mode="miss_only"), port)
    assert second.fields["changed"] is True

    # The old body-hash row is untouched, still carrying the old fields.
    keys = [
        key
        for key in port._cache.iterkeys()
        if isinstance(key, str) and key.startswith(f"result:{old_hash}:")
    ]
    assert len(keys) == 1
    old_row = port.get_result(keys[0])
    assert old_row is not None
    assert old_row["fields"]["title"] == "Crawl Fixture"
    assert old_row["fields"]["changed"] is False
    assert first.fields["title"] == old_row["fields"]["title"]


def test_changes_field_diffs_against_previous_version(
    tmp_path, mutable_page, make_request
):
    url, state = mutable_page
    port = DiskCachePort(tmp_path / "cache")
    first = _run(make_request(url, "r1"), port)
    assert first.fields["changes"] == {}

    state["body"] = CHANGED_PAGE
    second = _run(make_request(url, "r2", cache_mode="miss_only"), port)
    diff = second.fields["changes"]
    assert "title" in diff and "text" in diff
    assert diff["title"] == {"from": "Crawl Fixture", "to": "Changed Fixture"}
    assert diff["text"]["from"] != diff["text"]["to"]
    # Unchanged keys and the row's own meta fields are not shipped.
    assert "page_type" not in diff
    assert "changed" not in diff and "changes" not in diff

    # A warm replay ships the same stored diff.
    third = _run(make_request(url, "r3"), port)
    assert third.fields["changes"] == diff


def test_diff_reports_added_and_removed_keys(tmp_path, mutable_page, make_request):
    url, _state = mutable_page
    port = DiskCachePort(tmp_path / "cache")
    request = make_request(url, "r1")
    # A previous version whose key set differs from the fresh crawl: one key
    # only it had, one the new crawl lacks. Different body hash, so the
    # current crawl misses its own row and diffs against this one.
    previous_key = (
        f"result:{hashlib.sha256(CHANGED_PAGE).hexdigest()}"
        f":{request.deadline_s!r}:{request.query}:{url}"
    )
    port.put_result(
        previous_key,
        status="ok",
        fields={"title": "Old Title", "legacy_only": "gone"},
        errors=[],
    )
    port.index_put(url, hashlib.sha256(CHANGED_PAGE).hexdigest())

    result = _run(request, port)
    diff = result.fields["changes"]
    assert result.fields["changed"] is True
    # Removed key ships {"from": ...}, added key {"to": ...}.
    assert diff["legacy_only"] == {"from": "gone"}
    assert set(diff["text"]) == {"to"}
    assert diff["title"] == {"from": "Old Title", "to": "Crawl Fixture"}
