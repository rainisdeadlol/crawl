"""The two halves of the fetch identity must never disagree.

HttpFetchPort impersonates a Chrome build at the TLS/HTTP2 layer
(CRAWL_IMPERSONATE, default chrome131) while request_shape may override the
User-Agent header for specific walls. If those two name different browser
versions, the request carries two identities at once, which is a louder
robot signal than either half alone. BrowserForge's lesson, stolen as a
coherence gate instead of a dependency."""

import re

import pytest

from crawl._internal.request_shape import BROWSER_UA
from crawl.adapters.http import _impersonate_target


def test_browser_ua_matches_impersonate_target():
    target = _impersonate_target()
    version = re.search(r"chrome(\d+)", target, re.I)
    assert version, f"unparseable impersonate target: {target}"
    assert f"Chrome/{version.group(1)}." in BROWSER_UA, (
        f"BROWSER_UA drifted from the TLS identity ({target}): "
        "re-pin it or derive it before shipping"
    )


def test_browser_ua_is_a_realistic_browser_string():
    # not a curl/python UA: the whole point of the override is looking like
    # the browser the TLS layer already claims to be
    assert "Chrome/" in BROWSER_UA and "Mozilla/5.0" in BROWSER_UA


@pytest.mark.parametrize("bad", ["nonsense", "chrome999"])
def test_unknown_impersonate_target_refused(bad, monkeypatch):
    monkeypatch.setenv("CRAWL_IMPERSONATE", bad)
    with pytest.raises(Exception):
        _impersonate_target()


def test_empty_impersonate_target_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("CRAWL_IMPERSONATE", "")
    assert _impersonate_target() == "chrome131"
