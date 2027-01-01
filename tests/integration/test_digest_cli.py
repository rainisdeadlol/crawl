"""`crawl digest`: the change digest reads the pipeline's stored rows.

Digest is a read-only report over the cache's index and result rows. The
per-URL changed flag and the field-level from/to are the `changed` and
`changes` fields the pipeline wrote; the digest never re-diffs.

The cache is staged in-process with an explicit port, the same way the
change-detection tests stage it. `main`'s crawls run in worker processes
that inherit the forkserver's session-pinned `CRAWL_CACHE_DIR`, so a CLI crawl
cannot be relied on to write the parent's directory inside one pytest session.
Real CLI usage is one fresh process per invocation and does not have this
constraint.
"""

from __future__ import annotations

import asyncio

from crawl.adapters.cache import DiskCachePort
from crawl.cli import main
from crawl.pipeline import run
from crawl.resources import resource_scope
from crawl.state import CrawlContext

CHANGED_BODY = (
    b"<html><head><title>Changed Fixture</title></head>"
    b"<body><p>This body replaced the fixture page between the two monitor "
    b"passes, so the stored title and text move and the digest must name "
    b"exactly this URL as changed and no other.</p></body></html>"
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


def test_digest_names_exactly_the_changed_url(
    tmp_path, monkeypatch, capsys, local_page, mutable_page, make_request
):
    monkeypatch.setenv("CRAWL_CACHE_DIR", str(tmp_path / "cache"))
    changed_url, state = mutable_page
    unchanged_url = local_page
    cache = tmp_path / "cache"
    port = DiskCachePort(cache)

    # Stage the cache: first sight writes both index rows.
    _run(make_request(changed_url, "d1"), port)
    _run(make_request(unchanged_url, "d2"), port)
    state["body"] = CHANGED_BODY
    # Monitor pass: miss_only is the mode where the pipeline computes `changed`
    # against the previous body instead of replaying the stored one.
    _run(make_request(changed_url, "d3", cache_mode="miss_only"), port)
    _run(make_request(unchanged_url, "d4", cache_mode="miss_only"), port)
    port.close()

    assert main([changed_url, unchanged_url, "--mode", "digest"]) == 0
    out = capsys.readouterr().out

    changed_lines = [ln for ln in out.splitlines() if ln.startswith("changed=true")]
    assert changed_lines == [f"changed=true   {changed_url}"], out
    assert f"changed=false  {unchanged_url}" in out
    # The from/to comes from the stored `changes` row, not a re-diff.
    assert "from" in out and "to" in out


def test_digest_reports_a_url_the_cache_has_never_seen(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("CRAWL_CACHE_DIR", str(tmp_path / "cache"))
    url = "https://example.com/not-crawled"
    assert main([url, "--mode", "digest"]) == 0
    out = capsys.readouterr().out
    assert url in out
    assert "not seen" in out
