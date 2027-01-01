"""Offline tests for the landed justice.gov API recovery route.

Synthetic DOJ News API payloads only. No network. The adapter is imported
from the installed package, so these tests exercise the shipped module.
"""
from __future__ import annotations

import json
import urllib.parse

from crawl.adapters import justice as jc

UUID = "a3040f6d-f606-43dd-bee5-9f48ccbfc37d"
SLUG = "north-carolina-man-and-pennsylvania-woman-charged-offenses-targeting-philadelphias"
TITLE = (
    "North Carolina Man and Pennsylvania Woman Charged With Offenses "
    "Targeting Philadelphia’s Liberty Bell"
)
USAO_URL = f"https://www.justice.gov/usao-edpa/pr/{SLUG}"
OPA_URL = f"https://www.justice.gov/opa/pr/{SLUG}"
BODY = "<p>PHILADELPHIA - United States Attorney announced the charges.</p>"


def list_payload(results, count=None):
    return {
        "metadata": {
            "responseInfo": {"status": 200},
            "resultset": {
                "count": str(len(results) if count is None else count),
                "pagesize": "50",
                "page": 0,
            },
        },
        "results": results,
    }


def record_payload(body=BODY, url=USAO_URL, uuid=UUID):
    return {
        "metadata": {
            "responseInfo": {"status": 200},
            "resultset": {"count": "1", "pagesize": 20, "page": 0},
        },
        "results": [{"title": TITLE, "url": url, "uuid": uuid, "body": body}],
    }


def as_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


# --- slug to title phrase -------------------------------------------------


def test_slug_drops_trailing_uniqueness_number():
    phrases = jc._slug_to_phrases("reno-man-pleads-guilty-bank-robbery-0")
    assert phrases[0] == "reno man pleads guilty bank robbery"
    assert all(not phrase.endswith(" 0") for phrase in phrases)


def test_slug_to_phrases_shrinks_word_by_word_to_four():
    phrases = jc._slug_to_phrases(SLUG)
    words = SLUG.split("-")
    assert phrases[0] == " ".join(words)
    assert phrases[-1] == " ".join(words[:4])
    lengths = [len(p.split()) for p in phrases]
    assert lengths == sorted(set(lengths), reverse=True)


def test_slug_fallback_for_short_slugs():
    assert jc._slug_to_phrases("man-31") == ["man"]
    assert jc._slug_to_phrases("bank-robbery") == ["bank robbery"]
    assert jc._slug_to_phrases("the-case") == ["the case"]


def test_slug_decodes_percent_encoding():
    assert jc._slug_to_phrases("caf%C3%A9-bar") == ["café bar"]


# --- exact URL match, the false-positive guard ----------------------------


def test_exact_url_match_picks_usao_copy_over_opa_copy():
    payload = list_payload(
        [
            {"title": TITLE, "url": OPA_URL, "uuid": "opa-uuid"},
            {"title": TITLE, "url": USAO_URL, "uuid": UUID},
        ]
    )
    assert jc.pick_uuid(payload, USAO_URL) == UUID
    assert jc.pick_uuid(payload, OPA_URL) == "opa-uuid"


def test_pick_uuid_rejects_similar_but_different_path():
    payload = list_payload([{"title": TITLE, "url": OPA_URL, "uuid": "opa-uuid"}])
    assert jc.pick_uuid(payload, USAO_URL) is None


def test_pick_uuid_ignores_trailing_slash_fragment_and_query():
    payload = list_payload([{"title": TITLE, "url": USAO_URL, "uuid": UUID}])
    assert jc.pick_uuid(payload, USAO_URL + "/#section") == UUID
    assert jc.pick_uuid(payload, USAO_URL + "?utm_source=x") == UUID


def test_pick_uuid_handles_missing_or_malformed_results():
    assert jc.pick_uuid({}, USAO_URL) is None
    assert jc.pick_uuid(list_payload([]), USAO_URL) is None
    assert jc.pick_uuid({"results": "nope"}, USAO_URL) is None
    assert jc.pick_uuid({"results": ["x"]}, USAO_URL) is None
    assert jc.pick_uuid(
        {"results": [{"url": 5, "uuid": None}]}, USAO_URL
    ) is None


# --- host and path gate, no request on miss -------------------------------


def test_gate_rejects_other_hosts_and_paths_without_request(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("network called for an unsupported URL")

    monkeypatch.setattr(jc, "_get", forbidden)
    bad = [
        "https://example.com/usao-edpa/pr/" + SLUG,
        "https://foo.justice.gov/usao-edpa/pr/" + SLUG,
        "https://justice.gov/usao-edpa/pr/" + SLUG,
        "https://www.justice.gov/usao-edpa/news/" + SLUG,
        "https://www.justice.gov/usao-edpa/pr",
        "https://www.justice.gov/usao-edpa/pr/",
        "",
    ]
    for url in bad:
        assert jc.fetch_text(url) is None


# --- fetch, one query, the researched common case -------------------------


def test_happy_path_one_list_call_then_one_record_call(monkeypatch):
    seen = {"list": 0, "record": 0, "timeouts": []}

    def fake_get(url, timeout):
        seen["timeouts"].append(timeout)
        parts = urllib.parse.urlsplit(url)
        params = urllib.parse.parse_qs(parts.query)
        if parts.path.endswith("/press_releases.json"):
            seen["list"] += 1
            assert params["parameters[title]"] == [
                "north carolina man and pennsylvania woman charged offenses targeting philadelphias"
            ]
            assert params["pagesize"] == ["50"]
            assert params["fields"] == ["title,url,uuid"]
            assert "parameters[url]" not in params
            return as_bytes(
                list_payload([{"title": TITLE, "url": USAO_URL, "uuid": UUID}])
            ), 200
        if parts.path == f"/api/v1/press_releases/{UUID}.json":
            seen["record"] += 1
            assert params["fields"] == ["title,url,uuid,body"]
            return as_bytes(record_payload()), 200
        raise AssertionError(f"unexpected request: {url}")

    monkeypatch.setattr(jc, "_get", fake_get)
    assert jc.fetch_text(USAO_URL, timeout=3.0) == BODY
    assert seen == {"list": 1, "record": 1, "timeouts": [3.0, 3.0]}


def test_retry_with_shorter_title_phrase_after_zero_results(monkeypatch):
    seen = {"list": 0, "record": 0, "phrases": []}

    def fake_get(url, timeout):
        del timeout
        parts = urllib.parse.urlsplit(url)
        params = urllib.parse.parse_qs(parts.query)
        if parts.path.endswith("/press_releases.json"):
            seen["list"] += 1
            phrase = params["parameters[title]"][0]
            seen["phrases"].append(phrase)
            if len(phrase.split()) >= 8:
                return as_bytes(list_payload([], 0)), 200
            return as_bytes(
                list_payload([{"title": TITLE, "url": USAO_URL, "uuid": UUID}])
            ), 200
        if parts.path == f"/api/v1/press_releases/{UUID}.json":
            seen["record"] += 1
            return as_bytes(record_payload()), 200
        raise AssertionError(f"unexpected request: {url}")

    monkeypatch.setattr(jc, "_get", fake_get)
    assert jc.fetch_text(USAO_URL) == BODY
    assert seen["record"] == 1
    assert 1 < seen["list"] <= jc._MAX_TITLE_QUERIES
    assert seen["phrases"] == sorted(
        seen["phrases"], key=lambda p: -len(p.split())
    )
    assert len(seen["phrases"][0].split()) > len(seen["phrases"][-1].split())


def test_zero_results_stops_at_max_queries(monkeypatch):
    seen = {"list": 0, "record": 0}

    def fake_get(url, timeout):
        del timeout
        if urlsplit_path(url).endswith("/press_releases.json"):
            seen["list"] += 1
            return as_bytes(list_payload([], 0)), 200
        seen["record"] += 1
        raise AssertionError("record endpoint must not be called")

    monkeypatch.setattr(jc, "_get", fake_get)
    assert jc.fetch_text(USAO_URL) is None
    assert seen["list"] == jc._MAX_TITLE_QUERIES
    assert seen["record"] == 0


def test_candidates_present_but_no_exact_match_returns_none(monkeypatch):
    seen = {"list": 0, "record": 0}

    def fake_get(url, timeout):
        del timeout
        if urlsplit_path(url).endswith("/press_releases.json"):
            seen["list"] += 1
            return as_bytes(list_payload([{"title": TITLE, "url": OPA_URL, "uuid": "opa-uuid"}])), 200
        seen["record"] += 1
        raise AssertionError("record endpoint must not be called")

    monkeypatch.setattr(jc, "_get", fake_get)
    assert jc.fetch_text(USAO_URL) is None
    assert seen["record"] == 0
    assert seen["list"] <= jc._MAX_TITLE_QUERIES


# --- failures at the transport and payload boundary -----------------------


def urlsplit_path(url):
    return urllib.parse.urlsplit(url).path


def test_http_error_returns_none_and_stops(monkeypatch):
    seen = {"list": 0}

    def fake_get(url, timeout):
        del url, timeout
        seen["list"] += 1
        return b"", 503

    monkeypatch.setattr(jc, "_get", fake_get)
    assert jc.fetch_text(USAO_URL) is None
    assert seen["list"] == 1


def test_transport_error_returns_none_instead_of_raising(monkeypatch):
    def fake_get(url, timeout):
        del url, timeout
        raise OSError("connection refused")

    monkeypatch.setattr(jc, "_get", fake_get)
    assert jc.fetch_text(USAO_URL) is None


def test_malformed_json_returns_none(monkeypatch):
    seen = {"list": 0}

    def fake_get(url, timeout):
        del url, timeout
        seen["list"] += 1
        return b"{not json", 200

    monkeypatch.setattr(jc, "_get", fake_get)
    assert jc.fetch_text(USAO_URL) is None
    assert seen["list"] == 1


def test_oversized_response_rejected_before_json_parse(monkeypatch):
    seen = {"list": 0}

    def fake_get(url, timeout):
        del url, timeout
        seen["list"] += 1
        assert jc._MAX_BODY < 600_000
        return b"x" * (jc._MAX_BODY + 1), 200

    monkeypatch.setattr(jc, "_get", fake_get)
    assert jc.fetch_text(USAO_URL) is None
    assert seen["list"] == 1


def test_record_without_body_returns_none(monkeypatch):
    def fake_get(url, timeout):
        del timeout
        if urlsplit_path(url).endswith("/press_releases.json"):
            return as_bytes(
                list_payload([{"title": TITLE, "url": USAO_URL, "uuid": UUID}])
            ), 200
        no_body = record_payload()
        del no_body["results"][0]["body"]
        return as_bytes(no_body), 200

    monkeypatch.setattr(jc, "_get", fake_get)
    assert jc.fetch_text(USAO_URL) is None


def test_record_transport_error_after_match_returns_none(monkeypatch):
    def fake_get(url, timeout):
        del timeout
        if urlsplit_path(url).endswith("/press_releases.json"):
            return as_bytes(
                list_payload([{"title": TITLE, "url": USAO_URL, "uuid": UUID}])
            ), 200
        raise OSError("timeout")

    monkeypatch.setattr(jc, "_get", fake_get)
    assert jc.fetch_text(USAO_URL) is None
