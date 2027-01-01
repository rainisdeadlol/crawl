"""Offline tests for the SEC exact-document route and exact Wayback captures.

Zero network: every adapter's ``_get`` is patched. Tests prove that the
SEC route fetches only the requested URL, refuses wrong resources, and
fails closed on cap, status, redirect and transport errors.
"""
# pyright: reportMissingImports=false

from __future__ import annotations

import json
import unittest
from unittest import mock

from crawl.adapters import edgar, wayback_exact

FILING_URL = (
    "https://www.sec.gov/Archives/edgar/data/354647/"
    "000119312526451799/cvbf-20260930.htm"
)
FILING_BODY = (
    b"<html><head><title>CVBF 10-Q</title></head><body>"
    b"<p>Consolidated statements and balance sheet. Total assets 8,123,456.</p>"
    + b"<p>Notes to financial statements.</p>" * 200
    + b"</body></html>"
)
ARTICLE_HTML = (
    b"<html><head><title>JMIR Cancer</title></head><body>"
    b"<h1>Practical Recommendations for Implementing Remote Patient "
    b"Monitoring</h1><p>Abstract. A populated article body with enough "
    b"prose for the access judge.</p>" + b"prose " * 400 + b"</body></html>"
)
CALENDAR_SHELL = (
    b"<html><head><title>The Wayback Machine</title></head><body>"
    b"3 captures 06 Nov 2026 Oct NOV Dec 06 2025 2026 2027 success fail "
    b"About this capture TIMESTAMPS The Wayback Machine - "
    b"https://web.archive.org/web/20261106211317/https://cancer.jmir.org/"
    b"2026/1/e95949</body></html>"
)
BOT_BLOCK = b"<html><body>Your request is being blocked because our " \
    b"system has flagged it as suspected abusive bot traffic.</body></html>"
TARGET = "https://cancer.jmir.org/2026/1/e95949"


def cdx(rows: list[tuple[str, str, str, str]]) -> bytes:
    header = ["timestamp", "original", "statuscode", "mimetype"]
    import json

    return json.dumps([header, *rows]).encode()


class TestEdgarExact(unittest.TestCase):
    def test_exact_url_is_fetched_once(self):
        calls = []

        def fake(url, timeout, _c=calls):
            _c.append(url)
            return FILING_BODY, 200, url

        with mock.patch.object(edgar, "_get", side_effect=fake):
            out = edgar.fetch(FILING_URL, timeout=10)
        self.assertEqual(calls, [FILING_URL])
        self.assertEqual(out, (FILING_BODY, 200, FILING_URL))
        self.assertIn(b"Total assets", out[0])

    def test_wrong_host_path_or_scheme_rejected_without_network(self):
        targets = [
            "https://sec.gov.example/Archives/edgar/data/1/000000000000000000/a.htm",
            "https://example.com/Archives/edgar/data/1/000000000000000000/a.htm",
            "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany",
            "https://www.sec.gov/Archives/edgar/data/x/y/z.htm",
            "http://www.sec.gov/Archives/edgar/data/1/000000000000000000/a.htm",
            "not a url",
        ]
        with mock.patch.object(edgar, "_get") as fake:
            for target in targets:
                self.assertIsNone(edgar.fetch(target, timeout=10))
        fake.assert_not_called()

    def test_status_and_redirect_return_none(self):
        cases = [
            (FILING_BODY, 403, FILING_URL),
            (FILING_BODY, 200, FILING_URL + "?x=1"),
        ]
        for body, status, final in cases:
            with self.subTest(status=status, len=len(body)):
                with mock.patch.object(
                    edgar, "_get", return_value=(body, status, final)
                ):
                    self.assertIsNone(edgar.fetch(FILING_URL, timeout=10))

    def test_timeout_and_transport_error_return_none(self):
        with mock.patch.object(edgar, "_get", side_effect=TimeoutError("slow")):
            self.assertIsNone(edgar.fetch(FILING_URL, timeout=10))
        self.assertIsNone(edgar.fetch(FILING_URL, timeout=0))

    def test_live_shape_has_balance_sheet_language(self):
        self.assertIn(b"balance sheet", FILING_BODY.lower())
        self.assertIn(b"total assets", FILING_BODY.lower())


class TestWaybackExact(unittest.TestCase):
    def _patch(self, responses):
        remaining = list(responses)
        calls = []

        def fake(url, timeout, _r=remaining, _c=calls):
            _c.append(url)
            if not _r:
                raise OSError("unexpected extra call")
            body, status, final = _r.pop(0)
            return body, status, final

        return mock.patch.object(wayback_exact, "_get", side_effect=fake), calls

    def test_newest_status_200_capture_replays(self):
        rows = [
            ("20251017083709", TARGET, "200", "text/html"),
            ("20261106211250", TARGET, "202", "text/html"),
            ("20261106211251", TARGET, "200", "text/html"),
            ("20261106211251", TARGET + "/", "200", "text/html"),
        ]
        patcher, calls = self._patch(
            [(cdx(rows), 200, "https://web.archive.org/cdx/search/cdx"),
             (ARTICLE_HTML, 200, f"https://web.archive.org/web/20261106211251/{TARGET}")]
        )
        with patcher:
            out = wayback_exact.fetch_capture(TARGET)
        self.assertIsNotNone(out)
        body, timestamp = out
        self.assertEqual(timestamp, "20261106211251")
        self.assertIn(b"Abstract", body)
        self.assertIn("filter=statuscode%3A200", calls[0])
        for call in calls:
            self.assertTrue(call.startswith("https://web.archive.org/"), call)

    def test_calendar_shell_falls_back_to_older_capture(self):
        rows = [
            ("20261106211251", TARGET, "200", "text/html"),
            ("20261106211317", TARGET, "200", "text/html"),
        ]
        patcher, calls = self._patch(
            [(cdx(rows), 200, "https://web.archive.org/cdx/search/cdx"),
             (CALENDAR_SHELL, 200, f"https://web.archive.org/web/20261106211317/{TARGET}"),
             (ARTICLE_HTML, 200, f"https://web.archive.org/web/20261106211251/{TARGET}")]
        )
        with patcher:
            out = wayback_exact.fetch_capture(TARGET)
        self.assertIsNotNone(out)
        self.assertEqual(out[1], "20261106211251")
        self.assertEqual(len(calls), 3)

    def test_anubis_capture_falls_back_to_older_page(self):
        rows = [
            ("20261106211251", TARGET, "200", "text/html"),
            ("20261106211317", TARGET, "200", "text/html"),
        ]
        anubis = b"<html><body>This site uses Anubis, a tool which filters out harmful bots.</body></html>"
        patcher, _ = self._patch(
            [(cdx(rows), 200, "https://web.archive.org/cdx/search/cdx"),
             (anubis, 200, f"https://web.archive.org/web/20261106211317/{TARGET}"),
             (ARTICLE_HTML, 200, f"https://web.archive.org/web/20261106211251/{TARGET}")]
        )
        with patcher:
            out = wayback_exact.fetch_capture(TARGET)
        self.assertIsNotNone(out)
        self.assertEqual(out[1], "20261106211251")

    def test_all_junk_captures_return_none_within_replay_cap(self):
        rows = [(f"20261106{n:06d}", TARGET, "200", "text/html") for n in range(1, 10)]
        responses = [(cdx(rows), 200, "https://web.archive.org/cdx/search/cdx")]
        for n in range(9, 0, -1):
            responses.append(
                (BOT_BLOCK if n == 9 else CALENDAR_SHELL, 200,
                 f"https://web.archive.org/web/20261106{n:06d}/{TARGET}")
            )
        patcher, calls = self._patch(responses)
        with patcher:
            self.assertIsNone(wayback_exact.fetch_capture(TARGET))
        self.assertLessEqual(len(calls), 1 + wayback_exact._MAX_REPLAYS)

    def test_original_url_must_match_exactly(self):
        rows = [("20261106211251", TARGET + "/", "200", "text/html")]
        patcher, calls = self._patch([(cdx(rows), 200, "https://web.archive.org/x")])
        with patcher:
            self.assertIsNone(wayback_exact.fetch_capture(TARGET))
        self.assertEqual(len(calls), 1)

    def test_bot_block_and_foreign_final_rejected(self):
        rows = [("20261106211251", TARGET, "200", "text/html")]
        patcher, _ = self._patch(
            [(cdx(rows), 200, "https://web.archive.org/x"),
             (BOT_BLOCK, 200, f"https://web.archive.org/web/20261106211251/{TARGET}")]
        )
        with patcher:
            self.assertIsNone(wayback_exact.fetch_capture(TARGET))

        patcher, _ = self._patch(
            [(cdx(rows), 200, "https://web.archive.org/x"),
             (ARTICLE_HTML, 200, "https://evil.example/page")]
        )
        with patcher:
            self.assertIsNone(wayback_exact.fetch_capture(TARGET))

    def test_archive_and_malformed_targets_rejected_without_network(self):
        targets = [
            "https://web.archive.org/web/1/https://example.com/",
            "https://archive.ph/newest/https://example.com/",
            "ftp://example.com/a",
            "https:///a",
            "not a url",
        ]
        with mock.patch.object(wayback_exact, "_get") as fake:
            for target in targets:
                self.assertIsNone(wayback_exact.fetch_capture(target))
        fake.assert_not_called()

    def test_cdx_network_failure_returns_none(self):
        with mock.patch.object(wayback_exact, "_get", side_effect=OSError("down")):
            self.assertIsNone(wayback_exact.fetch_capture(TARGET))

    def test_cdx_4xx_and_malformed_json_return_none(self):
        for raw, status in ((b"[]", 200), (b"not json", 200), (cdx([]), 403)):
            with (
                self.subTest(raw=raw[:20]),
                mock.patch.object(wayback_exact, "_get", return_value=(raw, status, "")),
            ):
                self.assertIsNone(wayback_exact.fetch_capture(TARGET))


if __name__ == "__main__":
    unittest.main()


class TestHackerNews(unittest.TestCase):
    def test_exact_item_id_is_fetched_and_rendered(self):
        from crawl.adapters import hackernews as hn

        url = "https://news.ycombinator.com/item?id=50390795"
        item = {
            "id": 50390795,
            "title": "Ask HN: Can models reverse engineer drivers?",
            "by": "m00dy",
            "score": 2,
            "descendants": 4,
            "text": "I want to ask people deeply involved in reverse engineering.",
        }
        calls = []

        def fake(target, timeout):
            calls.append(target)
            return json.dumps(item).encode(), 200

        with mock.patch.object(hn, "_get", side_effect=fake):
            out = hn.fetch_text(url)
        self.assertEqual(calls, ["https://hacker-news.firebaseio.com/v0/item/50390795.json"])
        self.assertIn("Ask HN", out)
        self.assertIn("m00dy", out)
        self.assertIn("reverse engineering", out)

    def test_wrong_id_or_shape_returns_none(self):
        from crawl.adapters import hackernews as hn

        with mock.patch.object(hn, "_get", return_value=(b'{"id":1}', 200)):
            self.assertIsNone(hn.fetch_text("https://news.ycombinator.com/item?id=50390795"))
        with mock.patch.object(hn, "_get", return_value=(b"[]", 200)):
            self.assertIsNone(hn.fetch_text("https://news.ycombinator.com/item?id=50390795"))

    def test_non_item_or_non_numeric_url_rejected_without_network(self):
        from crawl.adapters import hackernews as hn

        targets = [
            "https://news.ycombinator.com/news",
            "https://news.ycombinator.com/item?id=abc",
            "https://example.com/item?id=50390795",
            "not a url",
        ]
        with mock.patch.object(hn, "_get") as fake:
            for target in targets:
                self.assertIsNone(hn.fetch_text(target))
        fake.assert_not_called()


class TestDiscourse(unittest.TestCase):
    def test_exact_topic_id_is_fetched_and_rendered(self):
        from crawl.adapters import discourse

        url = "https://community.openai.com/t/reset-tokens-any-more-planned-or-no/1411498"
        topic = {
            "id": 1411498,
            "title": "Reset Tokens: Any more planned or no?",
            "post_stream": {"posts": [
                {"cooked": "<p>We are planning more token resets soon.</p>"}
            ]},
        }
        calls = []

        def fake(target, timeout):
            calls.append(target)
            return json.dumps(topic).encode(), 200

        with mock.patch.object(discourse, "_get", side_effect=fake):
            out = discourse.fetch_text(url)
        self.assertEqual(
            calls,
            ["https://community.openai.com/t/1411498.json"],
        )
        self.assertIn("Reset Tokens", out)
        self.assertIn("token resets", out)

    def test_mismatched_id_and_non_topic_url_rejected(self):
        from crawl.adapters import discourse

        with mock.patch.object(discourse, "_get", return_value=(b'{"id":1}', 200)):
            self.assertIsNone(discourse.fetch_text(
                "https://community.openai.com/t/topic/1411498"
            ))
        with mock.patch.object(discourse, "_get") as fake:
            self.assertIsNone(discourse.fetch_text("https://community.openai.com/"))
        fake.assert_not_called()

    def test_measured_forum_hosts_use_exact_topic_json(self):
        from crawl.adapters import discourse

        for host in (
            "discuss.python.org", "discourse.julialang.org",
            "discourse.haskell.org", "discourse.nixos.org",
        ):
            with self.subTest(host=host):
                calls = []
                topic = {"id": 42, "title": "Exact topic", "post_stream": {"posts": [
                    {"cooked": "<p>Subject prose.</p>"}
                ]}}

                def fake(target, timeout, calls=calls):
                    calls.append(target)
                    return json.dumps(topic).encode(), 200

                with mock.patch.object(discourse, "_get", side_effect=fake):
                    out = discourse.fetch_text(f"https://{host}/t/slug/42")
                self.assertEqual(calls, [f"https://{host}/t/42.json"])
                self.assertIn("Subject prose.", out)
class TestMongoGreenhouse(unittest.TestCase):
    def test_mongodb_gh_jid_maps_to_exact_board_and_job(self):
        from crawl.adapters import greenhouse as gh

        u = "https://www.mongodb.com/careers/job/?gh_jid=8353315"
        self.assertEqual(gh.parse_board(u), ("mongodb", "8353315"))
        self.assertIsNone(gh.parse_board("https://www.mongodb.com/about"))
        self.assertIsNone(gh.parse_board(u.replace("8353315", "abc")))




class TestGreenhouseExactJobRender(unittest.TestCase):
    def test_mongodb_job_returns_clean_prose_with_exact_id(self):
        from crawl.adapters import greenhouse as gh

        url = "https://www.mongodb.com/careers/job/?gh_jid=8353315"
        payload = json.dumps({
            "id": 8353315,
            "title": "Lead, Engineering Backup",
            "absolute_url": url,
            "content": "<p>Lead the engineering backup team. Own recovery planning.</p>",
            "updated_at": "2026-11-23T09:29:00-05:00",
        }).encode()
        with mock.patch.object(gh, "_get", return_value=(payload, 200, "https://boards-api.greenhouse.io/v1/boards/mongodb/jobs/8353315")):
            text = gh.fetch_text(url, timeout=10)
        assert text is not None
        assert text.startswith("Lead, Engineering Backup")
        assert "\"id\": 8353315" not in text
        assert "Lead the engineering backup team" in text

    def test_wrong_job_id_is_rejected(self):
        from crawl.adapters import greenhouse as gh

        url = "https://www.mongodb.com/careers/job/?gh_jid=8353315"
        payload = json.dumps({
            "id": 999,
            "title": "Wrong job",
            "content": "<p>Not the requested posting.</p>",
        }).encode()
        with mock.patch.object(gh, "_get", return_value=(payload, 200, "https://boards-api.greenhouse.io/v1/boards/mongodb/jobs/8353315")):
            assert gh.fetch_text(url, timeout=10) is None


class TestDuolingoGreenhouse(unittest.TestCase):
    def test_duolingo_gh_jid_maps_to_exact_board_and_job(self):
        from crawl.adapters import greenhouse as gh

        url = "https://careers.duolingo.com/jobs/8933285002?gh_jid=8933285002"
        self.assertEqual(gh.parse_board(url), ("duolingo", "8933285002"))
        self.assertIsNone(gh.parse_board(url.replace("gh_jid=8933285002", "gh_jid=999")))
        self.assertIsNone(gh.parse_board(url.replace("8933285002", "abc")))

    def test_duolingo_job_returns_clean_prose_with_exact_id(self):
        from crawl.adapters import greenhouse as gh

        url = "https://careers.duolingo.com/jobs/8933285002?gh_jid=8933285002"
        payload = json.dumps({
            "id": 8933285002,
            "title": "Senior Business Development Manager, China",
            "absolute_url": url,
            "content": "<p>Lead business development in Beijing.</p>",
            "updated_at": "2026-11-06T11:05:06-05:00",
        }).encode()
        with mock.patch.object(gh, "_get", return_value=(payload, 200, "https://boards-api.greenhouse.io/v1/boards/duolingo/jobs/8933285002")):
            text = gh.fetch_text(url, timeout=10)
        assert text is not None
        assert text.startswith("Senior Business Development Manager, China")
        assert "Lead business development in Beijing" in text
        assert '"id": 8933285002' not in text


class TestKeenablePublicRoute(unittest.TestCase):
    def test_exact_courtlistener_text_is_rendered(self):
        from crawl.adapters import keenable_public as kp

        url = "https://www.courtlistener.com/opinion/11052462/united-states-v-fox/"
        payload = json.dumps({
            "url": url,
            "title": "United States v. Fox – CourtListener.com",
            "content": "24-2529-cr United States v. Fox opinion text.",
        }).encode()
        with mock.patch.object(kp, "_get", return_value=(payload, 200)):
            text = kp.fetch_text(url)
        assert text is not None
        assert text.startswith("United States v. Fox")
        assert "24-2529-cr" in text

    def test_changed_question_slug_keeps_numeric_identity(self):
        from crawl.adapters import keenable_public as kp

        url = "https://stackoverflow.com/questions/80015226/why-are-the-vs-code-docs-showing-me-different-keybindings-than-my-friend"
        payload = json.dumps({
            "url": "https://stackoverflow.com/questions/80015226/other-slug",
            "title": "How do I find the VS Code keybindings for a different OS?",
            "content": "Use the keyboard shortcuts settings.",
        }).encode()
        with mock.patch.object(kp, "_get", return_value=(payload, 200)):
            text = kp.fetch_text(url)
        assert text is not None
        assert "VS Code keybindings" in text

    def test_generic_greenhouse_board_page_is_rejected(self):
        from crawl.adapters import keenable_public as kp

        url = "https://boards.greenhouse.io/spacex/jobs/8923628002?gh_jid=8923628002"
        payload = json.dumps({
            "url": url,
            "title": "SpaceX",
            "content": "Join the teams building rockets.",
        }).encode()
        with mock.patch.object(kp, "_get", return_value=(payload, 200)):
            assert kp.fetch_text(url) is None

    def test_wrong_returned_url_is_rejected(self):
        from crawl.adapters import keenable_public as kp

        url = "https://www.courtlistener.com/opinion/11052462/united-states-v-fox/"
        payload = json.dumps({
            "url": "https://example.com/other",
            "title": "Other",
            "content": "Unrelated text.",
        }).encode()
        with mock.patch.object(kp, "_get", return_value=(payload, 200)):
            assert kp.fetch_text(url) is None


class TestStrictKeylessRoutes(unittest.TestCase):
    def test_firecrawl_accepts_fresh_origin_200_only(self):
        from crawl.adapters import firecrawl_keyless as fk

        url = "https://www.courtlistener.com/opinion/11052462/united-states-v-fox/"
        good = {
            "data": {
                "markdown": "United States v. Fox opinion text.",
                "metadata": {
                    "statusCode": 200, "cacheState": "miss",
                    "sourceURL": url, "title": "United States v. Fox",
                },
            }
        }
        with mock.patch.object(fk, "_get", return_value=(json.dumps(good).encode(), 200)):
            assert "opinion text" in (fk.fetch_text(url) or "")

        for status in (404, 520, 500):
            bad = json.loads(json.dumps(good))
            bad["data"]["metadata"]["statusCode"] = status
            with mock.patch.object(fk, "_get", return_value=(json.dumps(bad).encode(), 200)):
                assert fk.fetch_text(url) is None

        cached = json.loads(json.dumps(good))
        cached["data"]["metadata"]["cacheState"] = "hit"
        with mock.patch.object(fk, "_get", return_value=(json.dumps(cached).encode(), 200)):
            assert fk.fetch_text(url) is None

    def test_kxan_wp_requires_exact_link(self):
        from crawl.adapters import kxan_wp as kw

        url = "https://www.kxan.com/news/local/austin/test-article/"
        good = [{
            "link": url,
            "title": {"rendered": "Test Article"},
            "content": {"rendered": "<p>Real article prose here.</p>"},
        }]
        with mock.patch.object(kw, "_get", return_value=(json.dumps(good).encode(), 200)):
            assert "Real article prose" in (kw.fetch_text(url) or "")

        bad = json.loads(json.dumps(good))
        bad[0]["link"] = "https://www.kxan.com/news/local/austin/other/"
        with mock.patch.object(kw, "_get", return_value=(json.dumps(bad).encode(), 200)):
            assert kw.fetch_text(url) is None


class TestHackerNewsProse(unittest.TestCase):
    def test_exact_item_record_renders_as_one_prose_line(self):
        from crawl.adapters import hackernews as hn
        from verify.local_judge import score

        url = "https://news.ycombinator.com/item?id=50294318"
        item = {
            "id": 50294318,
            "title": "ETH False",
            "by": "gone35",
            "score": 3,
            "descendants": 0,
            "url": "https://www.youtube.com/watch?v=_HlQGMcQWhA",
        }
        out = hn.render(item)
        judged = score(url, out)
        self.assertEqual(judged["verdict"], "accessed", judged)
        self.assertIn("50294318", out)


class TestHackerNewsExactRecord(unittest.TestCase):
    def test_exact_item_with_source_query_renders_judgeable_prose(self):
        from crawl.adapters import hackernews as hn
        from verify.local_judge import score

        url = "https://news.ycombinator.com/item?id=50294318"
        item = {
            "id": 50294318,
            "title": "ETH False [video]",
            "by": "gone35",
            "score": 3,
            "descendants": 0,
            "url": "https://www.youtube.com/watch?v=_HlQGMcQWhA?is=0-rxs5KbE9GdAmGd",
        }
        out = hn.render(item)
        judged = score(url, out)
        self.assertEqual(judged["verdict"], "accessed", judged)
        self.assertIn("50294318", out)
        self.assertIn("ETH False", out)
