import pytest

from crawl.events import emit
from crawl.state import CrawlContext


def test_unknown_event_rejected():
    with pytest.raises(ValueError):
        emit("mystery.event", request_id="t")


def test_missing_required_key_rejected():
    with pytest.raises(ValueError):
        emit("row.start", request_id="t")


def test_valid_event_has_required_keys():
    event = emit("row.start", request_id="t", url="http://x")
    assert event["request_id"] == "t"
    assert event["url"] == "http://x"
    assert "timestamp" in event


def test_events_persist_before_clear(tmp_path):
    log = tmp_path / "events.jsonl"
    ctx = CrawlContext(request_id="t", events_log_path=log)
    ctx.events.append(emit("crawl.start", request_id="t", url="http://x"))
    ctx.persist_events()
    ctx.release_all()
    assert ctx.events == []
    assert "crawl.start" in log.read_text()


def test_persist_events_is_private_and_symlink_safe(tmp_path):
    # The trail carries fetched URLs: 0700 dir, 0600 file, and a planted
    # symlink at the path must not redirect the append.
    import json as _json

    from crawl.events import emit as _emit
    from crawl.state import CrawlContext

    ctx = CrawlContext(request_id="t-events")
    log = tmp_path / "log" / "t-events.jsonl"
    ctx.events_log_path = log
    ctx.events.append(
        _emit("crawl.start", request_id="t-events", url="https://example.test/")
    )
    ctx.persist_events()
    assert log.stat().st_mode & 0o777 == 0o600
    assert log.parent.stat().st_mode & 0o777 == 0o700
    assert _json.loads(log.read_text().splitlines()[0])["event"] == "crawl.start"

    target = tmp_path / "victim.txt"
    target.write_text("do-not-touch")
    log.unlink()
    log.symlink_to(target)
    ctx.persist_events()  # OSError (ELOOP) is swallowed, nothing is appended
    assert target.read_text() == "do-not-touch"


def test_cache_port_refuses_symlink_and_foreign_owner(tmp_path, monkeypatch):
    import os as _os

    import pytest

    from crawl.pipeline import default_cache_port
    from crawl.ports import PortError

    real = tmp_path / "real-cache"
    real.mkdir()
    link = tmp_path / "link-cache"
    link.symlink_to(real)
    monkeypatch.setenv("CRAWL_CACHE_DIR", str(link))
    with pytest.raises(PortError, match="symlink"):
        default_cache_port()

    foreign = tmp_path / "foreign-cache"
    foreign.mkdir(mode=0o700)
    monkeypatch.setenv("CRAWL_CACHE_DIR", str(foreign))
    real_uid = foreign.stat().st_uid
    monkeypatch.setattr(_os, "getuid", lambda: real_uid + 1)
    with pytest.raises(PortError, match="owned by another user"):
        default_cache_port()
