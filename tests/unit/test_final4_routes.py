"""Regression tests for final4 first-party recovery routes."""
from __future__ import annotations

import asyncio

from crawl import pipeline
from crawl.adapters import census_table, crossref_slug, news_rss, npr_text, ojs_oai
from crawl.ports import PortError
from crawl.resources import resource_scope
from crawl.state import CrawlContext


def _run(req, fetch):
    async def go():
        async with resource_scope(req.request_id) as scope:
            return await pipeline.run(req, CrawlContext(request_id=req.request_id),
                                      scope, fetch_port=fetch)
    return asyncio.run(go())


class _FailedFetch:
    async def fetch(self, _url):
        raise PortError("HTTP 403")


CENSUS_URL = "https://data.census.gov/cedsci/table?g=040XX00US36&tid=DECENNIALPL2010.P2"
CENSUS_JSON = {
    "response": {
        "objectId": "DECENNIALPL2010.P2",
        "data": [["P002001", "NAME"], ["1406194", "New York"]],
    }
}


def test_census_table_route_exact_identity(monkeypatch):
    assert census_table.parse_table(CENSUS_URL) == ("040XX00US36", "DECENNIALPL2010.P2")
    assert census_table.parse_table("https://data.census.gov/cedsci/table?g=bad&tid=P2") is None
    assert census_table.parse_table("https://evil.example/cedsci/table?g=040XX00US36&tid=P2") is None
    text = census_table.render(CENSUS_JSON, "040XX00US36", "DECENNIALPL2010.P2")
    assert text and "DECENNIALPL2010.P2" in text and "New York" in text
    assert census_table.render({"response": {}}, "g", "t") is None

    monkeypatch.setattr(census_table, "_get", lambda url, timeout: CENSUS_JSON)
    assert census_table.fetch_text(CENSUS_URL) == text
    monkeypatch.setattr(census_table, "_get", lambda url, timeout: (_ for _ in ()).throw(OSError("offline")))
    assert census_table.fetch_text(CENSUS_URL) is None


def test_census_preflight_recovers_before_origin(make_request, monkeypatch):
    body = "Table ID: DECENNIALPL2010.P2\nGeography: 040XX00US36\nNew York"
    monkeypatch.setattr(census_table, "fetch_text", lambda url, *, timeout=10.0: body)
    req = make_request(CENSUS_URL, cache_mode="bypass", request_id="census-route")
    result = _run(req, _FailedFetch())
    assert result.status == "ok"
    assert "New York" in result.fields["text"]
    assert result.fields["recovery_source"] == "census_table"
    assert result.fields.get("archived") is not True


NPR_URL = (
    "https://www.npr.org/2026/11/21/nx-s1-6054139/"
    "court-rules-puerto-ricos-governor-can-fire-company-that-runs-troubled-power-grid"
)
NPR_HTML = (
    b"<html><head><title>Court lets Puerto Rico governor fire firm</title></head>"
    b"<body><p>Story ID nx-s1-6054139 is the exact record requested for this story.</p>"
    b"<p>A court ruled that the governor may fire the company that runs the island's troubled power grid. "
    b"The decision followed months of dispute over reliability and management of the electric system.</p>"
    b"<p>Transcript: A MARTINEZ, HOST: The court decision came on Thursday. "
    b"The ruling clears the way for the governor to replace the operator after a review of contract performance.</p></body></html>"
)


def test_npr_text_route_exact_story_id(monkeypatch):
    assert npr_text.parse_story(NPR_URL) == "nx-s1-6054139"
    assert npr_text.parse_story("https://www.npr.org/2026/11/21/no-id/story") is None
    assert npr_text.parse_story("https://evil.example/nx-s1-6054139/x") is None
    rendered = npr_text.render(NPR_HTML, "nx-s1-6054139")
    assert rendered and "Court lets Puerto Rico governor" in rendered
    assert "nx-s1-6054139" in rendered
    assert npr_text.render(NPR_HTML.replace(b"nx-s1-6054139", b"nx-s1-0000000"), "nx-s1-6054139") is None
    assert npr_text.render(b"<html><p>short</p></html>", "nx-s1-6054139") is None

    monkeypatch.setattr(
        npr_text, "_get", lambda url, timeout: (NPR_HTML, "https://text.npr.org/nx-s1-6054139", 200)
    )
    assert npr_text.fetch_text(NPR_URL) == rendered
    no_id = NPR_HTML.replace(b"nx-s1-6054139", b"nx-s1-0000000")
    monkeypatch.setattr(
        npr_text, "_get", lambda url, timeout: (no_id, "https://text.npr.org/other", 200)
    )
    assert npr_text.fetch_text(NPR_URL) is None
    monkeypatch.setattr(npr_text, "_get", lambda url, timeout: (b"", "", 500))
    assert npr_text.fetch_text(NPR_URL) is None
    monkeypatch.setattr(npr_text, "_get", lambda url, timeout: (_ for _ in ()).throw(OSError("offline")))
    assert npr_text.fetch_text(NPR_URL) is None


def test_npr_preflight_recovers_before_origin(make_request, monkeypatch):
    body = "<html><body><p>" + ("The governor may fire the troubled power grid company. " * 12) + "</p></body></html>"
    monkeypatch.setattr(npr_text, "fetch_text", lambda url, *, timeout=10.0: body)
    req = make_request(NPR_URL, cache_mode="bypass", request_id="npr-route")
    result = _run(req, _FailedFetch())
    assert result.status == "ok"
    assert "power grid" in result.fields["text"]
    assert result.fields["recovery_source"] == "npr_text"


JOURNAL_URL = "https://journal.fi/mikael/article/view/188915"
JOURNAL_XML = """<?xml version="1.0"?><OAI-PMH><GetRecord><record><header>
<identifier>oai:journal.fi:article/188915</identifier></header><metadata><dc>
<title>Uuden toimittajan tervehdys / Greetings from the new Editor</title>
<creator>Wiśniewska, Katarzyna</creator>
<description>Greetings from the new Editor.</description>
<identifier>https://journal.fi/mikael/article/view/188915</identifier>
<relation>https://journal.fi/mikael/article/view/188915/130385</relation>
</dc></metadata></record></GetRecord></OAI-PMH>"""


def test_journal_fi_oai_route_uses_journal_fi_identifier(monkeypatch):
    assert ojs_oai.parse_article(JOURNAL_URL) == ("journal.fi", "mikael", "188915")
    assert ojs_oai._identifier("journal.fi", "188915") == "oai:journal.fi:article/188915"
    assert ojs_oai._endpoint("journal.fi", "mikael") == "https://journal.fi/mikael/oai"
    rendered = ojs_oai.render(JOURNAL_XML, JOURNAL_URL)
    assert rendered and "Greetings from the new Editor" in rendered
    assert JOURNAL_URL in rendered
    assert ojs_oai.render(JOURNAL_XML.replace("188915", "999999"), JOURNAL_URL) is None

    seen = []
    monkeypatch.setattr(ojs_oai, "_get_record", lambda url, timeout: seen.append(url) or JOURNAL_XML)
    assert ojs_oai.fetch_text(JOURNAL_URL, timeout=1) == rendered
    assert seen and "identifier=oai%3Ajournal.fi%3Aarticle%2F188915" in seen[0]
    assert seen[0].startswith("https://journal.fi/mikael/oai?")


def test_journal_fi_preflight_recovers_before_origin(make_request, monkeypatch):
    body = "Title: Greetings from the new Editor\nArticle ID: 188915\nSource URL: " + JOURNAL_URL
    monkeypatch.setattr(ojs_oai, "fetch_text", lambda url, *, timeout=15.0: body)
    req = make_request(JOURNAL_URL, cache_mode="bypass", request_id="journal-fi-route")
    result = _run(req, _FailedFetch())
    assert result.status == "ok"
    assert "Greetings from the new Editor" in result.fields["text"]
    assert result.fields["recovery_source"] == "ojs_oai"


CBO_URL = "https://www.cbo.gov/publication/61986"
CBO_FEED = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Monthly Budget Review: Summary for Fiscal Year 2026</title>
<link>https://www.cbo.gov/publication/61986</link>
<description>The FY2026 deficit is projected at $2.0 trillion.</description></item>
</channel></rss>"""


def test_cbo_rss_route_exact_publication(monkeypatch):
    assert news_rss.feed_for(CBO_URL) == "https://www.cbo.gov/publications/all/rss.xml"
    monkeypatch.setattr(news_rss, "_get", lambda url, timeout: (CBO_FEED, 200))
    rendered = news_rss.fetch_text(CBO_URL)
    assert rendered and "Monthly Budget Review" in rendered and "2.0 trillion" in rendered
    other = CBO_FEED.replace(b"publication/61986", b"publication/61987")
    monkeypatch.setattr(news_rss, "_get", lambda url, timeout: (other, 200))
    assert news_rss.fetch_text(CBO_URL) is None
    monkeypatch.setattr(news_rss, "_get", lambda url, timeout: (b"", 500))
    assert news_rss.fetch_text(CBO_URL) is None
    monkeypatch.setattr(news_rss, "_get", lambda url, timeout: (_ for _ in ()).throw(OSError("offline")))
    assert news_rss.fetch_text(CBO_URL) is None


def test_cbo_feed_recovers_403_at_public_seam(make_request, monkeypatch):
    # news_rss.fetch_text renders TEXT; the stub mirrors that contract
    body = "Monthly Budget Review: Summary for Fiscal Year 2026\nThe FY2026 deficit is projected at $2.0 trillion."
    monkeypatch.setattr(news_rss, "fetch_text", lambda url, *, timeout=10.0: body)
    req = make_request(CBO_URL, cache_mode="bypass", request_id="cbo-route")
    result = _run(req, _FailedFetch())
    assert result.status == "ok"
    assert "Monthly Budget Review" in result.fields["text"]
    assert result.fields["recovery_source"] == "news_rss"


VIRTUS_URL = (
    "https://virtusinterpress.org/Earnings-management-and-ESG-"
    "The-impact-of-board-gender-diversity-in-an-emerging-market.html"
)


def test_virtus_slug_route_resolves_exact_crossref_record(monkeypatch):
    assert crossref_slug.accepted(VIRTUS_URL) is True
    work = {
        "DOI": "10.22495/cbv22i4art12",
        "title": ["Earnings management and ESG: The impact of board gender diversity in an emerging market"],
        "author": [{"name": "Abdulaziz Alsultan"}],
    }
    assert crossref_slug.title_matches(VIRTUS_URL, work) is True
    assert crossref_slug.title_matches(
        VIRTUS_URL, {"title": ["A different paper about unrelated topics"]}
    ) is False
    monkeypatch.setattr(crossref_slug, "_get", lambda target, timeout: {"items": [work]})
    text = crossref_slug.fetch_text(VIRTUS_URL)
    assert text and "10.22495/cbv22i4art12" in text and "Abdulaziz Alsultan" in text
