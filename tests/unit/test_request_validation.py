import pytest

from crawl.schema import CrawlRequest

URL = "https://example.com"


def test_valid_request_ok():
    r = CrawlRequest(schema_version=1, url=URL, request_id="r")
    assert r.url == URL


def test_deadline_over_budget_rejected():
    with pytest.raises(ValueError):
        CrawlRequest(schema_version=1, url=URL, request_id="r", deadline_s=10**6)


def test_loopback_rejected_without_flag():
    with pytest.raises(ValueError):
        CrawlRequest(schema_version=1, url="http://127.0.0.1/x", request_id="r")


def test_loopback_allowed_with_fixture_flag():
    r = CrawlRequest(
        schema_version=1, url="http://127.0.0.1/x", request_id="r",
        allow_local_fixture=True,
    )
    assert r.url == "http://127.0.0.1/x"


def test_private_ip_rejected():
    with pytest.raises(ValueError):
        CrawlRequest(schema_version=1, url="http://192.168.1.1/x", request_id="r")


def test_non_http_scheme_rejected():
    with pytest.raises(ValueError):
        CrawlRequest(schema_version=1, url="file:///etc/passwd", request_id="r")
