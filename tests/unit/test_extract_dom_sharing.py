"""The extraction path shares one parsed DOM and one prose walk per page."""

from lxml import html as lxml_html

from crawl._internal import content_region
from crawl.adapters import extract, extract_surface
from crawl.adapters.extract import TrafilaturaExtractPort

_PAGE = (
    "<html><head><title>Shared DOM</title>"
    '<meta name="description" content="shared dom"></head><body><article>'
    "<h1>Shared DOM</h1>"
    + "<p>" + ("battery prose sentence with enough words to count. " * 40) + "</p>"
    + "<p>Second prose paragraph with a <a href='/x'>link</a>.</p>"
    "</article></body></html>"
)


def _no_parse(_html):
    raise AssertionError("must reuse the parsed document")


def test_prose_walk_runs_once_per_extraction(monkeypatch):
    calls = []
    real = extract._prose_texts

    def counting(document):
        calls.append(document)
        return real(document)

    monkeypatch.setattr(extract, "_prose_texts", counting)
    record = TrafilaturaExtractPort().extract(
        _PAGE.encode(), "https://example.com/page"
    )
    assert record.text
    assert len(calls) == 1


def test_trafilatura_surface_reuses_the_given_document(monkeypatch):
    document = lxml_html.fromstring(_PAGE)
    monkeypatch.setattr(extract, "_parse", _no_parse)
    record = extract._trafilatura_surface(_PAGE, document=document)
    assert record.title == "Shared DOM"
    assert record.text


def test_surface_fields_reuse_the_given_document(monkeypatch):
    document = lxml_html.fromstring(_PAGE)
    monkeypatch.setattr(extract_surface, "_parse", _no_parse)
    fields = extract_surface._surface_fields(
        _PAGE, "https://example.com/page", document=document
    )
    assert fields["links"] == ["https://example.com/x"]
    assert fields["json_ld"] == []


def test_page_metadata_reuses_the_given_document(monkeypatch):
    document = lxml_html.fromstring(_PAGE)
    monkeypatch.setattr(extract_surface, "_parse", _no_parse)
    meta = extract_surface._page_metadata(_PAGE, document=document)
    assert meta["description"] == "shared dom"


def test_region_detection_reuses_the_given_document(monkeypatch):
    document = lxml_html.fromstring(_PAGE)
    monkeypatch.setattr(content_region, "html_fromstring", _no_parse)
    assert content_region.detect_main_region(_PAGE, document=document) == "body"


def test_lxml_surface_reuses_the_given_document(monkeypatch):
    document = lxml_html.fromstring(_PAGE)
    monkeypatch.setattr(extract, "_parse", _no_parse)
    record = extract._lxml_surface(_PAGE, document=document)
    assert record.title == "Shared DOM"
    assert record.text


def _thread_recording_extract(env_value: str):
    import threading

    import pytest

    seen: list[str] = []
    with pytest.MonkeyPatch.context() as mp:
        real = extract._trafilatura_surface

        def spy(html, document=None):
            seen.append(threading.current_thread().name)
            return real(html, document=document)

        mp.setattr(extract, "_trafilatura_surface", spy)
        mp.setenv("CRAWL_OVERLAP_DOM", env_value)
        record = TrafilaturaExtractPort().extract(_PAGE.encode(), "https://example.com/page")
    return record, seen


def test_overlap_dom_runs_the_rust_surface_off_the_main_thread():
    record, seen = _thread_recording_extract("1")
    assert record.text
    assert seen and seen[0].startswith("crawl-surface"), seen


def test_overlap_dom_kill_switch_runs_serially_with_identical_output():
    serial, serial_threads = _thread_recording_extract("0")
    overlapped, overlapped_threads = _thread_recording_extract("1")
    assert serial_threads == ["MainThread"], serial_threads
    assert overlapped_threads and overlapped_threads[0].startswith("crawl-surface")
    assert overlapped == serial
