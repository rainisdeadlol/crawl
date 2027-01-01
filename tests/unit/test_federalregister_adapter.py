"""Offline tests for the landed Federal Register API recovery route.

No network. Every ``urlopen`` is a synthetic response carrying a fixture body
cut from the shapes in the research notes. Run with::

    .venv/bin/python -m pytest -q tests/unit/test_federalregister_adapter.py
"""
from __future__ import annotations

import pytest

from crawl.adapters import federalregister as fr

FR_URL = (
    "https://www.federalregister.gov/documents/2026/11/05/2026-22623/"
    "certain-aluminum-foil-from-the-sultanate-of-oman-final-results"
)

# Synthetic govinfo FR granule: real GPO framing, short but over the floor.
GOVINFO_HTML = b"""<html><head><title>Federal Register</title></head>
<body>
[Federal Register Volume 91, Number 213 (Thursday, November 5, 2026)]
[Notices]
[Pages 69818-69820]
From the Federal Register Online via the Government Publishing Office
[www.gpo.gov]
[FR Doc No: 2026-22623]
[[Page 69818]]

-----------------------------------------------------------------------

DEPARTMENT OF COMMERCE

International Trade Administration

Certain Aluminum Foil From the Sultanate of Oman: Final Results of
Antidumping Duty Administrative Review and Final Determination of No
Sales at Less Than Fair Value

AGENCY: Enforcement and Compliance, International Trade Administration,
Department of Commerce.

SUMMARY: The Department of Commerce determines that certain aluminum foil
from the Sultanate of Oman was not sold at less than fair value during the
period of review.

DATES: Applicable November 5, 2026.

FOR FURTHER INFORMATION CONTACT: (202) 555-0100.

SUPPLEMENTARY INFORMATION: The full administrative review record supports
these final results.

[FR Doc. 2026-22623 Filed 11-4-26; 8:45 am]
BILLING CODE 3510-DS-P
</body></html>
"""

# Synthetic FR API payload, same fields the research multi-get returned.
API_PAYLOAD = {
    "document_number": "2026-22623",
    "title": "Certain Aluminum Foil From the Sultanate of Oman: Final Results",
    "publication_date": "2026-11-05",
    "html_url": FR_URL,
    "raw_text_url": "https://www.federalregister.gov/documents/full_text/text/2026/11/05/2026-22623.txt",
    "pdf_url": "https://www.govinfo.gov/content/pkg/FR-2026-11-05/pdf/2026-22623.pdf",
}

# The 953-byte FR scraping notice, reduced to the markers that matter.
FR_WALL = (
    b"<html><body>Request Access<br><br>Your request has been flagged as "
    b"potentially automated. captcha verification required.</body></html>"
)

NGINX_PLACEHOLDER = (
    b"<html><head><title>Welcome to nginx!</title></head><body>"
    b"<h1>Welcome to nginx!</h1><p>If you see this page, the nginx web "
    b"server is successfully installed and working.</p></body></html>"
)


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200, url: str = "") -> None:
        self._body = body
        self.status = status
        self.url = url

    def read(self, n: int = -1) -> bytes:
        return self._body if n < 0 else self._body[:n]

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc) -> None:
        return None


def _patch_urlopen(monkeypatch, response=None, error=None):
    """Record every request; serve ``response`` or raise ``error``."""
    seen: list[tuple[str, float | None]] = []

    def fake(request, timeout=None):
        seen.append((request.full_url, timeout))
        if error is not None:
            raise error
        assert response is not None
        return response

    monkeypatch.setattr(fr.urllib.request, "urlopen", fake)
    return seen


def test_parse_document_extracts_date_and_number():
    assert fr.parse_document(FR_URL) == ("2026", "11", "05", "2026-22623")


@pytest.mark.parametrize(
    "url",
    [
        FR_URL + "/",
        FR_URL + "?utm_source=x#page",
        "http://www.federalregister.gov/documents/2026/11/05/2026-22623/x",
    ],
)
def test_parse_document_accepts_suffix_variants(url):
    assert fr.parse_document(url) == ("2026", "11", "05", "2026-22623")


@pytest.mark.parametrize(
    "url",
    [
        "https://www.federalregister.gov/documents/2026/11/05/",
        "https://www.federalregister.gov/documents/2026/11/05/22623/slug",
        "https://www.federalregister.gov/documents/2026/11/5/2026-22623/slug",
        "https://www.federalregister.gov/docket/EB-2026-0001",
        "https://www.federalregister.gov/agencies/international-trade-administration",
        "not a url",
        "",
    ],
)
def test_parse_document_rejects_non_document_paths(url):
    assert fr.parse_document(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/documents/2026/11/05/2026-22623/slug",
        "https://federalregister.gov.evil.example/documents/2026/11/05/2026-22623/slug",
        "https://unblock.federalregister.gov/documents/2026/11/05/2026-22623/slug",
        "https://example.com/",
        "https://www.govinfo.gov/content/pkg/FR-2026-11-05/html/2026-22623.htm",
    ],
)
def test_govinfo_url_rejects_non_fr_hosts(url):
    assert fr.govinfo_url(url) is None


def test_govinfo_url_rejects_impossible_date():
    assert fr.govinfo_url(
        "https://www.federalregister.gov/documents/2026/13/40/2026-22623/slug"
    ) is None


def test_govinfo_url_builds_gpo_path():
    assert fr.govinfo_url(FR_URL) == (
        "https://www.govinfo.gov/content/pkg/FR-2026-11-05/html/2026-22623.htm"
    )


def test_govinfo_url_matches_api_pdf_granule():
    """The constructed URL must agree with the API's confirmed package path."""
    pdf_path = API_PAYLOAD["pdf_url"].removeprefix("https://www.govinfo.gov/content/pkg/")
    package, _, filename = pdf_path.partition("/")
    assert package == "FR-2026-11-05"
    assert filename == "pdf/2026-22623.pdf"
    assert fr.govinfo_url(FR_URL) == (
        "https://www.govinfo.gov/content/pkg/" + package + "/html/" + "2026-22623.htm"
    )
    assert API_PAYLOAD["publication_date"] == "2026-11-05"


def test_recover_returns_document_text(monkeypatch):
    seen = _patch_urlopen(monkeypatch, FakeResponse(GOVINFO_HTML, url=fr.govinfo_url(FR_URL)))
    text = fr.recover(FR_URL)
    assert isinstance(text, str)
    assert "FR Doc No: 2026-22623" in text
    assert "Certain Aluminum Foil" in text
    assert len(seen) == 1
    assert seen[0][1] == 15.0


def test_recover_timeout_is_passed_through(monkeypatch):
    seen = _patch_urlopen(monkeypatch, FakeResponse(GOVINFO_HTML, url=fr.govinfo_url(FR_URL)))
    fr.recover(FR_URL, timeout=3.0)
    assert seen == [(fr.govinfo_url(FR_URL), 3.0)]


def test_recover_only_ever_requests_govinfo(monkeypatch):
    """Federal Register full-text URLs redirect to a wall; never touch them."""
    seen = _patch_urlopen(monkeypatch, FakeResponse(GOVINFO_HTML, url=fr.govinfo_url(FR_URL)))
    fr.recover(FR_URL)
    assert seen and all("govinfo.gov" in url for url, _ in seen)
    assert not any("federalregister.gov" in url for url, _ in seen)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.federalregister.gov/docket/EB-2026-0001",
        "https://evil.example/documents/2026/11/05/2026-22623/slug",
        "https://www.federalregister.gov/documents/2026/11/5/2026-22623/slug",
    ],
)
def test_recover_unsupported_url_makes_no_request(monkeypatch, url):
    seen = _patch_urlopen(monkeypatch, FakeResponse(GOVINFO_HTML))
    assert fr.recover(url) is None
    assert seen == []


def test_recover_none_on_http_error(monkeypatch):
    seen = _patch_urlopen(monkeypatch, FakeResponse(b"not found", status=404))
    assert fr.recover(FR_URL) is None
    assert len(seen) == 1


def test_recover_none_on_network_error(monkeypatch):
    import urllib.error

    seen = _patch_urlopen(monkeypatch, error=urllib.error.URLError("dns failed"))
    assert fr.recover(FR_URL) is None
    assert len(seen) == 1


def test_recover_none_on_scraping_wall(monkeypatch):
    seen = _patch_urlopen(monkeypatch, FakeResponse(FR_WALL, url=fr.govinfo_url(FR_URL)))
    assert fr.recover(FR_URL) is None
    assert len(seen) == 1


def test_recover_none_on_placeholder_without_fr_header(monkeypatch):
    seen = _patch_urlopen(
        monkeypatch, FakeResponse(NGINX_PLACEHOLDER, url=fr.govinfo_url(FR_URL))
    )
    assert fr.recover(FR_URL) is None
    assert len(seen) == 1


def test_recover_none_on_body_below_floor(monkeypatch):
    body = b"<html><body>[FR Doc No: 2026-22623] tiny</body></html>"
    seen = _patch_urlopen(monkeypatch, FakeResponse(body, url=fr.govinfo_url(FR_URL)))
    assert fr.recover(FR_URL) is None
    assert len(seen) == 1


def test_recover_none_on_oversized_body(monkeypatch):
    body = (b"[FR Doc No: 2026-22623] " + b"x" * (fr._MAX_BYTES + 1))
    seen = _patch_urlopen(monkeypatch, FakeResponse(body, url=fr.govinfo_url(FR_URL)))
    assert fr.recover(FR_URL) is None
    assert len(seen) == 1


def test_recover_none_on_pdf_magic(monkeypatch):
    body = b"%PDF-1.7\n" + GOVINFO_HTML
    seen = _patch_urlopen(monkeypatch, FakeResponse(body, url=fr.govinfo_url(FR_URL)))
    assert fr.recover(FR_URL) is None
    assert len(seen) == 1


def test_recover_rejects_redirect_off_govinfo(monkeypatch):
    seen = _patch_urlopen(
        monkeypatch,
        FakeResponse(GOVINFO_HTML, url="https://unblock.federalregister.gov/"),
    )
    assert fr.recover(FR_URL) is None
    assert len(seen) == 1


def test_recover_never_raises_on_malformed_url(monkeypatch):
    seen = _patch_urlopen(monkeypatch, FakeResponse(GOVINFO_HTML))
    assert fr.recover("https://[broken") is None
    assert seen == []
