import asyncio

from crawl.api import crawl as api_crawl


def test_one_funnel_returns_real_fields(local_page, make_request):
    result = asyncio.run(api_crawl(make_request(local_page, "funnel-1")))
    assert result.schema_version == 1
    assert result.request_id == "funnel-1"
    assert result.url == local_page
    assert result.status == "ok"
    assert result.errors == []
    assert result.fields["title"] == "Crawl Fixture"
    assert "local fixture page" in result.fields["text"]
