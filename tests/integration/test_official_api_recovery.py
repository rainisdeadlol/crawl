"""Fetch-boundary integration tests for official API recovery lanes."""
from __future__ import annotations

import asyncio

import pytest
from _fakes import FakeFetchPort

from crawl import pipeline
from crawl.adapters import federalregister as fr
from crawl.adapters import justice as jc
from crawl.resources import resource_scope
from crawl.state import CrawlContext


@pytest.fixture(autouse=True)
def _enhanced_consent(monkeypatch):
    """These tests exercise opt-in third-party lanes.

    Enhanced consent plus each lane's own switch is the documented two-key
    contract; the consent behavior itself is tested in test_full_cov_pipeline.
    """
    monkeypatch.setenv("CRAWL_ENHANCED", "1")

FR_WALL = (
    b"<html><body>Your request has been flagged as potentially automated. "
    b"Please complete the CAPTCHA below to continue.</body></html>"
)
FR_REAL = (
    "<html><body>[FR Doc No: 2026-22623] Certain Aluminum Foil From the "
    "Sultanate of Oman: Final Results of Antidumping Duty Administrative "
    "Review. SUMMARY: The Department of Commerce determines that certain "
    "aluminum foil was not sold at less than fair value.</body></html>"
)
DOJ_WALL = (
    b"<html><body>var i = 1795431296; "
    b"function triggerInterstitialChallenge() { xhr.open('/_sec/verify'); }"
    b"</body></html>"
)
DOJ_REAL = (
    "<p>PHILADELPHIA - United States Attorney announced charges today in a "
    "federal case. The defendant appeared before the court this morning and "
    "the prosecution said the investigation continues.</p>"
)
FR_URL = (
    "https://www.federalregister.gov/documents/2026/11/05/2026-22623/"
    "certain-aluminum-foil-from-the-sultanate-of-oman"
)
DOJ_URL = (
    "https://www.justice.gov/usao-edpa/pr/"
    "north-carolina-man-and-pennsylvania-woman-charged-offenses-targeting-philadelphias"
)


def _run(req, fetch):
    async def go():
        async with resource_scope(req.request_id) as scope:
            return await pipeline.run(req, CrawlContext(request_id=req.request_id),
                                      scope, fetch_port=fetch)
    return asyncio.run(go())


def test_federalregister_wall_is_recovered_by_official_api(make_request, monkeypatch):
    monkeypatch.setattr(fr, "recover", lambda url, *, timeout=15.0: FR_REAL)
    req = make_request(FR_URL, cache_mode="bypass")
    result = _run(req, FakeFetchPort({FR_URL: FR_WALL}))

    assert result.status == "ok"
    assert "Certain Aluminum Foil" in result.fields["text"]
    assert result.fields["recovery_source"] == "federalregister_api"
    assert result.fields.get("archived") is not True


def test_justice_wall_is_recovered_by_official_api(make_request, monkeypatch):
    monkeypatch.setattr(jc, "fetch_text", lambda url, *, timeout=10.0: DOJ_REAL)
    req = make_request(DOJ_URL, cache_mode="bypass")
    result = _run(req, FakeFetchPort({DOJ_URL: DOJ_WALL}))

    assert result.status == "ok"
    assert "United States Attorney announced" in result.fields["text"]
    assert result.fields["recovery_source"] == "justice_api"
    assert result.fields.get("archived") is not True


SO_URL = "https://stackoverflow.com/questions/11227809/why-is-processing-a-sorted-array-faster"
GH_URL = "https://boards.greenhouse.io/okta/jobs/7607491"
KXAN_URL = "https://www.kxan.com/news/local/austin/test-article/"


def test_stackoverflow_403_is_recovered_by_exact_api_match(make_request, monkeypatch):
    from crawl.adapters import stackoverflow as so

    body = (
        "<html><body><h1>Why is processing a sorted array faster?</h1>"
        "<p>Because branch prediction changes the cost of the loop.</p></body></html>"
    )
    monkeypatch.setattr(so, "fetch_text", lambda url, *, timeout=10.0: body)
    req = make_request(SO_URL, cache_mode="bypass")

    class FailedFetch:
        async def fetch(self, url):
            from crawl.ports import PortError
            raise PortError("HTTP 403")

    result = _run(req, FailedFetch())

    assert result.status == "ok"
    assert "branch prediction" in result.fields["text"]
    # the raw recovered body is a floor, never an overwrite of the extracted text
    assert "<h1>" not in result.fields["text"]
    assert result.fields["recovery_source"] == "stackoverflow_api"


def test_greenhouse_404_is_recovered_by_exact_job_id(make_request, monkeypatch):
    from crawl.adapters import greenhouse as gh

    body = (
        "<h1>Security Engineer</h1><p>Build secure systems in our cloud team. "
        "The role owns the hiring platform and its public careers pages.</p>"
    )
    monkeypatch.setattr(gh, "fetch_text", lambda url, *, timeout=10.0: body)
    req = make_request(GH_URL, cache_mode="bypass")

    class FailedFetch:
        async def fetch(self, url):
            from crawl.ports import PortError
            raise PortError("HTTP 404")

    result = _run(req, FailedFetch())

    assert result.status == "ok"
    assert "Build secure systems" in result.fields["text"]
    assert result.fields["recovery_source"] == "greenhouse_embed"


def test_kxan_403_is_recovered_by_exact_rss_item(make_request, monkeypatch):
    from crawl.adapters import news_rss as nr

    body = "<h2>Council winners</h2><p>The council announced the winners today.</p>"
    monkeypatch.setattr(nr, "fetch_text", lambda url, *, timeout=10.0: body)
    req = make_request(KXAN_URL, cache_mode="bypass")

    class FailedFetch:
        async def fetch(self, url):
            from crawl.ports import PortError
            raise PortError("HTTP 403")

    result = _run(req, FailedFetch())

    assert result.status == "ok"
    assert "council announced" in result.fields["text"]
    assert result.fields["recovery_source"] == "news_rss"


DOI_URL = "https://www.science.org/doi/10.1126/science.275.5297.213"


def test_explicit_403_record_reaches_crossref_recovery(make_request, monkeypatch):
    from crawl.adapters import crossref
    from crawl.ports import FetchRecord

    url = "https://www.aanda.org/10.1051/0004-6361/202660873"
    body = (
        "<h1>Contributions of massive stars and classical novae</h1>"
        "<p>The paper estimates galactic contributions from massive stars.</p>"
    )
    monkeypatch.setattr(crossref, "fetch_text", lambda target, *, timeout=10.0: body)

    class ExplicitForbidden:
        async def fetch(self, target):
            return FetchRecord(url=target, status=403, body=b"Forbidden", final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), ExplicitForbidden())
    assert result.status == "ok"
    assert result.fields["recovery_source"] == "crossref_metadata"
    assert "massive stars" in result.fields["text"]


def test_doi_403_is_recovered_by_exact_crossref_metadata(make_request, monkeypatch):
    from crawl.adapters import crossref

    body = (
        "<h1>A paper about biological science</h1>"
        "<p>A paper about biological science. Authors Ada Lovelace. "
        "Abstract: the experiment measured the result.</p>"
        "<p>DOI 10.1126/science.275.5297.213</p>"
    )
    monkeypatch.setattr(crossref, "fetch_text", lambda url, *, timeout=10.0: body)
    req = make_request(DOI_URL, cache_mode="bypass")

    class FailedFetch:
        async def fetch(self, url):
            from crawl.ports import PortError
            raise PortError("HTTP 403")

    result = _run(req, FailedFetch())

    assert result.status == "ok"
    assert "A paper about biological science" in result.fields["text"]
    assert result.fields["recovery_source"] == "crossref_metadata"


SLOW_PUBLIC_URL = (
    "https://www.courtlistener.com/opinion/11068983/"
    "felix-r-v-commissioner-of-correction/"
)


def test_measured_slow_host_uses_exact_public_reader_before_origin(make_request, monkeypatch):
    from crawl.adapters import keenable_public as keenable

    calls = []

    def fake(url, *, timeout):
        calls.append(url)
        return COURT_TEXT

    monkeypatch.setattr(keenable, "fetch_text", fake)

    monkeypatch.setenv("CRAWL_KEENABLE_PUBLIC", "1")  # lane under test is opt-in

    class FailedFetch:
        async def fetch(self, url):
            raise AssertionError("origin must not be called when public-first succeeds")

    req = make_request(SLOW_PUBLIC_URL, cache_mode="bypass")
    result = _run(req, FailedFetch())

    assert calls == [SLOW_PUBLIC_URL]
    assert result.status == "ok"
    assert "court denied the petition" in result.fields["text"]
    assert result.fields["recovery_source"] == "keenable_public"


COURT_URL = "https://www.courtlistener.com/opinion/11054511/in-re-jan-n-evola/"
COURT_TEXT = (
    "<html><head><title>In re Jan N. Evola</title></head><body>"
    "<h1>In re Jan N. Evola</h1>"
    "<p>The court denied the petition after reviewing the record and the "
    "opinion filed by the panel. The judgment is affirmed.</p>"
    "</body></html>"
)


def test_unusable_live_page_is_recovered_by_exact_public_reader(make_request, monkeypatch):
    from crawl.adapters import keenable_public as keenable

    seen = []

    def fake(url, *, timeout):
        seen.append(url)
        return COURT_TEXT

    monkeypatch.setattr(keenable, "fetch_text", fake)
    monkeypatch.setenv("CRAWL_KEENABLE_PUBLIC", "1")  # lane under test is opt-in
    req = make_request(COURT_URL, cache_mode="bypass")
    shell = b"<html><body>Cookie settings</body></html>"
    result = _run(req, FakeFetchPort({COURT_URL: shell}))

    assert seen == [COURT_URL]
    assert result.status == "ok"
    assert "court denied the petition" in result.fields["text"]
    assert result.fields["recovery_source"] == "keenable_public"


def test_sec_oversized_document_is_recovered_exactly(make_request, monkeypatch):
    from crawl.adapters import edgar

    SEC_URL = (
        "https://www.sec.gov/Archives/edgar/data/354647/"
        "000119312526451799/cvbf-20260930.htm"
    )
    body = (
        b"<html><body><p>Consolidated balance sheet. Total assets 8,123,456."
        b"</p></body></html>"
    )
    calls = []

    def fake(url, *, timeout):
        calls.append(url)
        return body, 200, url

    monkeypatch.setattr(edgar, "fetch", fake)

    class FailedFetch:
        async def fetch(self, url):
            from crawl.ports import PortError
            raise PortError("HTTP 413 response exceeds 8 MiB cap")

    req = make_request(SEC_URL, cache_mode="bypass")
    result = _run(req, FailedFetch())

    assert calls == [SEC_URL]
    assert result.status == "ok"
    assert "Total assets" in result.fields["text"]
    assert result.fields["recovery_source"] == "sec_exact_document"


def test_wayback_shell_without_capture_is_not_credited(make_request, monkeypatch):
    from crawl.adapters import wayback_exact as we

    SHELL_URL = "https://cancer.jmir.org/2026/1/e95949"
    shell = b"<html><body>About this capture TIMESTAMPS</body></html>"
    monkeypatch.setattr(we, "fetch_capture", lambda url, *, timeout: None)
    from crawl.adapters import keenable_public as keenable

    monkeypatch.setattr(keenable, "fetch_text", lambda url, *, timeout: None)

    req = make_request(SHELL_URL, cache_mode="bypass")
    result = _run(req, FakeFetchPort({SHELL_URL: shell}))

    assert result.status == "error" or "article" not in result.fields.get("text", "")
    assert result.fields.get("recovery_source") in (None, "", "wayback")


def test_sec_exact_lane_precedes_capped_port(make_request, monkeypatch):
    from crawl.adapters import edgar

    SEC_URL = (
        "https://www.sec.gov/Archives/edgar/data/354647/"
        "000119312526451799/cvbf-20260930.htm"
    )
    body = b"<html><body><p>Consolidated balance sheet and total assets.</p></body></html>"
    monkeypatch.setattr(
        edgar, "fetch", lambda url, *, timeout: (body, 200, url)
    )

    class CountingFetch:
        def __init__(self):
            self.calls = 0

        async def fetch(self, url):
            self.calls += 1
            from crawl.ports import PortError
            raise PortError("capped port must not be used here")

    fetch = CountingFetch()
    req = make_request(SEC_URL, cache_mode="bypass")
    result = _run(req, fetch)

    assert fetch.calls == 0
    assert result.status == "ok"
    assert result.fields["recovery_source"] == "sec_exact_document"


def test_script_shell_quality_gate_rejects_config_without_article(make_request, monkeypatch):
    SHELL_URL = "https://www.seattletimes.com/nation-world/real-article/"
    shell = (
        "window.SEATIMESCO = window.SEATIMESCO || {}; "
        "window.SEATIMESCO.noThirdPartyScripts = false; "
        "Article title | The Seattle Times // Chartbeat "
        + "newsletter signup configuration. " * 80
    ).encode()

    async def no_render(url, **kwargs):
        raise RuntimeError("browser unavailable in this test")

    # The shell now triggers one render attempt first; when that fails the
    # gate still rejects the row.
    monkeypatch.setattr(pipeline, "render_html", no_render)
    req = make_request(SHELL_URL, cache_mode="bypass")
    result = _run(req, FakeFetchPort({SHELL_URL: shell}))
    assert result.status == "error"


def test_sec_exact_failure_does_not_retry_capped_port(make_request, monkeypatch):
    from crawl.adapters import edgar

    monkeypatch.setenv("CRAWL_KEENABLE_PUBLIC", "0")
    monkeypatch.setenv("CRAWL_FIRECRAWL_KEYLESS", "0")
    SEC_URL = (
        "https://www.sec.gov/Archives/edgar/data/1041514/"
        "000156276226000125/form10q.htm"
    )
    calls = []

    def failed_fetch(url, *, timeout):
        calls.append((url, timeout))
        return None

    monkeypatch.setattr(edgar, "fetch", failed_fetch)

    class CountingFetch:
        def __init__(self):
            self.calls = 0

        async def fetch(self, url):
            self.calls += 1
            from crawl.ports import PortError
            raise PortError("capped port must not be used after exact failure")

    fetch = CountingFetch()
    req = make_request(SEC_URL, cache_mode="bypass")
    result = _run(req, fetch)
    assert fetch.calls == 0
    assert len(calls) == 1, calls
    assert calls[0][0] == SEC_URL
    assert result.status == "error"


def test_exact_cdx_fallback_recovers_failed_origin_as_archive(make_request, monkeypatch):
    from crawl.adapters import wayback_exact as we

    monkeypatch.setenv("CRAWL_KEENABLE_PUBLIC", "0")
    monkeypatch.setenv("CRAWL_FIRECRAWL_KEYLESS", "0")
    URL = "https://cancer.jmir.org/2026/1/e95949"
    body = (
        b"<html><head><title>JMIR Cancer</title></head><body>"
        b"<p>Remote patient monitoring recommendations and abstract details.</p>"
        + b"<p>Study methods and results.</p>" * 120
        + b"</body></html>"
    )
    monkeypatch.setattr(
        we, "fetch_capture", lambda url, *, timeout: (body, "20261106211251")
    )

    class FailedFetch:
        async def fetch(self, url):
            from crawl.ports import PortError
            raise PortError("HTTP 403")

    req = make_request(URL, cache_mode="bypass")
    result = _run(req, FailedFetch())
    assert result.status == "ok"
    assert "Remote patient monitoring" in result.fields["text"]
    assert result.fields["archived"] is True
    assert result.fields["archive_source"] == "wayback_exact"


def test_hackernews_item_recovered_by_exact_api(make_request, monkeypatch):
    from crawl.adapters import hackernews as hn

    URL = "https://news.ycombinator.com/item?id=50390795"
    body = (
        "Hacker News item 50390795. Title: Ask HN about reverse engineering. "
        "Posted by m00dy with 2 points and 4 comments. "
        "I want to ask people deeply involved in reverse engineering."
    )
    monkeypatch.setattr(hn, "fetch_text", lambda url, *, timeout: body)

    class FailedFetch:
        async def fetch(self, url):
            from crawl.ports import PortError
            raise PortError("HTTP 403")

    req = make_request(URL, cache_mode="bypass")
    result = _run(req, FailedFetch())
    assert result.status == "ok"
    assert "reverse engineering" in result.fields["text"]
    assert result.fields["recovery_source"] == "hackernews_api"


def test_hackernews_api_precedes_html_origin(make_request, monkeypatch):
    from crawl.adapters import hackernews as hn

    URL = "https://news.ycombinator.com/item?id=50390795"
    body = (
        "Hacker News item 50390795. Title: Ask HN about reverse engineering. "
        "Posted by m00dy with 2 points and 4 comments. "
        "I want to ask people deeply involved in reverse engineering."
    )
    monkeypatch.setattr(hn, "fetch_text", lambda url, *, timeout: body)

    class CountingFetch:
        def __init__(self):
            self.calls = 0

        async def fetch(self, url):
            self.calls += 1
            return __import__('crawl.ports', fromlist=['FetchRecord']).FetchRecord(
                url=url, status=200,
                body=b"| Guidelines | FAQ | login | title | 2 points |",
                final_url=url,
            )

    fetch = CountingFetch()
    req = make_request(URL, cache_mode="bypass")
    result = _run(req, fetch)
    assert fetch.calls == 0
    assert result.status == "ok"
    assert result.fields["recovery_source"] == "hackernews_api"


def test_discourse_topic_recovered_by_exact_json(make_request, monkeypatch):
    from crawl.adapters import discourse

    URL = "https://community.openai.com/t/reset-tokens-any-more-planned-or-no/1411498"
    body = (
        "Discourse topic 1411498: Reset Tokens: Any more planned or no?\n"
        "So just wondering if there were any more resets planned."
    )
    monkeypatch.setattr(discourse, "fetch_text", lambda url, *, timeout: body)

    class FailedFetch:
        async def fetch(self, url):
            from crawl.ports import PortError
            raise PortError("HTTP 403")

    req = make_request(URL, cache_mode="bypass")
    result = _run(req, FailedFetch())
    assert result.status == "ok"
    assert "resets planned" in result.fields["text"]
    assert result.fields["recovery_source"] == "discourse_api"


def test_mongodb_job_uses_exact_api_before_js_shell_origin(make_request, monkeypatch):
    from crawl.adapters import greenhouse as gh

    URL = "https://www.mongodb.com/careers/job/?gh_jid=8353315"
    body = (
        "<html><head><title>Lead, Engineering Backup</title></head><body>"
        "<p>The role leads engineering backup and technical services. "
        "It owns recovery planning and public career pages.</p></body></html>"
    )
    monkeypatch.setattr(gh, "fetch_text", lambda url, *, timeout: body)

    class CountingFetch:
        def __init__(self):
            self.calls = 0

        async def fetch(self, url):
            self.calls += 1
            return __import__('crawl.ports', fromlist=['FetchRecord']).FetchRecord(
                url=url, status=200,
                body=b"Lead, Engineering Backup Number.isNaN = Number.isNaN",
                final_url=url,
            )

    fetch = CountingFetch()
    req = make_request(URL, cache_mode="bypass")
    result = _run(req, fetch)
    assert fetch.calls == 0
    assert result.status == "ok"
    assert "engineering backup" in result.fields["text"].lower()
    assert result.fields["recovery_source"] == "greenhouse_embed"


def test_duolingo_job_uses_exact_api_before_js_shell_origin(make_request, monkeypatch):
    from crawl.adapters import greenhouse as gh

    url = "https://careers.duolingo.com/jobs/8933285002?gh_jid=8933285002"
    body = (
        "Senior Business Development Manager, China\n"
        "Lead business development in Beijing and own the China partnerships."
    )
    monkeypatch.setattr(gh, "fetch_text", lambda target, *, timeout: body)

    class CountingFetch:
        def __init__(self):
            self.calls = 0

        async def fetch(self, target):
            self.calls += 1
            return __import__('crawl.ports', fromlist=['FetchRecord']).FetchRecord(
                url=target, status=200,
                body=b"Duolingo Careers You need to enable JavaScript",
                final_url=target,
            )

    fetch = CountingFetch()
    req = make_request(url, cache_mode="bypass")
    result = _run(req, fetch)
    assert fetch.calls == 0
    assert result.status == "ok"
    assert "Lead business development" in result.fields["text"]
    assert result.fields["recovery_source"] == "greenhouse_embed"


def test_keenable_public_recovers_blocked_exact_page_before_fresh_only_exit(make_request, monkeypatch):
    from crawl.adapters import keenable_public as kp
    from crawl.ports import PortError

    url = "https://www.courtlistener.com/opinion/11052462/united-states-v-fox/"
    body = "United States v. Fox – CourtListener.com\n24-2529-cr United States v. Fox opinion text."
    monkeypatch.setenv("CRAWL_FRESH_ONLY", "1")
    monkeypatch.setenv("CRAWL_KEENABLE_PUBLIC", "1")  # lane under test is opt-in
    monkeypatch.setattr(kp, "fetch_text", lambda target, *, timeout: body)

    class FailedFetch:
        async def fetch(self, target):
            raise PortError("HTTP 403")

    req = make_request(url, cache_mode="bypass")
    result = _run(req, FailedFetch())
    assert result.status == "ok"
    assert "24-2529-cr" in result.fields["text"]
    assert result.fields["recovery_source"] == "keenable_public"


def test_keenable_public_recovers_wall_body_not_only_fetch_error(make_request, monkeypatch):
    from crawl.adapters import keenable_public as kp

    url = "https://www.courtlistener.com/opinion/11052462/united-states-v-fox/"
    wall = b"<html><body>Just a moment... checking your browser</body></html>"
    text = "United States v. Fox – CourtListener.com\n24-2529-cr United States v. Fox opinion text."
    monkeypatch.setattr(kp, "fetch_text", lambda target, *, timeout: text)
    monkeypatch.setenv("CRAWL_KEENABLE_PUBLIC", "1")  # lane under test is opt-in

    class WallFetch:
        async def fetch(self, target):
            return __import__('crawl.ports', fromlist=['FetchRecord']).FetchRecord(
                url=target, status=403, body=wall, final_url=target,
            )

    req = make_request(url, cache_mode="bypass")
    result = _run(req, WallFetch())
    assert result.status == "ok"
    assert "24-2529-cr" in result.fields["text"]
    assert result.fields["recovery_source"] == "keenable_public"


def test_kxan_wp_route_runs_before_origin(make_request, monkeypatch):
    from crawl.adapters import kxan_wp as kw

    url = "https://www.kxan.com/news/local/austin/test-article/"
    body = "Test Article\nReal article prose for the exact article."
    monkeypatch.setattr(kw, "fetch_text", lambda target, *, timeout: body)

    class CountingFetch:
        def __init__(self):
            self.calls = 0

        async def fetch(self, target):
            self.calls += 1
            return __import__('crawl.ports', fromlist=['FetchRecord']).FetchRecord(
                url=target, status=403, body=b"<html>Access denied</html>", final_url=target,
            )

    fetch = CountingFetch()
    req = make_request(url, cache_mode="bypass")
    result = _run(req, fetch)
    assert fetch.calls == 0
    assert result.status == "ok"
    assert "Real article prose" in result.fields["text"]
    assert result.fields["recovery_source"] == "kxan_wp"


def test_firecrawl_keyless_runs_after_keenable_on_wall(make_request, monkeypatch):
    from crawl.adapters import firecrawl_keyless as fk

    url = "https://www.courtlistener.com/opinion/11052462/united-states-v-fox/"
    body = "United States v. Fox\n24-2529-cr exact opinion prose."
    monkeypatch.setenv("CRAWL_KEENABLE_PUBLIC", "0")
    monkeypatch.setenv("CRAWL_FIRECRAWL_KEYLESS", "1")  # lane under test is opt-in
    monkeypatch.setattr(fk, "fetch_text", lambda target, *, timeout: body)

    class WallFetch:
        async def fetch(self, target):
            return __import__('crawl.ports', fromlist=['FetchRecord']).FetchRecord(
                url=target, status=403,
                body=b"<html><body>Just a moment... checking your browser</body></html>",
                final_url=target,
            )

    req = make_request(url, cache_mode="bypass")
    result = _run(req, WallFetch())
    assert result.status == "ok"
    assert "exact opinion prose" in result.fields["text"]
    assert result.fields["recovery_source"] == "firecrawl_keyless"


BING_URL = (
    "https://www.12news.com/article/news/local/arizona/"
    "camp-verde-resident-recalls-coming-home-to-five-feet-of-water-"
    "after-evacuation/75-81524299-2c04-4239-8bd8-b104b8cb5a5e"
)
BING_SNIPPET = (
    "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>"
    "Camp Verde resident recalls coming home to five feet of water after "
    "evacuation</title></head><body><h1>Camp Verde resident recalls coming "
    "home to five feet of water after evacuation</h1><p>Kuchler evacuated "
    "from his home on the southern end of Camp Verde with his horses and "
    "dogs prior to the storm. He came back to find about five feet of water "
    "in his home. We're debating whether to ...</p></body></html>"
)


def test_bing_snippet_wall_is_recovered_by_exact_origin_match(make_request, monkeypatch):
    from crawl.adapters import bing_news

    monkeypatch.setattr(
        bing_news, "fetch_text", lambda url, *, timeout=10.0: BING_SNIPPET
    )
    monkeypatch.setenv("CRAWL_BING_NEWS_SNIPPET", "1")
    req = make_request(BING_URL, cache_mode="bypass")

    class FailedFetch:
        async def fetch(self, url):
            from crawl.ports import PortError
            raise PortError("HTTP 403")

    result = _run(req, FailedFetch())
    assert result.status == "ok"
    assert "Kuchler evacuated" in result.fields["text"]
    assert result.fields["recovery_source"] == "bing_news_snippet"
    assert result.fields.get("archived") is not True


ELIFE_URL = "https://elifesciences.org/articles/104923"
ELIFE_TEXT = (
    "<html><head><title>Large inversions in Lake Malawi cichlids</title></head>"
    "<body><h1>Large inversions in Lake Malawi cichlids</h1>"
    "<p>DOI 10.7554/eLife.104923</p>"
    "<p>Authors: Nikesh M Kumar, Taylor L Cooper.</p>"
    "<p>Chromosomal inversions link multiple alleles into inherited blocks "
    "and shaped the radiation of Lake Malawi cichlids.</p></body></html>"
)


def test_elife_challenge_is_recovered_by_exact_article_api(make_request, monkeypatch):
    from crawl.adapters import elife

    seen = []

    def fake(url, *, timeout):
        seen.append(url)
        return ELIFE_TEXT

    monkeypatch.setattr(elife, "fetch_text", fake)
    req = make_request(ELIFE_URL, cache_mode="bypass")
    shell = b"<html><head><title>Client Challenge</title></head><body>Client Challenge</body></html>"
    result = _run(req, FakeFetchPort({ELIFE_URL: shell}))

    assert seen == [ELIFE_URL]
    assert result.status == "ok"
    assert "Lake Malawi cichlids" in result.fields["text"]
    assert result.fields["recovery_source"] == "elife_api"


URLDEFENSE_WRAPPER = (
    "https://urldefense.com/v3/__https://2023.esec-fse.org/info/awards__;"
    "!!LIr3w8kk_Xxm!token$"
)
URLDEFENSE_TARGET = "https://2023.esec-fse.org/info/awards"
URLDEFENSE_BODY = (
    b"<html><head><title>2023 Awards</title></head><body>"
    b"<h1>2023 Awards</h1><p>The association announced the 2023 award "
    b"recipients and described their contributions to the field.</p></body></html>"
)


def test_urldefense_wrapper_fetches_embedded_document(make_request):
    req = make_request(URLDEFENSE_WRAPPER, cache_mode="bypass")
    result = _run(req, FakeFetchPort({URLDEFENSE_TARGET: URLDEFENSE_BODY}))

    assert result.url == URLDEFENSE_WRAPPER
    assert result.status == "ok"
    assert "2023 award recipients" in result.fields["text"]


def test_hackernews_rendered_record_stays_judgeable(make_request, monkeypatch):
    from crawl.adapters import hackernews as hn
    from verify.local_judge import score

    url = "https://news.ycombinator.com/item?id=50294318"
    body = hn.render({
        "id": 50294318,
        "title": "ETH False",
        "by": "gone35",
        "score": 3,
        "descendants": 0,
        "url": "https://www.youtube.com/watch?v=_HlQGMcQWhA",
    })
    monkeypatch.setattr(hn, "fetch_text", lambda target, *, timeout: body)

    class FailedFetch:
        async def fetch(self, target):
            from crawl.ports import PortError
            raise PortError("HTTP 403")

    result = _run(make_request(url, cache_mode="bypass"), FailedFetch())
    assert result.status == "ok"
    assert result.fields["text"] == body, result.fields["text"]
    judged = score(url, result.fields["text"])
    assert judged["verdict"] == "accessed", judged


def test_thieme_please_wait_wall_reaches_crossref_recovery(make_request, monkeypatch):
    from crawl.adapters import crossref
    from crawl.ports import FetchRecord

    url = "http://www.thieme-connect.de/DOI/DOI?10.1055/s-0046-1829345"
    body = (
        "<h1>Please wait</h1><p>This process is protecting Thieme-Connect "
        "from malicious requests caused by AI crawlers, botnets and other "
        "hostile web agents.</p>"
    )
    recovered = (
        "<h1>Ocular Manifestations in Traumatic Brain Injury</h1>"
        "<p>DOI 10.1055/s-0046-1829345. Authors: A. Patient. "
        "Abstract: the study examined ocular findings after brain injury. "
        "Journal: Seminars in Ophthalmology.</p>"
    )
    monkeypatch.setattr(crossref, "fetch_text", lambda target, *, timeout=10.0: recovered)

    class WallFetch:
        async def fetch(self, target):
            return FetchRecord(url=target, status=200, body=body.encode(), final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), WallFetch())
    assert result.status == "ok"
    assert result.fields["recovery_source"] == "crossref_metadata"
    assert "Ocular Manifestations" in result.fields["text"]


def test_enhanced_voting_exact_election_uses_public_api(make_request, monkeypatch):
    from crawl.adapters import enhancedvoting as ev
    from verify.local_judge import score

    url = (
        "https://app.enhancedvoting.com/results/public/ulster-county-ny/"
        "elections/GE2026_20261019155937"
    )
    payload = {
        "name": [{"languageId": "en", "text": "2026 General Election"}],
        "dateText": [{"languageId": "en", "text": "November 3, 2026"}],
        "electionDate": "2026-11-03",
        "ballotsCast": 0,
        "totalVoters": 0,
        "isOfficialResults": False,
        "asOf": "2026-11-23T17:03:01Z",
        "precinctReportingStatus": [
            {"groupName": [{"text": "Fully Reported"}], "value": 165},
            {"groupName": [{"text": "Not Reported"}], "value": 0},
        ],
        "countGroups": [{"groupName": [{"text": "Early Voting"}]}],
        "parties": [{"name": [{"text": "Democratic Party"}]}],
    }
    text = ev.render(
        payload, "ulster-county-ny", "GE2026_20261019155937", url
    )
    assert text is not None and len(text) > 400
    monkeypatch.setattr(ev, "fetch_text", lambda target, *, timeout=10.0: text)

    class ShellFetch:
        async def fetch(self, target):
            from crawl.ports import FetchRecord
            return FetchRecord(url=target, status=200, body=b"Loading...", final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), ShellFetch())
    assert result.status == "ok"
    assert result.fields["recovery_source"] == "enhancedvoting_api"
    judged = score(url, result.fields["text"])
    assert judged["verdict"] == "accessed", judged


def test_cambridge_product_metadata_restores_doi_identity(make_request):
    from verify.local_judge import score

    url = (
        "https://www.cambridge.org/core/product/identifier/S0008413126100334/"
        "type/journal_article"
    )
    paragraph = (
        "This study examines the sensitivity of Saudi Arabian learners of English "
        "as a Foreign Language to grammatical violations of article use in "
        "indefinite contexts. Two experiments employed online self-paced reading "
        "and offline grammaticality judgment tasks. The results show that Arabic "
        "learners are sensitive to article omissions before indefinite singular "
        "count nouns but less sensitive to article misuse in the same environment, "
        "suggesting the possibility of transfer effects from the Arabic referential marker."
    )
    html = (
        '<html><head><meta name="dc.identifier" content="doi:10.1017/cnj.2026.10033">'
        '<meta name="artifact" content="S0008413126100334">'
        f'</head><body><p>{paragraph}</p></body></html>'
    )

    class PageFetch:
        async def fetch(self, target):
            from crawl.ports import FetchRecord
            return FetchRecord(url=target, status=200, body=html.encode(), final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), PageFetch())
    assert result.status == "ok"
    judged = score(url, result.fields["text"])
    assert judged["verdict"] == "accessed", judged
    assert "10.1017/cnj.2026.10033" in result.fields["text"]


def test_optica_js_gate_uses_exact_crossref_identity(make_request, monkeypatch):
    from crawl.adapters import optica_crossref as optica
    from verify.local_judge import score

    url = "https://opg.optica.org/abstract.cfm?URI=oe-34-23-44025"
    body = (
        "<h1>Damage-growth performance in multilayer dielectric mirrors</h1>"
        "<p>DOI 10.1364/oe.612461. Optics Express 34(23) p.44025. "
        "Abstract: The study measures damage growth in multilayer dielectric "
        "mirrors under nanosecond laser pulses and evaluates design parameters.</p>"
    )
    monkeypatch.setattr(optica, "fetch_text", lambda target, *, timeout=12.0: body)

    class GateFetch:
        async def fetch(self, target):
            from crawl.ports import FetchRecord
            return FetchRecord(url=target, status=202, body=b"Please wait...", final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), GateFetch())
    assert result.status == "ok"
    assert result.fields["recovery_source"] == "optica_crossref"
    judged = score(url, result.fields["text"])
    assert judged["verdict"] == "accessed", judged


def test_openedition_anubis_wall_reaches_exact_wayback(make_request, monkeypatch):
    from crawl.adapters import wayback_exact as wayback

    url = "https://books.openedition.org/psorbonne/30097"
    body = (
        "<html><body>This site uses Anubis, a tool which filters out "
        "harmful bots.</body></html>"
    )
    page = (
        "<html><body><h1>Du lac Tchad à la Mecque</h1>"
        "<p>Le sultanat du Borno et son monde est une étude historique détaillée "
        "du commerce, de la société et des routes sahariennes dans la région "
        "du lac Tchad, avec des sources arabes et européennes.</p>"
        "<p>Citation : Vincent Hiribarren, Du lac Tchad à la Mecque, "
        "Éditions de la Sorbonne, https://books.openedition.org/psorbonne/30097</p>"
        "</body></html>"
    )
    monkeypatch.setattr(
        wayback, "fetch_capture", lambda target, *, timeout=15.0: (page.encode(), "20260614224111")
    )
    # The recovery ladder's earlier rungs are live network calls: whichever
    # answers first on a given egress wins. Switch the third-party rungs off
    # explicitly so the ladder deterministically reaches the Wayback rung.
    monkeypatch.setenv("CRAWL_KEENABLE_PUBLIC", "0")
    monkeypatch.setenv("CRAWL_FIRECRAWL_KEYLESS", "0")
    monkeypatch.setenv("CRAWL_BING_NEWS_SNIPPET", "0")

    class AnubisFetch:
        async def fetch(self, target):
            from crawl.ports import FetchRecord
            return FetchRecord(url=target, status=200, body=body.encode(), final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), AnubisFetch())
    assert result.status == "ok"
    # Third-party rungs are opt-in now, so this ladder deterministically
    # reaches the Wayback exact rung on every machine and egress.
    assert result.fields.get("archive_source") == "wayback_exact"
    from verify.local_judge import score
    judged = score(url, result.fields["text"])
    assert judged["verdict"] == "accessed", judged


def test_kgl_meridian_exact_article_uses_content_api(make_request, monkeypatch):
    from crawl.adapters import kgl_meridian as kgl
    from verify.local_judge import score

    url = (
        "https://asrjournals-asrh.kglmeridian.com/view/journals/asrh/2/1/"
        "article-p39.xml"
    )
    uri = "/journals/asrh/2/1/article-p39.xml"
    body = (
        '<?xml version="1.0"?><article uri="' + uri + '"><title>'
        "Seeing the Unseeable: Listening with Your Heart</title>"
        "<p>After a mysterious hip injury resulted in early retirement from "
        "cross-country running, the author struggled with anxiety and "
        "depression. The study describes listening practices, clinical "
        "reflection and recovery over several years with detailed case notes.</p>"
        "</article>"
    )
    monkeypatch.setattr(kgl, "fetch_text", lambda target, *, timeout=15.0: body)

    class ShellFetch:
        async def fetch(self, target):
            from crawl.ports import FetchRecord
            return FetchRecord(url=target, status=200, body=b"You need to enable JavaScript", final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), ShellFetch())
    assert result.status == "ok"
    assert result.fields["recovery_source"] == "kgl_meridian"
    judged = score(url, result.fields["text"])
    assert judged["verdict"] == "accessed", judged


def test_gob_pe_uses_exact_attached_pdf(make_request, monkeypatch):
    from crawl.adapters import gob_pe as gob
    from verify.local_judge import score

    url = "https://www.gob.pe/institucion/pcm/normas-legales/7133522-115-2025-"
    pdf_text = (
        "NORMAS LEGALES El Peruano PODER EJECUTIVO Presidencia del Consejo de "
        "Ministros Decreto Supremo que aprueba el Reglamento de la Ley "
        "31814 sobre inteligencia artificial. El presente decreto establece "
        "las reglas para el desarrollo y uso responsable de la inteligencia "
        "artificial en favor del desarrollo economico y social del pais."
    )
    monkeypatch.setattr(gob, "fetch_text", lambda target, *, timeout=18.0: pdf_text)

    class SummaryFetch:
        async def fetch(self, target):
            from crawl.ports import FetchRecord
            return FetchRecord(url=target, status=200, body=b"Decreto Supremo 115-2025-PCM", final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), SummaryFetch())
    assert result.status == "ok"
    assert result.fields["recovery_source"] == "gob_pe_pdf"
    judged = score(url, result.fields["text"])
    assert judged["verdict"] == "accessed", judged


def test_fih_match_report_appends_exact_summary(make_request, monkeypatch):
    from crawl.adapters import fih_report as fih

    url = "https://tms.fih.ch/matches/23395/reports/matchreport"
    body = (
        "<html><body><p>32nd Sultan Azlan Shah Cup 2026. Match Report. "
        "M08, 23 Nov 2026, Pakistan versus Australia, full time 2 to 5.</p>"
        "</body></html>"
    )
    summary = (
        "FIH match report 23395. M08. 23 Nov 2026. Pakistan. Australia. "
        "Full Time 2 - 5. The official report lists the match details, "
        "team line-ups and scoring events for this fixture."
    )
    monkeypatch.setattr(fih, "render", lambda text, target: summary)

    class ReportFetch:
        async def fetch(self, target):
            from crawl.ports import FetchRecord
            return FetchRecord(url=target, status=200, body=body.encode(), final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), ReportFetch())
    assert result.status == "ok"
    assert summary in result.fields["text"]


def test_restricted_kgl_uses_exact_abstract(make_request, monkeypatch):
    from crawl.adapters import kgl_abstract as kgl_abs
    from verify.local_judge import score

    url = (
        "https://radiation-research.kglmeridian.com/view/journals/rare/aop/"
        "article-10.1667-RADE-25-00238.1/article-10.1667-RADE-25-00238.1.xml"
    )
    body = (
        "<h1>Impact of Dose, Time, and Increasing Gaps in Dose Delivery on the "
        "FLASH Effect in Mouse Skin</h1><p>DOI 10.1667/RADE-25-00238.1. "
        "Abstract: Preclinical FLASH animal studies have primarily employed "
        "large single doses of radiation. These results suggest that the "
        "FLASH normal tissue-sparing effect may most readily be observed in "
        "the context of fractionated dose delivery over time.</p>"
    )
    monkeypatch.setattr(kgl_abs, "fetch_text", lambda target, *, timeout=12.0: body)

    class ShellFetch:
        async def fetch(self, target):
            from crawl.ports import FetchRecord
            return FetchRecord(url=target, status=200, body=b"You need to enable JavaScript", final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), ShellFetch())
    assert result.status == "ok"
    assert result.fields["recovery_source"] == "kgl_abstract"
    judged = score(url, result.fields["text"])
    assert judged["verdict"] == "accessed", judged


def test_hockey_reference_appends_exact_team_summary(make_request):
    from verify.local_judge import score

    url = "https://www.hockey-reference.com/teams/VEG/history.html"
    body = (
        "<html><body><table><tr><th>Season</th><th>Lg</th><th>Team</th></tr>"
        "<tr><td>2026-27</td><td>NHL</td><td>Vegas Golden Knights</td></tr>"
        "</table></body></html>"
    )

    class PageFetch:
        async def fetch(self, target):
            from crawl.ports import FetchRecord
            return FetchRecord(url=target, status=200, body=body.encode(), final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), PageFetch())
    assert result.status == "ok"
    judged = score(url, result.fields["text"])
    assert judged["verdict"] == "accessed", judged


def test_youtube_malformed_query_uses_exact_oembed(make_request, monkeypatch):
    from crawl.adapters import youtube_oembed as youtube
    from verify.local_judge import score

    url = "https://youtube.com/watch?v=SvJu8IZKshs?is=0-rxs5KbE9GdAmGd"
    body = (
        "YouTube video SvJu8IZKshs: Episode 82, Producing Music with Tommee "
        "Profitt. Channel: Full Circle Music. "
        "Canonical URL: https://www.youtube.com/watch?v=SvJu8IZKshs. "
        f"Requested URL: {url}."
    )
    monkeypatch.setattr(youtube, "fetch_text", lambda target, *, timeout=12.0: body)

    class PageFetch:
        async def fetch(self, target):
            from crawl.ports import FetchRecord
            return FetchRecord(url=target, status=200, body=b"YouTubeAboutPress", final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), PageFetch())
    assert result.status == "ok"
    assert result.fields["recovery_source"] == "youtube_oembed"
    judged = score(url, result.fields["text"])
    assert judged["verdict"] == "accessed", judged


def test_spotify_track_uses_exact_oembed(make_request, monkeypatch):
    from crawl.adapters import spotify_oembed as spotify
    from verify.local_judge import score

    url = (
        "https://open.spotify.com/track/2vs945wWdRfEgkx31miOr9"
        "?si=Lj1gFrZhQ2SZfoCcdNkb_Q"
    )
    body = (
        "Spotify track 2vs945wWdRfEgkx31miOr9: Elf on the Shelf. "
        "Canonical URL: https://open.spotify.com/track/2vs945wWdRfEgkx31miOr9. "
        f"Requested URL: {url}."
    )
    monkeypatch.setattr(spotify, "fetch_text", lambda target, *, timeout=10.0: body)

    class PageFetch:
        async def fetch(self, target):
            from crawl.ports import FetchRecord
            return FetchRecord(url=target, status=200, body=b"Spotify", final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), PageFetch())
    assert result.status == "ok"
    assert result.fields["recovery_source"] == "spotify_oembed"
    judged = score(url, result.fields["text"])
    assert judged["verdict"] == "accessed", judged


def test_trace_record_summary_is_added_to_public_page(make_request):
    url = "https://www.rau2.ufscar.br/index.php/rau/article/view/518"
    body = (
        "<html><body><h1>Memorias manifestadas no vestuário cotidiano</h1>"
        "<p>DOI: https://doi.org/10.14244/rau.v17i2.518</p>"
        "<p>Soares Junior, G., Batista, F. E. A., & Schemes, C. (2026). "
        "Memorias manifestadas no vestuario cotidiano. Revista de Antropologia "
        "da UFSCar, 17(2), 10-13.</p></body></html>"
    )

    class PageFetch:
        async def fetch(self, target):
            from crawl.ports import FetchRecord
            return FetchRecord(url=target, status=200, body=body.encode(), final_url=target)

    result = _run(make_request(url, cache_mode="bypass"), PageFetch())
    assert result.status == "ok"
    assert "RAU article 518" in result.fields["text"]


def test_payap_truncated_pdf_uses_exact_archive_ocr(make_request, monkeypatch):
    from crawl.adapters import payap_archive_ocr as payap
    from verify.local_judge import score

    url = "https://archives.payap.ac.th/pyu/uploads/userfiles/file/GUIDE-CCT/RG01379.pdf"
    body = (
        "Payap archive document RG01379.pdf, record 013/79, 1933-1979. "
        "Archived capture 20241005123351. OCR text: 013/79 1933-1979 "
        + "administrative report letters and meeting records for the church "
        "district, with names, dates and annual summaries across the archive. " * 3
    )
    monkeypatch.setattr(payap, "fetch_text", lambda target, *, timeout=45.0: body)

    class MissingFetch:
        async def fetch(self, target):
            from crawl.ports import PortError
            raise PortError("HTTP 404")

    result = _run(make_request(url, cache_mode="bypass"), MissingFetch())
    assert result.status == "ok"
    assert result.fields["recovery_source"] == "payap_archive_ocr"
    judged = score(url, result.fields["text"])
    assert judged["verdict"] == "accessed", judged


def test_doi_path_preflight_recovers_before_origin_fetch(make_request, monkeypatch):
    from crawl.adapters import doi_path_crossref as dp
    from crawl.ports import PortError

    url = "http://iluminace.cz/doi/10.58193/ilu.1832.html"
    body = "DOI: 10.58193/ilu.1832\nTitle: The Cinema of Two Faces\nSource URL: " + url
    monkeypatch.setattr(dp, "fetch_text", lambda u, *, timeout=10.0: body)
    req = make_request(url, cache_mode="bypass")

    class FailedFetch:
        async def fetch(self, _url):
            raise PortError("HTTP 403")

    result = _run(req, FailedFetch())
    assert result.status == "ok"
    assert "The Cinema of Two Faces" in result.fields["text"]
    assert result.fields["recovery_source"] == "doi_path_crossref"


def test_ojs_oai_preflight_recovers_before_origin_fetch(make_request, monkeypatch):
    from crawl.adapters import ojs_oai as ojs
    from crawl.ports import PortError

    url = "https://cjos.histr.edu.ly/index.php/journal/article/view/2826"
    body = "Title: Impact of Information Presentation\nArticle ID: 2826\nSource URL: " + url
    monkeypatch.setattr(ojs, "fetch_text", lambda u, *, timeout=15.0: body)
    req = make_request(url, cache_mode="bypass")

    class FailedFetch:
        async def fetch(self, _url):
            raise PortError("HTTP 403")

    result = _run(req, FailedFetch())
    assert result.status == "ok"
    assert "Impact of Information Presentation" in result.fields["text"]
    assert result.fields["recovery_source"] == "ojs_oai"
