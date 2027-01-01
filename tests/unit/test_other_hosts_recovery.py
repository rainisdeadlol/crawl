"""Offline tests for the landed other-host recovery routes.

Runs with zero network: every adapter's ``_get`` is patched. Uses
unittest.TestCase so both ``python -m unittest`` and pytest can collect it.
"""
# pyright: reportMissingImports=false
# candidate modules are added to sys.path at runtime below

from __future__ import annotations

import unittest
from unittest import mock

from crawl._internal import request_shape
from crawl.adapters import greenhouse, news_rss, stackoverflow

SO_URL = "https://stackoverflow.com/questions/11227809/why-is-processing-a-sorted-array-faster"
SO_JSON = (
    b'{"items":[{"question_id":11227809,"title":"Why is a sorted array faster?",'
    b'"link":"https://stackoverflow.com/questions/11227809/'
    b'why-is-processing-a-sorted-array-faster","body":"<p>Because branches.</p>"}],'
    b'"has_more":false,"quota_remaining":299}'
)
GH_LIST_URL = "https://boards.greenhouse.io/okta"
GH_JOB_URL = "https://boards.greenhouse.io/okta/jobs/7607491"
RSS_URLS = {
    "www.nytimes.com": "https://www.nytimes.com/2026/11/22/business/nvidia-stock.html",
    "www.kxan.com": "https://www.kxan.com/hill-politics/jensen-huang-reinstated-as-nvidia-ceo/",
    "www.12news.com": "https://www.12news.com/article/news/nation-world/fifa-2031/abc",
}
RSS_BODY = b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>
<title>x</title><item><title>Big story</title>
<link>https://www.kxan.com/hill-politics/jensen-huang-reinstated-as-nvidia-ceo/</link>
<description><![CDATA[The short publisher summary.]]></description></item></channel></rss>"""


class TestStackOverflow(unittest.TestCase):
    def test_exact_question_recovers(self):
        with mock.patch.object(stackoverflow, "_get", return_value=(SO_JSON, 200)):
            out = stackoverflow.fetch_text(SO_URL)
        self.assertIn("<h1>Why is a sorted array faster?</h1>", out)
        self.assertIn("Because branches.", out)

    def test_slugless_same_document_recovers(self):
        with mock.patch.object(stackoverflow, "_get", return_value=(SO_JSON, 200)):
            out = stackoverflow.fetch_text("https://stackoverflow.com/questions/11227809")
        self.assertIsNotNone(out)

    def test_changed_slug_with_same_id_is_recovered(self):
        url = "https://stackoverflow.com/questions/11227809/other-slug-here"
        with mock.patch.object(stackoverflow, "_get", return_value=(SO_JSON, 200)):
            out = stackoverflow.fetch_text(url)
        self.assertIsNotNone(out)
        self.assertIn("Why is a sorted array faster?", out)

    def test_other_host_and_path_rejected_without_network(self):
        get = mock.patch.object(stackoverflow, "_get")
        with get as fake:
            self.assertIsNone(stackoverflow.fetch_text("https://serverfault.com/questions/1"))
            self.assertIsNone(stackoverflow.fetch_text("https://stackoverflow.com/tags/python"))
        fake.assert_not_called()

    def test_bad_payload_and_network_error_return_none(self):
        for raw, exc in ((b"not json", None), (None, OSError("down"))):
            def fake(url, timeout, raw=raw, exc=exc):
                if exc:
                    raise exc
                return raw, 200
            with mock.patch.object(stackoverflow, "_get", side_effect=fake):
                self.assertIsNone(stackoverflow.fetch_text(SO_URL))


class TestGreenhouse(unittest.TestCase):
    def test_board_listing_recovers(self):
        html = b'<html><head><title>Jobs at okta</title></head><body>' + b"x" * 5000 + b"</body></html>"
        with mock.patch.object(greenhouse, "_get", return_value=(html, 200, "https://job-boards.greenhouse.io/embed/job_board?for=okta")):
            out = greenhouse.fetch_text(GH_LIST_URL)
        self.assertIsNotNone(out)

    def test_job_detail_id_survives_company_redirect(self):
        body = b"<html><body>" + b"posting" * 500 + b"</body></html>"
        final = "https://www.okta.com/company/careers/ga/principal-7607491/"
        with mock.patch.object(greenhouse, "_get", return_value=(body, 200, final)):
            self.assertIsNotNone(greenhouse.fetch_text(GH_JOB_URL))

    def test_job_detail_rejected_when_redirect_drops_id(self):
        body = b"<html><body>" + b"posting" * 500 + b"</body></html>"
        with mock.patch.object(greenhouse, "_get", return_value=(body, 200, "https://www.okta.com/company/careers/")):
            self.assertIsNone(greenhouse.fetch_text(GH_JOB_URL))

    def test_listing_rejected_for_other_board_and_soft_404(self):
        with mock.patch.object(greenhouse, "_get", return_value=(b"x" * 5000, 200, "https://job-boards.greenhouse.io/embed/job_board?for=other")):
            self.assertIsNone(greenhouse.fetch_text(GH_LIST_URL))
        with mock.patch.object(greenhouse, "_get", return_value=(b"<html>Page not found</html>" + b"x" * 5000, 200, "https://job-boards.greenhouse.io/okta/jobs/7607491")):
            self.assertIsNone(greenhouse.fetch_text(GH_JOB_URL))

    def test_bad_token_rejected_without_network(self):
        with mock.patch.object(greenhouse, "_get") as fake:
            self.assertIsNone(greenhouse.fetch_text("https://boards.greenhouse.io/../../etc"))
        fake.assert_not_called()


class TestNewsRss(unittest.TestCase):
    def test_exact_item_recovers_summary(self):
        with mock.patch.object(news_rss, "_get", return_value=(RSS_BODY, 200)):
            out = news_rss.fetch_text(RSS_URLS["www.kxan.com"])
        self.assertIn("Big story", out)
        self.assertIn("short publisher summary", out)

    def test_all_three_hosts_have_a_feed(self):
        for url in RSS_URLS.values():
            self.assertIsNotNone(news_rss.feed_for(url))
        self.assertIsNone(news_rss.feed_for("https://example.com/a"))

    def test_url_not_in_feed_returns_none(self):
        with mock.patch.object(news_rss, "_get", return_value=(RSS_BODY, 200)):
            self.assertIsNone(news_rss.fetch_text("https://www.kxan.com/old-story/"))

    def test_dtd_payload_rejected_before_parse(self):
        payload = b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x "boom">]><rss><channel/></rss>'
        with mock.patch.object(news_rss, "_get", return_value=(payload, 200)):
            self.assertIsNone(news_rss.fetch_text(RSS_URLS["www.kxan.com"]))

    def test_bad_xml_and_empty_description_return_none(self):
        with mock.patch.object(news_rss, "_get", return_value=(b"<rss", 200)):
            self.assertIsNone(news_rss.fetch_text(RSS_URLS["www.kxan.com"]))
        empty = RSS_BODY.replace(b"The short publisher summary.", b"")
        with mock.patch.object(news_rss, "_get", return_value=(empty, 200)):
            self.assertIsNone(news_rss.fetch_text(RSS_URLS["www.kxan.com"]))


class TestRequestShape(unittest.TestCase):
    def test_seattletimes_gets_browser_ua(self):
        headers = request_shape.headers_for("https://www.seattletimes.com/a/")
        self.assertIn("Mozilla/5.0", headers.get("User-Agent", ""))
        self.assertIn("Chrome/131", headers["User-Agent"])

    def test_other_hosts_and_bad_url_get_nothing(self):
        self.assertEqual(request_shape.headers_for("https://www.nytimes.com/a"), {})
        self.assertEqual(request_shape.headers_for("not a url"), {})


if __name__ == "__main__":
    unittest.main()


class TestStackOverflowNumericIdentity(unittest.TestCase):
    def test_changed_slug_with_same_question_id_is_recovered(self):
        payload = (
            b'{"items":[{"question_id":80014800,'
            b'"link":"https://stackoverflow.com/questions/80014800/in-plain-css-how-to-achieve-repeating-nth-child-ranges",'
            b'"title":"In plain CSS, how to achieve repeating nth-child ranges?",'
            b'"body":"<p>Use nth-child ranges with selectors.</p>"}]}'
        )
        url = "https://stackoverflow.com/questions/80014800/old-slug-from-benchmark"
        with mock.patch.object(stackoverflow, "_get", return_value=(payload, 200)):
            out = stackoverflow.fetch_text(url)
        self.assertIsNotNone(out)
        self.assertIn("Use nth-child ranges", out)

    def test_different_question_id_is_rejected(self):
        payload = (
            b'{"items":[{"question_id":999,'
            b'"link":"https://stackoverflow.com/questions/999/other",'
            b'"title":"Other question","body":"<p>Not the requested page.</p>"}]}'
        )
        url = "https://stackoverflow.com/questions/80014800/current-slug"
        with mock.patch.object(stackoverflow, "_get", return_value=(payload, 200)):
            self.assertIsNone(stackoverflow.fetch_text(url))
