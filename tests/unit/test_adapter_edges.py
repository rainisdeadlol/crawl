"""Edge branches in adapters and the worker pool that the integration suite skips."""

from __future__ import annotations

import asyncio
import concurrent.futures
import io
import json
import logging
import shutil
import signal
import subprocess
import time
import zipfile
from types import SimpleNamespace

import pymupdf
import pytest

import crawl.pool as pool_mod
from crawl.adapters import browser, docx, pdf
from crawl.adapters.cache import (
    CACHE_SCHEMA_VERSION,
    CacheRecord,
    DiskCachePort,
)
from crawl.ports import CachePort, DiscoveryPort, ExtractPort, FetchPort, FetchRecord


class _FakeProcess:
    def __init__(self, pid: int = 424_242, returncode: int | None = None) -> None:
        self.pid = pid
        self.returncode = returncode

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        return 0


# --- browser.py -----------------------------------------------------------------


def test_chromium_path_without_engine_spec(monkeypatch):
    monkeypatch.setattr(browser.util, "find_spec", lambda engine: None)
    assert browser.chromium_path("patchright") is None


def test_chromium_path_without_spec_origin(monkeypatch):
    monkeypatch.setattr(browser.util, "find_spec", lambda engine: SimpleNamespace(origin=None))
    assert browser.chromium_path("playwright") is None


def test_chromium_path_scans_engine_install_root(monkeypatch, tmp_path):
    engine_dir = tmp_path / "eng"
    package = engine_dir / "driver" / "package"
    package.mkdir(parents=True)
    (engine_dir / "__init__.py").write_text("")
    (package / "browsers.json").write_text(
        json.dumps({"browsers": [{"name": "chromium", "revision": "1111"}]})
    )
    root = tmp_path / "browsers"
    root.mkdir()
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(root))
    monkeypatch.setattr(
        browser.util,
        "find_spec",
        lambda engine: SimpleNamespace(origin=str(engine_dir / "__init__.py")),
    )

    assert browser.chromium_path("patchright") is None

    binary = root / "chromium-1111" / "chrome-linux64" / "chrome"
    binary.parent.mkdir(parents=True)
    binary.write_text("")
    assert browser.chromium_path("patchright") == str(binary)


def test_pid_before_start_raises():
    with pytest.raises(RuntimeError, match="not started"):
        browser.BrowserLauncher().pid


def test_start_is_idempotent(monkeypatch):
    launcher = browser.BrowserLauncher()
    launcher._process = _FakeProcess(pid=99)

    def must_not_launch(engine):
        raise AssertionError("launcher already owns a process")

    monkeypatch.setattr(browser, "chromium_path", must_not_launch)
    asyncio.run(launcher.start())
    assert launcher.pid == 99


def test_start_without_chromium_is_typed(monkeypatch):
    monkeypatch.setattr(browser, "chromium_path", lambda engine: None)
    with pytest.raises(browser.BrowserError, match="chromium is not installed"):
        asyncio.run(browser.BrowserLauncher("playwright").start())


def test_new_context_before_start_is_typed():
    with pytest.raises(browser.BrowserError, match="not started"):
        asyncio.run(browser.BrowserLauncher().new_context())


def test_start_connect_failure_wraps_error_and_cleans(monkeypatch):
    from crawl import appconfig

    monkeypatch.setattr(browser, "chromium_path", lambda engine: "/fake/chrome")
    monkeypatch.setenv("CRAWL_BROWSER_NO_SANDBOX", "1")
    appconfig.reset_cache()  # the merged view caches the pre-setenv state
    monkeypatch.setattr(browser, "kill_group", lambda pid: None)
    captured: dict[str, list[str]] = {}

    def fake_popen(args, **kwargs):
        captured["args"] = args
        return _FakeProcess()

    monkeypatch.setattr(browser.subprocess, "Popen", fake_popen)

    def dead_driver(name):
        raise RuntimeError("driver import died")

    monkeypatch.setattr(browser, "import_module", dead_driver)
    launcher = browser.BrowserLauncher("patchright")
    monkeypatch.setattr(launcher, "_endpoint", lambda: "http://127.0.0.1:9222")

    with pytest.raises(browser.BrowserError, match="could not connect") as info:
        asyncio.run(launcher.start())

    assert "driver import died" in str(info.value)
    assert "--no-sandbox" in captured["args"]
    # The failure path must actually tear down: an unawaited self.close()
    # coroutine would leave the process and profile behind.
    assert launcher._process is None
    assert launcher._profile is None


def test_start_reraises_browser_error_from_handshake(monkeypatch):
    monkeypatch.setattr(browser, "chromium_path", lambda engine: "/fake/chrome")
    monkeypatch.setattr(browser, "kill_group", lambda pid: None)
    monkeypatch.setattr(browser.subprocess, "Popen", lambda *a, **k: _FakeProcess())
    launcher = browser.BrowserLauncher("patchright")
    monkeypatch.setattr(
        launcher,
        "_endpoint",
        lambda: (_ for _ in ()).throw(browser.BrowserError("DevTools handshake dead")),
    )

    with pytest.raises(browser.BrowserError, match="handshake dead"):
        asyncio.run(launcher.start())
    assert launcher._process is None


def test_close_swallows_graceful_teardown_errors():
    class _BadContext:
        async def close(self):
            raise RuntimeError("context gone")

    class _BadBrowser:
        contexts = [_BadContext()]

        async def close(self):
            raise RuntimeError("browser gone")

    class _BadPlaywright:
        async def stop(self):
            raise RuntimeError("driver gone")

    launcher = browser.BrowserLauncher()
    launcher._browser = _BadBrowser()
    launcher._playwright = _BadPlaywright()

    asyncio.run(launcher.close())

    assert launcher._browser is None
    assert launcher._playwright is None


def test_discard_process_survives_wait_timeout(monkeypatch, tmp_path):
    class _SlowProcess:
        pid = 4311

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired(cmd="chrome", timeout=timeout)

    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "state").write_text("x")
    launcher = browser.BrowserLauncher()
    launcher._process = _SlowProcess()
    launcher._profile = profile
    killed: list[int] = []
    monkeypatch.setattr(browser, "kill_group", killed.append)

    launcher._discard_process()

    assert killed == [4311]
    assert launcher._process is None
    assert launcher._profile is None
    assert not profile.exists()


def test_endpoint_requires_started_launcher():
    launcher = browser.BrowserLauncher()
    with pytest.raises(RuntimeError, match="not started"):
        launcher._endpoint()

    launcher._process = _FakeProcess()
    with pytest.raises(RuntimeError, match="not started"):
        launcher._endpoint()


def test_endpoint_reports_crashed_chromium(tmp_path):
    launcher = browser.BrowserLauncher()
    launcher._process = _FakeProcess(pid=1, returncode=7)
    launcher._profile = tmp_path
    with pytest.raises(browser.BrowserError, match="exited with code 7"):
        launcher._endpoint()


def test_endpoint_reads_active_port_file(tmp_path):
    launcher = browser.BrowserLauncher()
    launcher._process = _FakeProcess(pid=1)
    launcher._profile = tmp_path
    (tmp_path / "DevToolsActivePort").write_text("9333\n/devtools/browser/abc\n")
    assert launcher._endpoint() == "http://127.0.0.1:9333"


def test_endpoint_deadline_expires(monkeypatch, tmp_path):
    launcher = browser.BrowserLauncher()
    launcher._process = _FakeProcess(pid=1)
    launcher._profile = tmp_path
    ticks = iter([0.0, 16.0])
    monkeypatch.setattr(
        browser, "time", SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda _s: None)
    )

    with pytest.raises(browser.BrowserError, match="never opened DevTools"):
        launcher._endpoint()


# --- cache.py -------------------------------------------------------------------


def _fetch(body: bytes = b"<p>cached</p>") -> FetchRecord:
    return FetchRecord(
        url="https://example.test/page",
        status=200,
        body=body,
        final_url="https://example.test/page",
    )


def test_get_survives_unreadable_row(tmp_path, monkeypatch):
    port = DiskCachePort(tmp_path)

    def explode(key):
        raise RuntimeError("bad sector")

    monkeypatch.setattr(port._cache, "get", explode)

    assert port.get("k") is None
    assert port.get_provenance("k") == {}


def test_get_drops_foreign_row(tmp_path, caplog):
    port = DiskCachePort(tmp_path)
    port._cache.set("junk", "not a cache record")

    with caplog.at_level(logging.WARNING, logger="crawl.adapters.cache"):
        assert port.get("junk") is None

    assert port._cache.get("junk") is None
    assert "row is str, not CacheRecord" in caplog.text


def test_get_drops_stale_schema_row(tmp_path, caplog):
    port = DiskCachePort(tmp_path)
    stale = CacheRecord(
        schema_version=CACHE_SCHEMA_VERSION + 1,
        fetch=_fetch(),
        content_hash="deadbeef",
    )
    port._cache.set("old", stale)

    with caplog.at_level(logging.WARNING, logger="crawl.adapters.cache"):
        assert port.get("old") is None

    assert port._cache.get("old") is None
    assert f"schema {CACHE_SCHEMA_VERSION + 1} != {CACHE_SCHEMA_VERSION}" in caplog.text


def test_put_failure_is_logged_and_becomes_a_miss(tmp_path, monkeypatch, caplog):
    port = DiskCachePort(tmp_path)

    def explode(key, value):
        raise OSError("disk full")

    monkeypatch.setattr(port._cache, "set", explode)

    with caplog.at_level(logging.WARNING, logger="crawl.adapters.cache"):
        port.put("k", _fetch(), validators={"etag": "v1"}, provenance={"label": "archive"})

    assert port.get("k") is None
    assert "cache put failed for k: disk full" in caplog.text


def test_drop_survives_delete_failure(tmp_path, monkeypatch, caplog):
    port = DiskCachePort(tmp_path)

    def explode(key):
        raise OSError("cache directory is read-only")

    monkeypatch.setattr(port._cache, "delete", explode)

    with caplog.at_level(logging.WARNING, logger="crawl.adapters.cache"):
        port._drop("k", "content hash mismatch")

    assert "cache row dropped for k: content hash mismatch" in caplog.text


def test_put_roundtrip_carries_freshness_and_provenance(tmp_path):
    port = DiskCachePort(tmp_path)
    port.put("k", _fetch(), validators={"etag": "v1"}, provenance={"label": "label-1"})

    record = port.get_record("k")

    assert record is not None
    assert record.fetch.body == b"<p>cached</p>"
    assert record.validators == {"etag": "v1"}
    assert port.get_provenance("k") == {"label": "label-1"}


# --- docx.py -------------------------------------------------------------------


def _docx(document_xml: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("word/document.xml", document_xml)
    return buffer.getvalue()


def test_extracts_paragraph_text():
    xml = (
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b"<w:body><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:body></w:document>"
    )
    assert docx.docx_text(_docx(xml)) == "Hello"


def test_inflated_document_member_over_limit():
    inflated = b"<w:document>" + b"a" * (docx._MAX_BODY + 1) + b"</w:document>"
    data = _docx(inflated)
    assert len(data) < docx._MAX_BODY

    with pytest.raises(docx.DocxError, match="over"):
        docx.docx_text(data)


def test_not_a_zip_is_typed():
    with pytest.raises(docx.DocxError, match="not a readable docx"):
        docx.docx_text(b"plain text, no package")


def test_zip_without_document_xml_is_typed():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        package.writestr("other.xml", "<x/>")
    with pytest.raises(docx.DocxError, match="not a readable docx"):
        docx.docx_text(buffer.getvalue())


def test_dtd_in_document_xml_is_rejected():
    xml = (
        b'<?xml version="1.0"?><!DOCTYPE w [<!ENTITY x "y">]>'
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b"<w:body><w:p><w:t>&x;</w:t></w:p></w:body></w:document>"
    )
    with pytest.raises(docx.DocxError, match="DTD"):
        docx.docx_text(_docx(xml))


def test_malformed_document_xml_is_typed():
    xml = b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p>'
    with pytest.raises(docx.DocxError, match="malformed"):
        docx.docx_text(_docx(xml))


# --- pdf.py -------------------------------------------------------------------


def test_ocr_without_tesseract_returns_empty(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert pdf._ocr_text(b"not even a pdf") == ""


def test_ocr_stops_at_page_cap(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "/fake/tesseract")
    calls: list[list[str]] = []

    def fake_run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout="OCR text")

    monkeypatch.setattr(subprocess, "run", fake_run)
    document = pymupdf.open()
    document.new_page()
    document.new_page()
    data = document.tobytes()
    document.close()

    assert pdf._ocr_text(data, max_pages=1) == "OCR text"
    assert len(calls) == 1


@pytest.mark.parametrize(
    "failure",
    [OSError("tesseract vanished"), subprocess.TimeoutExpired(cmd="tesseract", timeout=30)],
)
def test_ocr_skips_failed_engine(monkeypatch, failure):
    monkeypatch.setattr(shutil, "which", lambda name: "/fake/tesseract")

    def explode(*args, **kwargs):
        raise failure

    monkeypatch.setattr(subprocess, "run", explode)
    document = pymupdf.open()
    document.new_page()
    data = document.tobytes()
    document.close()

    assert pdf._ocr_text(data) == ""


def test_pdfplumber_failure_keeps_pdfium_text(monkeypatch):
    monkeypatch.setattr(pdf, "pdfium_text", lambda data: "pymupdf text")

    def explode(data):
        raise ValueError("plumber crashed")

    monkeypatch.setattr(pdf, "pdfplumber_extract", explode)
    record = pdf.extract_pdf(b"bytes", "https://example.test/broken.pdf")
    assert record.text == "pymupdf text"
    assert record.tables == []


# --- ports.py ------------------------------------------------------------------


def test_abstract_fetch_port_raises():
    with pytest.raises(NotImplementedError):
        asyncio.run(FetchPort().fetch("https://example.test"))


def test_abstract_extract_port_raises():
    with pytest.raises(NotImplementedError):
        ExtractPort().extract(b"<html/>", "https://example.test")


def test_abstract_cache_port_raises():
    port = CachePort()
    with pytest.raises(NotImplementedError):
        port.get("k")
    with pytest.raises(NotImplementedError):
        port.put("k", _fetch())
    with pytest.raises(NotImplementedError):
        port.close()
    assert port.get_provenance("k") == {}


def test_abstract_discovery_port_raises():
    with pytest.raises(NotImplementedError):
        DiscoveryPort().urls("https://example.test")


# --- pool.py -------------------------------------------------------------------


def test_submit_rejects_exhausted_budget():
    async def go():
        worker_pool = pool_mod.WorkerPool(time.monotonic() - 1)
        try:
            with pytest.raises(pool_mod.DeadlineExceeded, match="budget exhausted"):
                await worker_pool.submit(object)
        finally:
            await worker_pool.aclose()

    asyncio.run(go())


def test_submit_reraises_non_deadline_timeout(monkeypatch):
    async def go():
        worker_pool = pool_mod.WorkerPool(time.monotonic() + 30)
        failed: concurrent.futures.Future = concurrent.futures.Future()
        failed.set_exception(TimeoutError("upstream stalled"))
        monkeypatch.setattr(worker_pool._pool, "schedule", lambda *a, **k: failed)
        try:
            with pytest.raises(TimeoutError, match="upstream stalled") as info:
                await worker_pool.submit(object)
            assert not isinstance(info.value, pool_mod.DeadlineExceeded)
        finally:
            await worker_pool.aclose()

    asyncio.run(go())


def test_aclose_is_idempotent():
    async def go():
        worker_pool = pool_mod.WorkerPool(time.monotonic() + 30)
        await worker_pool.aclose()
        await worker_pool.aclose()
        return worker_pool._closed

    assert asyncio.run(go()) is True


def test_group_exit_falls_back_to_process_exit(monkeypatch):
    def blocked(*args, **kwargs):
        raise OSError("process group already gone")

    monkeypatch.setattr(pool_mod.os, "killpg", blocked)
    recorded: dict[str, int] = {}
    monkeypatch.setattr(pool_mod.os, "_exit", lambda code: recorded.update(code=code))

    pool_mod._group_exit(signal.SIGTERM, None)

    assert recorded["code"] == 128 + signal.SIGTERM


def test_worker_init_survives_setsid_failure(monkeypatch):
    def blocked():
        raise OSError("already a group leader")

    monkeypatch.setattr(pool_mod.os, "setsid", blocked)
    handlers: list[tuple[int, object]] = []
    monkeypatch.setattr(pool_mod.signal, "signal", lambda sig, fn: handlers.append((sig, fn)))

    pool_mod._worker_init()

    assert handlers == [(signal.SIGTERM, pool_mod._group_exit)]


def test_optica_doi_url_recovers_exact_crossref_record(monkeypatch):
    from crawl.adapters import optica_crossref as oc

    url = "https://opg.optica.org/abstract.cfm?doi=10.1364/OE.615599"
    record = {
        "DOI": "10.1364/oe.615599",
        "title": ["High-isolation magneto-optical waveguide isolator"],
        "volume": "34",
        "issue": "24",
        "page": "45381",
        "resource": {"primary": {"URL": "https://opg.optica.org/abstract.cfm?URI=oe-34-24-45381"}},
    }
    monkeypatch.setattr(oc, "parse_uri", lambda candidate: None)
    monkeypatch.setattr(oc, "_json", lambda target, timeout: record if target.endswith("/works/10.1364/oe.615599") else None)
    text = oc.fetch_text(url)
    assert text and "10.1364/oe.615599" in text.lower()


def test_html_decoding_uses_declared_gb2312():
    from crawl.pipeline import _decode_body

    body = '<meta charset="gb2312">' + "广东佛山梁园".encode("gb18030").decode("latin-1")
    assert "广东佛山梁园" in _decode_body(body.encode("latin-1"))


def test_optica_parse_doi_from_unescaped_query():
    from crawl.adapters import optica_crossref as oc

    assert oc.parse_doi("https://opg.optica.org/oe/abstract.cfm?doi=10.1364/OE.615599") == "10.1364/oe.615599"
    assert oc.parse_doi("https://opg.optica.org/abstract.cfm?doi=10.1364/OE.615599") == "10.1364/oe.615599"
    assert oc.parse_doi("https://example.org/abstract.cfm?doi=10.1364/OE.615599") is None


def test_extract_body_normalizes_declared_gb2312():
    from crawl.pipeline import _extract_body

    raw = b'<meta charset="gb2312">' + "广东佛山梁园".encode("gb18030")
    out = _extract_body(raw)
    assert "广东佛山梁园".encode() in out


def test_spotify_album_oembed_route():
    from crawl.adapters import spotify_oembed as sp

    url = "https://open.spotify.com/album/7Ak8oRBJlPCKQTqo5PcIBq?si=y9FvgJ5GQdSAmEpz0BnhAQ"
    data = {
        "title": "#Cult",
        "provider_name": "Spotify",
        "iframe_url": "https://open.spotify.com/embed/album/7Ak8oRBJlPCKQTqo5PcIBq?utm_source=oembed",
    }
    assert sp.parse_track(url) is not None or sp.parse_album(url) is not None
    text = sp.render(data, "7Ak8oRBJlPCKQTqo5PcIBq", "https://open.spotify.com/album/7Ak8oRBJlPCKQTqo5PcIBq", url)
    assert text and "7Ak8oRBJlPCKQTqo5PcIBq" in text


def test_enhancedvoting_ballot_item_url_parses_election():
    from crawl.adapters import enhancedvoting as ev

    url = "https://app.enhancedvoting.com/results/public/oneida-county-ny/elections/2026JunePrimaryElection/ballot-items/01000000-8a17-cf98-7b7d-08deb0359ec1"
    assert ev.parse_election(url) == ("oneida-county-ny", "2026JunePrimaryElection")


def test_first_party_json_nrl_and_bernama_routes():
    from crawl.adapters import first_party_json as fp

    nrl_url = "https://www.nrl.com/draw/?competition=111&round=5&season=2027"
    bernama_url = "https://www.bernama.com/en/news.php/world/politics/news.php?id=2509857"
    assert fp.parse_nrl_draw(nrl_url) == {"competition": "111", "round": "5", "season": "2027"}
    assert fp.parse_bernama(bernama_url) == "2509857"
    assert fp.parse_bernama("https://example.org/news?id=1") is None


def test_first_party_html_route_parsers():
    from crawl.adapters import first_party_json as fp

    assert fp.parse_wp_migration("https://charismanews.com/news/us/john-crist-cancels-2019-tour-dates-after-reports-of-sexting-harassment-manipulation/") is not None
    assert fp.parse_sitemap_move("https://www.citizencafetlv.com/magazine/bring-them-home-a-song-from-the-heart/") is not None
    assert fp.parse_ojs_move("https://czasopisma.tnkul.pl/index.php/rh/article/view/4825") is not None
    assert fp.parse_gannett_print("https://www.guampdn.com/sports/x/article_0c3b4f66-be19-501b-b83c-77058a027e60.html") is not None
    assert fp.parse_gannett_print("https://example.org/article_0c3b4f66-be19-501b-b83c-77058a027e60.html") is None



def test_document_route_parsers():
    from crawl.adapters import first_party_json as fp

    assert fp.parse_peerj("https://peerj.com/articles/21969") == "https://peerj.com/articles/21969/"
    assert fp.parse_speciesfile("https://speciesfile.org/") == "http://speciesfile.org/HomePage.aspx"
    assert fp.parse_peerj("https://example.org/articles/21969") is None


def test_thin_vanity_job_triggers_greenhouse_recovery():
    from crawl.pipeline import _needs_greenhouse_recovery
    from crawl.ports import FetchRecord

    url = "https://www.mongodb.com/careers/job/?gh_jid=8397699"
    thin = FetchRecord(url=url, status=200, body=b"Senior Software Engineer, Cloud Payments", final_url=url)
    assert _needs_greenhouse_recovery(url, thin)


def test_thin_peerj_triggers_canonical_route():
    from crawl.pipeline import _needs_peerj_recovery
    from crawl.ports import FetchRecord

    url = "https://peerj.com/articles/21973"
    thin = FetchRecord(url=url, status=200, body=b"", final_url=url)
    assert _needs_peerj_recovery(url, thin)


def test_document_route_swallows_upstream_403(monkeypatch):
    from crawl.adapters import first_party_json as fp_json_api

    def boom(*args, **kwargs):
        raise fp_json_api.urllib.error.HTTPError("https://peerj.com/articles/1/", 403, "Forbidden", {}, None)

    monkeypatch.setattr(fp_json_api, "_get_bytes", boom)
    assert fp_json_api.fetch_document_route("https://peerj.com/articles/1") is None


def test_academia_pdf_route_requires_exact_doi():
    from crawl.adapters import academia_pdf

    url = "https://www.academia.edu/181785346/A_liquid_liquid_phase_separation_hypothesis_for_neutral_evolution_in_endosymbiosis_and_tumorigenesis"
    assert academia_pdf.parse_doi(url) == "10.20935/AcadMolBioGen8672"
    assert academia_pdf.parse_doi("https://www.academia.edu/181785346/Other") is None


def test_nytimes_social_requires_exact_canonical_identity():
    from crawl.adapters import nytimes_social

    url = "https://www.nytimes.com/2026/11/05/world/americas/flavio-bolsonaro-florida-brazil.html"
    assert nytimes_social.parse_article(url) is not None
    assert nytimes_social.parse_article("https://www.nytimes.com/") is None
    body = (
        b'<link rel="canonical" href="https://www.nytimes.com/other.html">'
        b'<meta property="og:url" content="https://www.nytimes.com/other.html">'
    )
    assert not nytimes_social._identity_matches(url, body, url)


def test_greyhound_route_requires_exact_legacy_station():
    from crawl.adapters import greyhound_route

    old = "http://locations.greyhound.com/bus-stations/us/maryland/baltimore-downtown/bus-station-190036"
    assert greyhound_route.parse_station(old) == ("baltimore-md", "baltimore-downtown-bus-station")
    assert greyhound_route.parse_station("http://locations.greyhound.com/bus-stations/us/maryland/other/bus-station-190036") is None


def test_mediaarts_sparql_requires_exact_record_id():
    from crawl.adapters import mediaarts_sparql

    url = "https://mediaarts-db.artmuseums.go.jp/id/C484275"
    assert mediaarts_sparql.parse_id(url) == "C484275"
    assert mediaarts_sparql.parse_id("https://mediaarts-db.artmuseums.go.jp/id/OTHER") is None
    body = b'<https://mediaarts-db.artmuseums.go.jp/id/OTHER> <https://schema.org/identifier> "OTHER" .'
    assert mediaarts_sparql.render(body, "C484275") is None


def test_nytimes_social_accepts_canonical_redirect_with_title_identity():
    from crawl.adapters import nytimes_social

    old = "https://www.nytimes.com/2026/11/06/movies/jordan-firstman-knows-how-to-party-and-when-to-go-home.html"
    new = "https://www.nytimes.com/2026/11/06/movies/jordan-firstman-interview-club-kid.html"
    body = (
        f'<link rel="canonical" href="{new}">'
        f'<meta property="og:url" content="{new}">'
        '<meta property="og:title" content="Jordan Firstman Knows How to Party, and When to Go Home">'
    ).encode()
    assert nytimes_social._identity_matches(old, body, new)


def test_bernama_route_requires_exact_news_id():
    from crawl.adapters import bernama_route

    vanity = "https://www.bernama.com/en/news.php/world/politics/news.php?id=2509857"
    assert bernama_route.parse_id(vanity) == "2509857"
    assert bernama_route.parse_id("https://www.bernama.com/en/news.php?id=1") is None


def test_mendoza_route_requires_exact_upload_path():
    from crawl.adapters import mendoza_pdf

    url = "https://cges-infd.mendoza.edu.ar/sitio/upload/libro_sobre_la_pelicula_belgrano_con_actividades_para_el_aula.pdf"
    assert mendoza_pdf.parse_path(url) == "libro_sobre_la_pelicula_belgrano_con_actividades_para_el_aula.pdf"
    assert mendoza_pdf.parse_path("https://other.edu.ar/sitio/upload/x.pdf") is None


def test_crossref_slug_derives_exact_host_dois():
    from crawl.adapters import crossref_slug

    assert crossref_slug.parse_doi("https://www.nature.com/articles/s41586-026-11445-z") == "10.1038/s41586-026-11445-z"
    assert crossref_slug.parse_doi("https://journals.iucr.org/paper?S2414314626012083") == "10.1107/S2414314626012083"
    assert crossref_slug.parse_doi("https://connectsci.au/az/article/45/3/AZ26045/279282/x") == "10.1071/AZ26045"
    assert crossref_slug.parse_doi("https://example.org/articles/s41586-026-11445-z") is None


def test_crossref_slug_requires_title_token_overlap():
    from crawl.adapters import crossref_slug

    work = {"DOI": "10.1182/bloodadvances.2026022149", "title": ["Cytoreduction for MPN-associated splanchnic vein thrombosis"]}
    url = "https://ashpublications.org/bloodadvances/article/10/22/7543/572021/Cytoreduction-for-MPN-associated-splanchnic-vein"
    assert crossref_slug.title_matches(url, work)
    assert not crossref_slug.title_matches(url, {"DOI": "10.1/x", "title": ["Unrelated paper"]})


def test_sec_oversized_document_returns_bounded_prefix(monkeypatch):
    from crawl.adapters import edgar

    url = "https://www.sec.gov/Archives/edgar/data/1657201/000119312526450663/8df3b65e3d264bf.htm"
    requested = []

    def fake_get(url, timeout):
        requested.append(timeout)
        return b"x" * (edgar._MAX_BODY + 1), 200, url

    monkeypatch.setattr(edgar, "_get", fake_get)
    got = edgar.fetch(url, timeout=20)
    assert got is not None
    body, status, final = got
    assert status == 200 and final == url
    assert len(body) == edgar._MAX_BODY
    assert len(requested) == 1


def test_artpark_route_requires_exact_artist_path():
    from crawl.adapters import artpark_artist

    url = "https://www.artpark.gallery/ru/david-finkelshtern"
    assert artpark_artist.parse_slug(url) == "david-finkelshtern"
    assert artpark_artist.parse_slug("https://www.artpark.gallery/ru/other") is None


def test_crossref_slug_rejects_generic_hosts():
    from crawl.adapters import crossref_slug

    assert not crossref_slug.accepted("https://www.allmusic.com/album/feed-your-head-live-1967-1969-mw0000713746")
    assert not crossref_slug.accepted("https://www.silive.com/politics/2026/01/staten-island-dems-endorse-5-candidates-for-state-office-in-upcoming-2026-elections.html")
    assert not crossref_slug.accepted("https://www.transparencyusa.org/ny/race/new-york-state-assembly-district-131-74545")
    assert crossref_slug.accepted("https://ashpublications.org/bloodadvances/article/10/22/7543/572021/Cytoreduction-for-MPN-associated-splanchnic-vein")


def test_silive_arc_route_requires_exact_website_url():
    from crawl.adapters import silive_arc

    url = "https://www.silive.com/politics/2026/01/staten-island-dems-endorse-5-candidates-for-state-office-in-upcoming-2026-elections.html"
    assert silive_arc.parse_path(url) == "/politics/2026/01/staten-island-dems-endorse-5-candidates-for-state-office-in-upcoming-2026-elections.html"
    assert silive_arc.parse_path("https://www.silive.com/other") is None
    assert silive_arc.render({"website_url": "/other", "headlines": {"basic": "x"}}, url) is None


def test_worldbank_api_route_requires_exact_indicator_and_locations():
    from crawl.adapters import worldbank_api

    url = "https://data.worldbank.org/indicator/NY.GDP.MKTP.CD?locations=US-1W"
    assert worldbank_api.parse_request(url) == ("NY.GDP.MKTP.CD", ("US", "WLD"))
    assert worldbank_api.parse_request("https://data.worldbank.org/other") is None
    data = [{
        "page": 1, "pages": 1, "per_page": 100, "total": 2,
    }, [{
        "indicator": {"id": "NY.GDP.MKTP.CD", "value": "GDP (current US$)"},
        "country": {"id": "US", "value": "United States"},
        "date": "2025", "value": 30769700000000,
    }, {
        "indicator": {"id": "NY.GDP.MKTP.CD", "value": "GDP (current US$)"},
        "country": {"id": "WLD", "value": "World"},
        "date": "2025", "value": 118350166039396,
    }]]
    text = worldbank_api.render(data, "NY.GDP.MKTP.CD", ("US", "WLD"))
    assert text and "GDP (current US$)" in text and "30769700000000" in text
    assert worldbank_api.render(data, "X", ("US", "WLD")) is None
    assert worldbank_api.render(data, "NY.GDP.MKTP.CD", ("FR",)) is None


def test_gbif_api_route_requires_exact_taxon_code():
    from crawl.adapters import gbif_api

    assert gbif_api.parse_code("https://www.gbif.org/taxon/LYJJ") == "LYJJ"
    assert gbif_api.parse_code("https://www.gbif.org/species/123") is None
    data = {"usage": {"key": "LYJJ", "name": "Blackburneus dubitabilis"}}
    text = gbif_api.render(data, "LYJJ")
    assert text and "Blackburneus dubitabilis" in text
    assert gbif_api.render(data, "OTHER") is None


def test_tegna_rss_route_requires_exact_uuid_and_section():
    from crawl.adapters import tegna_rss

    url = "https://www.12news.com/article/news/community/title/75-371ee738-aa22-452b-abfb-fc685b2ed082"
    assert tegna_rss.parse_article(url) == ("news/community", "371ee738-aa22-452b-abfb-fc685b2ed082")
    assert tegna_rss.parse_article("https://www.12news.com/other") is None
    feed = b"""<rss><channel><item><title>North Mountain Park</title>
<link>https://www.12news.com/article/news/community/title/75-371ee738-aa22-452b-abfb-fc685b2ed082</link>
<description>The project adds a playground.</description></item></channel></rss>"""
    text = tegna_rss.render(feed, url)
    assert text and "North Mountain Park" in text and "playground" in text
    assert tegna_rss.render(feed, url.replace("371ee738", "00000000")) is None


class _Resp:
    def __init__(self, value):
        self._value = value
        self.status = 200

    def read(self, _limit):
        return self._value[0]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_worldbank_fetch_uses_exact_api_and_identity(monkeypatch):
    from crawl.adapters import worldbank_api

    payload = [{"total": 1}, [{
        "indicator": {"id": "NY.GDP.MKTP.CD", "value": "GDP"},
        "country": {"id": "US", "value": "United States"},
        "date": "2025", "value": 1,
    }]]
    seen = {}

    def fake_get(url, timeout):
        seen["url"] = url
        return json.dumps(payload).encode(), 200

    monkeypatch.setattr(worldbank_api.urllib.request, "urlopen", lambda req, timeout: _Resp(fake_get(req.full_url, timeout)))
    text = worldbank_api.fetch_text("https://data.worldbank.org/indicator/NY.GDP.MKTP.CD?locations=US", timeout=5)
    assert text and "United States" in text
    assert "country/US;WLD" not in seen["url"]
    assert "country/US/indicator/NY.GDP.MKTP.CD" in seen["url"]


def test_gbif_fetch_uses_exact_code_and_identity(monkeypatch):
    from crawl.adapters import gbif_api

    payload = {"usage": {"key": "LYJJ", "name": "Blackburneus dubitabilis"}}
    seen = {}

    def fake_get(url, timeout):
        seen["url"] = url
        return json.dumps(payload).encode(), 200

    monkeypatch.setattr(gbif_api.urllib.request, "urlopen", lambda req, timeout: _Resp(fake_get(req.full_url, timeout)))
    text = gbif_api.fetch_text("https://www.gbif.org/taxon/LYJJ", timeout=5)
    assert text and "Blackburneus dubitabilis" in text
    assert "taxonID=col:LYJJ" in seen["url"]


def test_tegna_fetch_tries_section_feeds_until_exact_match(monkeypatch):
    from crawl.adapters import tegna_rss

    url = "https://www.12news.com/article/news/community/north-park/title/75-371ee738-aa22-452b-abfb-fc685b2ed082"
    feed = b"""<rss><channel><item><title>North Park</title>
<link>https://www.12news.com/article/news/community/north-park/title/75-371ee738-aa22-452b-abfb-fc685b2ed082</link>
<description>The playground reopens next spring.</description></item></channel></rss>"""
    calls = []

    def fake_get(url, timeout):
        calls.append(url)
        if "rss/news/community" in url:
            return feed, 200
        return b"", 404

    monkeypatch.setattr(tegna_rss.urllib.request, "urlopen", lambda req, timeout: _Resp(fake_get(req.full_url, timeout)))
    text = tegna_rss.fetch_text(url, timeout=5)
    assert text and "playground" in text
    assert any("rss/news/community" in call for call in calls)


def test_new_route_fetch_helpers_reject_bad_boundaries(monkeypatch):
    from crawl.adapters import gbif_api, kxan_wp, tegna_rss, worldbank_api

    class BadResp:
        status = 500

        def read(self, _limit):
            return b"bad"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(gbif_api.urllib.request, "urlopen", lambda *a, **k: BadResp())
    assert gbif_api.fetch_text("https://www.gbif.org/taxon/LYJJ") is None
    monkeypatch.setattr(worldbank_api.urllib.request, "urlopen", lambda *a, **k: BadResp())
    assert worldbank_api.fetch_text("https://data.worldbank.org/indicator/X?locations=US") is None

    assert gbif_api.parse_code("https://www.gbif.org/taxon/lowercase") is None
    assert gbif_api.render({"usage": {"key": "OTHER"}}, "LYJJ") is None
    assert worldbank_api.parse_request("https://data.worldbank.org/indicator/X?locations=ZZ") is None
    assert worldbank_api.render([{}, []], "X", ("US",)) is None
    assert tegna_rss.parse_article("https://www.12news.com/article/news/title/75-bad") is None
    assert tegna_rss.render(b"<!DOCTYPE rss><entity>x</entity>", "https://www.12news.com/article/news/community/title/75-371ee738-aa22-452b-abfb-fc685b2ed082") is None
    assert tegna_rss.render(b"not xml", "https://www.12news.com/article/news/community/title/75-371ee738-aa22-452b-abfb-fc685b2ed082") is None
    assert kxan_wp.parse_article("https://www.kxan.com/news/Bad_Slug") is None
    assert kxan_wp._search_query("one-two-three-four-five-six-seven") == "one two three four five six"
    assert kxan_wp.render({"link": "https://www.kxan.com/other/path"}, "https://www.kxan.com/news/local/austin/test-article/") is None


def test_kxan_search_fallback_uses_title_overlap(monkeypatch):
    from crawl.adapters import kxan_wp

    url = "https://www.kxan.com/news/local/taylor/taylor-to-upgrade-free-mini-golf-course-parks-with-1-2-million-grant/"
    calls = []

    def fake_get(target, timeout):
        calls.append(target)
        if "posts?slug=" in target:
            return b"[]", 200
        if "search?" in target:
            return json.dumps([
                {"id": 1, "title": "Unrelated", "url": "https://www.kxan.com/other/"},
                {"id": 2, "title": "Taylor to upgrade free mini golf course parks", "url": "https://www.kxan.com/news/local/taylor/taylor-to-upgrade-free-mini-golf-course-parks-with-1-1-million-grant"},
            ]).encode(), 200
        if "/posts/2" in target:
            return json.dumps({
                "link": "https://www.kxan.com/news/local/taylor/taylor-to-upgrade-free-mini-golf-course-parks-with-1-1-million-grant",
                "title": {"rendered": "Taylor to upgrade free mini golf course parks"},
                "content": {"rendered": "<p>The city parks receive a grant from Samsung.</p>"},
            }).encode(), 200
        return b"", 404

    monkeypatch.setattr(kxan_wp, "_get", fake_get)
    text = kxan_wp.fetch_text(url, timeout=5)
    assert text and "Samsung" in text
    assert len(calls) == 3
    assert "search=taylor%20to%20upgrade%20free%20mini%20golf" in calls[1]


def test_new_route_parse_and_render_boundaries(monkeypatch):
    from crawl.adapters import gbif_api, kxan_wp, tegna_rss, worldbank_api

    assert gbif_api.parse_code("https://evil.example/taxon/LYJJ") is None
    assert gbif_api.parse_code("https://www.gbif.org/taxon/LYJJ/extra") is None
    assert gbif_api.parse_code("https://www.gbif.org/taxon/1234") is None
    assert gbif_api.render({}, "LYJJ") is None
    assert gbif_api.fetch_text("https://www.gbif.org/other") is None
    assert worldbank_api.parse_request("https://evil.example/indicator/X?locations=US") is None
    assert worldbank_api.parse_request("https://data.worldbank.org/indicator/X?locations=") is None
    assert worldbank_api.render([{"total": 1}, []], "X", ("US",)) is None
    assert worldbank_api.fetch_text("https://data.worldbank.org/other") is None
    assert tegna_rss.parse_article("https://evil.example/article/news/community/title/75-371ee738-aa22-452b-abfb-fc685b2ed082") is None
    assert tegna_rss.parse_article("https://www.12news.com/article/news/community/title/75-not-a-uuid") is None
    assert tegna_rss.fetch_text("https://www.12news.com/other") is None

    url = "https://www.kxan.com/news/local/austin/test-article/"
    assert kxan_wp.parse_article("https://evil.example/test-article") is None
    assert kxan_wp._tokens("with from the and") == frozenset()
    assert kxan_wp.render({"link": url, "title": {}, "content": {}}, url) is None

    def bad_get(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(kxan_wp, "_get", bad_get)
    assert kxan_wp.fetch_text(url) is None


def test_new_api_fetchers_reject_malformed_and_oversize_payloads(monkeypatch):
    from crawl.adapters import gbif_api, worldbank_api

    class Response:
        def __init__(self, body, status=200):
            self.body, self.status = body, status

        def read(self, _limit):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    for module, url in (
        (gbif_api, "https://www.gbif.org/taxon/LYJJ"),
        (worldbank_api, "https://data.worldbank.org/indicator/X?locations=US"),
    ):
        monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: Response(b"not-json"))
        assert module.fetch_text(url) is None
        monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: Response(b"x" * 2_000_000))
        assert module.fetch_text(url) is None
        monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: Response(b"{}", 500))
        assert module.fetch_text(url) is None


def test_gbif_render_classification_and_dataset(monkeypatch):
    from crawl.adapters import gbif_api

    payload = {
        "usage": {"key": "LYJJ", "name": "Blackburneus dubitabilis"},
        "classification": [{"name": "Animalia"}, "bad"],
        "diagnostics": {"matchedID": {"datasetTitle": "Catalogue of Life"}},
    }
    text = gbif_api.render(payload, "LYJJ")
    assert text and "Animalia" in text and "Catalogue of Life" in text
    assert gbif_api.render({"usage": {"key": "LYJJ"}}, "LYJJ") is None
    assert gbif_api.fetch_text("https://www.gbif.org/taxon/LYJJ/extra") is None


def test_tegna_feed_boundaries(monkeypatch):
    from crawl.adapters import tegna_rss

    url = "https://www.12news.com/article/news/community/title/75-371ee738-aa22-452b-abfb-fc685b2ed082"
    assert len(tegna_rss.feed_candidates("news/community")) == 2
    feed = b"""<rss><channel><item><title>Other</title>
<link>https://www.12news.com/article/news/community/title/75-00000000-0000-0000-0000-000000000000</link>
<description>no match</description></item><item><title>No description</title>
<link>https://www.12news.com/article/news/community/title/75-371ee738-aa22-452b-abfb-fc685b2ed082</link>
</item></channel></rss>"""
    assert tegna_rss.render(feed, url) is None

    class Response:
        status = 500

        def read(self, _limit):
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(tegna_rss.urllib.request, "urlopen", lambda *a, **k: Response())
    assert tegna_rss.fetch_text(url) is None


def test_manila_bulletin_uses_share_bot_user_agent():
    from crawl._internal import request_shape

    headers = request_shape.headers_for(
        "https://mb.com.ph/2024/6/10/in-pictures-the-fan-faves-for-mister-international-philippines-2024"
    )
    assert headers.get("User-Agent") == "facebookexternalhit/1.1"
    assert request_shape.headers_for("https://www.example.com/x") == {}


def test_elsevier_pii_route_requires_exact_pii():
    from crawl.adapters import elsevier_api

    url = "https://www.sciencedirect.com/science/article/pii/S0048969726008429"
    assert elsevier_api.parse_pii(url) == "S0048969726008429"
    assert elsevier_api.parse_pii("https://www.sciencedirect.com/other") is None
    body = b"""<full-text-retrieval-response><coredata>
<dc:identifier>doi:10.1016/j.scitotenv.2026.182175</dc:identifier>
<eid>1-s2.0-S0048969726008429</eid>
<dc:title>Retraction notice</dc:title>
<prism:publicationName>Science of The Total Environment</prism:publicationName>
</coredata></full-text-retrieval-response>"""
    text = elsevier_api.render(body, "S0048969726008429")
    assert text and "Retraction notice" in text and "10.1016" in text
    assert elsevier_api.render(body, "OTHER") is None


def test_tiktok_island_reuses_origin_response_with_identity():
    from crawl.adapters import tiktok_island

    url = "https://www.tiktok.com/"
    assert tiktok_island.parse_request(url) == ""
    assert tiktok_island.parse_request("https://www.tiktok.com/explore") is None
    assert tiktok_island.parse_request("https://evil.example/") is None
    payload = {"__DEFAULT_SCOPE__": {
        "seo.abtest": {"canonical": "https://www.tiktok.com/explore", "pageId": "414113724856524770"},
        "webapp.browserRedirect-context": {"originalUrl": "/", "browserRedirectUrl": "/explore"},
        "webapp.foryou.video": {"itemList": [{"id": "7653601301460159764", "desc": "#ocean"}]},
    }}
    body = (
        b'<html><script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
        + json.dumps(payload).encode()
        + b"</script></html>"
    )
    text = tiktok_island.render(body, url)
    assert text and "7653601301460159764" in text and "414113724856524770" in text
    assert len(text) <= 250000
    assert tiktok_island.render(b"<html>Please wait...</html>", url) is None


def test_public_result_text_stays_under_trace_cap():
    from crawl import pipeline

    assert pipeline._cap_trace_text("x" * 300000) == "x" * 250000
    assert pipeline._cap_trace_text("short") == "short"


def test_tiktok_island_and_trace_cap_boundaries():
    from crawl import pipeline
    from crawl.adapters import tiktok_island

    assert tiktok_island.parse_request("https://tiktok.com/") == ""
    assert tiktok_island.parse_request("http://www.tiktok.com/") is None
    assert tiktok_island.parse_request("https://www.tiktok.com/?x=1") is None
    assert tiktok_island.render(b"not utf8 \xff", "https://www.tiktok.com/") is None
    assert tiktok_island.render(b'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">{}</script>', "https://www.tiktok.com/") is None
    bad = b'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">{"__DEFAULT_SCOPE__":{}}</script>'
    assert tiktok_island.render(bad, "https://www.tiktok.com/") is None
    long_payload = json.dumps({"__DEFAULT_SCOPE__": {
        "seo.abtest": {"pageId": "p", "canonical": "https://www.tiktok.com/explore"},
        "webapp.browserRedirect-context": {"originalUrl": "/"},
        "webapp.foryou.video": {"itemList": [{"id": "1", "desc": "x" * 300000}]},
    }}).encode()
    text = tiktok_island.render(
        b'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">' + long_payload + b"</script>",
        "https://www.tiktok.com/",
    )
    assert text and len(text) <= 200000
    assert pipeline._cap_trace_text("abc") == "abc"


def test_peerj_pmc_route_requires_exact_article_identity(monkeypatch):
    from crawl.adapters import peerj_pmc

    url = "https://peerj.com/articles/21973"
    assert peerj_pmc.parse_article(url) == "21973"
    assert peerj_pmc.parse_article("https://peerj.com/articles/abc") is None
    assert peerj_pmc.parse_article("https://evil.example/articles/21973") is None
    assert peerj_pmc.doi_for("21973") == "10.7717/peerj.21973"

    html = b"""<html><head><title>Perceived difficulty</title>
<meta name="citation_doi" content="10.7717/peerj.21973"></head>
<body><article><h1>Perceived difficulty</h1><p>Postural control is fundamental and this study measures learning.</p></article></body></html>"""
    text = peerj_pmc.render(html, "10.7717/peerj.21973")
    assert text and "Postural control" in text
    assert peerj_pmc.render(html, "10.7717/peerj.99999") is None


def test_peerj_pmc_fetch_boundaries(monkeypatch):
    from crawl.adapters import peerj_pmc, tiktok_island

    class Resp:
        def __init__(self, body, status=200):
            self.body, self.status = body, status

        def read(self, _limit):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    assert peerj_pmc.parse_article("https://www.peerj.com/articles/21973/") == "21973"
    assert peerj_pmc.render(b"<html>other</html>", peerj_pmc.doi_for("21973")) is None
    monkeypatch.setattr(peerj_pmc.urllib.request, "urlopen", lambda *a, **k: Resp(b"{}", 500))
    assert peerj_pmc.fetch_text("https://peerj.com/articles/21973") is None
    monkeypatch.setattr(peerj_pmc.urllib.request, "urlopen", lambda *a, **k: Resp(b'{"esearchresult":{"idlist":[]}}'))
    assert peerj_pmc.fetch_text("https://peerj.com/articles/21973") is None
    calls = []

    def fake(url, timeout):
        target = getattr(url, "full_url", str(url))
        calls.append(target)
        if "esearch" in target:
            return Resp(b'{"esearchresult":{"idlist":["13813952"]}}')
        return Resp(b'<html><meta name="citation_doi" content="10.7717/peerj.21973"><p>Postural control study prose.</p></html>')

    monkeypatch.setattr(peerj_pmc.urllib.request, "urlopen", fake)
    text = peerj_pmc.fetch_text("https://peerj.com/articles/21973")
    assert text and "Postural control" in text
    assert any("PMC13813952" in call for call in calls)

    def bad(url, timeout):
        raise OSError("offline")

    assert tiktok_island.parse_request("https://www.tiktok.com") is None


def test_crossref_exact_url_route_matches_resource_url(monkeypatch):
    from crawl.adapters import crossref_exact_url as cu

    jama = "https://jamanetwork.com/journals/jama/fullarticle/2856583"
    fepbl = "https://fepbl.com/index.php/ijarss/article/view/2386"
    assert cu.parse_target(jama) == ("10.1001", "2026-01-01", "2026-12-31")
    assert cu.parse_target(fepbl) == ("10.51594", "2026-01-01", "2026-12-31")
    assert cu.parse_target("https://evil.example/x") is None

    item = {
        "DOI": "10.51594/ijarss.v8i10.2386",
        "title": ["Applying the Flipped classroom model"],
        "container-title": ["IJARSS"],
        "abstract": ["A study of Grade 4 students."],
        "resource": {"primary": {"URL": fepbl}},
    }
    text = cu.render(item, fepbl)
    assert text and "Flipped classroom" in text and fepbl in text
    assert cu.render(item, jama) is None

    pages = [
        {"items": [{"DOI": "OTHER", "resource": {"primary": {"URL": "https://other/"}}}], "next-cursor": "next"},
        {"items": [item], "next-cursor": "end"},
    ]
    calls = []

    def fake_get(url, timeout):
        calls.append(url)
        return pages[len(calls) - 1], 200

    monkeypatch.setattr(cu, "_get_page", fake_get)
    text = cu.fetch_text(fepbl, timeout=5)
    assert text and "Flipped classroom" in text
    assert any("cursor=next" in call for call in calls)


def test_crossref_exact_url_boundaries(monkeypatch):
    from crawl.adapters import crossref_exact_url as cu

    assert cu.parse_target("https://evil.example/x") is None
    assert cu.parse_target("not-a-url") is None
    assert cu.render({}, "https://fepbl.com/index.php/ijarss/article/view/2386") is None
    no_url = {"DOI": "X", "title": ["T"], "resource": {"primary": {"URL": "https://other/"}}}
    assert cu.render(no_url, "https://fepbl.com/index.php/ijarss/article/view/2386") is None
    no_title = {"DOI": "X", "resource": {"primary": {"URL": "https://fepbl.com/index.php/ijarss/article/view/2386"}}}
    assert cu.render(no_title, "https://fepbl.com/index.php/ijarss/article/view/2386") is None
    monkeypatch.setattr(cu, "_get_page", lambda *a, **k: ({}, 500))
    assert cu.fetch_text("https://fepbl.com/index.php/ijarss/article/view/2386", timeout=5) is None
    monkeypatch.setattr(cu, "_get_page", lambda *a, **k: ({"items": [1], "next-cursor": ""}, 200))
    assert cu.fetch_text("https://fepbl.com/index.php/ijarss/article/view/2386", timeout=5) is None


def test_crossref_exact_url_fetch_exception_and_pages(monkeypatch):
    import urllib.request

    from crawl.adapters import crossref_exact_url as cu

    target = "https://fepbl.com/index.php/ijarss/article/view/2386"
    assert cu.fetch_text("https://other.example/x") is None
    assert cu.render(None, target) is None
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    assert cu.fetch_text(target, timeout=1) is None

    class Resp:
        status = 200

        def read(self, _limit):
            return json.dumps({"message": {"items": [], "next-cursor": ""}}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Resp())
    assert cu.fetch_text(target, timeout=1) is None

    bad = Resp()
    bad.status = 500
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: bad)
    assert cu._get_page("https://api.crossref.org/works", 1) == ({}, 500)


def test_doi_path_crossref_route_requires_exact_resource_url(monkeypatch):
    from crawl.adapters import doi_path_crossref as dp

    target = "http://iluminace.cz/doi/10.58193/ilu.1832.html"
    assert dp.parse_doi(target) == "10.58193/ilu.1832"
    assert dp.parse_doi("http://iluminace.cz/doi/10.58193/OTHER.html") == "10.58193/OTHER"
    assert dp.parse_doi("https://evil.example/doi/10.58193/ilu.1832.html") is None

    item = {
        "DOI": "10.58193/ilu.1832",
        "title": ["The Cinema of Two Faces"],
        "author": [{"given": "Rudolf", "family": "Schimera"}],
        "container-title": ["Iluminace"],
        "published": {"date-parts": [[2026, 1, 1]]},
        "resource": {"primary": {"URL": target}},
    }
    text = dp.render(item, target)
    assert text and "The Cinema of Two Faces" in text and target in text
    assert dp.render(item, "http://iluminace.cz/doi/10.58193/other.html") is None

    monkeypatch.setattr(dp, "_get_work", lambda doi, timeout: item)
    fetched = dp.fetch_text(target, timeout=2)
    assert fetched and "Schimera" in fetched


def test_doi_path_crossref_error_and_render_branches(monkeypatch):
    import urllib.request

    from crawl.adapters import doi_path_crossref as dp

    target = "http://iluminace.cz/doi/10.58193/ilu.1832.html"
    assert dp.parse_doi("https://evil.example/doi/10.1/x.html") is None
    assert dp.parse_doi("http://iluminace.cz/doi/10.1/x.txt") is None
    assert dp.render(None, target) is None
    assert dp.render({"DOI": "10.1/x"}, target) is None
    assert dp._clean(["<b>A&amp;B</b>"]) == "A&B"
    assert dp._authors([{"given": "A", "family": "B"}, "C"]) == "A B, C"
    assert dp._authors("not a list") == ""

    bad = {"DOI": "10.58193/ilu.1832", "title": ["T"], "resource": {"primary": {"URL": "http://other"}}}
    assert dp.render(bad, target) is None
    good = {
        "DOI": "10.58193/ilu.1832",
        "title": ["T"],
        "resource": {"primary": {"URL": target}},
        "abstract": ["<i>Abstract</i>"],
    }
    text = dp.render(good, target)
    assert text and "Abstract" in text and "Author" not in text

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    assert dp.fetch_text(target, timeout=1) is None

    class Resp:
        status = 500

        def read(self, _limit):
            return b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Resp())
    assert dp._get_work("10.1/x", 1) == {}

    good_resp = Resp()
    good_resp.status = 200
    good_resp.read = lambda _limit: json.dumps(
        {
            "message": {
                "DOI": "10.58193/ilu.1832",
                "title": ["T"],
                "resource": {"primary": {"URL": target}},
            }
        }
    ).encode()
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: good_resp)
    assert dp.fetch_text(target, timeout=1) is not None
    assert dp.fetch_text("https://evil.example/doi/10.1/x.html", timeout=1) is None
    assert dp.parse_doi("http://[invalid") is None


def test_ojs_oai_error_and_render_branches(monkeypatch):
    import urllib.request

    from crawl.adapters import ojs_oai as ojs

    target = "https://cjos.histr.edu.ly/index.php/journal/article/view/2826"
    assert ojs.parse_article("https://evil.example/index.php/journal/article/view/2826") is None
    assert ojs.parse_article("https://cjos.histr.edu.ly/index.php/journal/article/view/notanid") is None
    assert ojs.parse_article("https://cjos.histr.edu.ly/index.php/journal") is None
    assert ojs.render("<!DOCTYPE html><entity>", target) is None
    assert ojs.render("<broken", target) is None

    xml = f"""<?xml version="1.0"?><OAI-PMH><record><header><identifier>oai:ojs2.cjos.histr.edu.ly:article/2826</identifier></header><metadata><dc><title>T</title><identifier>{target}</identifier></dc></metadata></record></OAI-PMH>"""
    text = ojs.render(xml, target)
    assert text and "T" in text and target in text
    assert "Author" not in text and "Abstract" not in text
    assert ojs.render(xml.replace("article/2826", "article/9999"), target) is None
    assert ojs.render(xml.replace("<title>T</title>", ""), target) is None

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    assert ojs.fetch_text(target, timeout=1) is None

    class Resp:
        status = 500

        def read(self, _limit):
            return b"bad"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Resp())
    assert ojs._get_record("https://api.example/oai", 1) == ""

    ok_resp = Resp()
    ok_resp.status = 200
    ok_resp.read = lambda _limit: xml.encode()
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: ok_resp)
    assert ojs.fetch_text(target, timeout=1) is not None
    assert ojs.fetch_text("https://evil.example/index.php/journal/article/view/2826", timeout=1) is None
    assert ojs.parse_article("http://[invalid") is None
    assert ojs.render(xml, "https://evil.example/index.php/journal/article/view/2826") is None


def test_ojs_oai_article_route_requires_exact_identifier(monkeypatch):
    from crawl.adapters import ojs_oai as ojs

    target = "https://cjos.histr.edu.ly/index.php/journal/article/view/2826"
    assert ojs.parse_article(target) == ("cjos.histr.edu.ly", "journal", "2826")
    assert ojs.parse_article("https://evil.example/index.php/journal/article/view/2826") is None

    xml = """<?xml version="1.0"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/" xmlns:dc="http://purl.org/dc/elements/1.1/"><GetRecord><record><header><identifier>oai:ojs2.cjos.histr.edu.ly:article/2826</identifier></header><metadata><dc:dc><dc:title>Impact of Information Presentation</dc:title><dc:creator>Emhimmid Elsanosi Algazairi</dc:creator><dc:description>Abstract body.</dc:description><dc:identifier>https://cjos.histr.edu.ly/index.php/journal/article/view/2826</dc:identifier><dc:relation>10.65405/yn8b7v28</dc:relation></dc:dc></metadata></record></GetRecord></OAI-PMH>"""
    text = ojs.render(xml, target)
    assert text and "Impact of Information Presentation" in text and target in text
    assert "10.65405/yn8b7v28" in text
    assert ojs.render(xml.replace("article/2826", "article/9999"), target) is None

    monkeypatch.setattr(ojs, "_get_record", lambda url, timeout: xml)
    fetched = ojs.fetch_text(target, timeout=2)
    assert fetched and "Algazairi" in fetched


def test_mediaarts_decodes_unicode_escapes_and_drops_canned_claim():
    from crawl.adapters import mediaarts_sparql as ma

    def _body(label: str) -> bytes:
        return (
            "<https://mediaarts-db.artmuseums.go.jp/id/A123456> "
            f'<http://www.w3.org/2000/01/rdf-schema#label> "{label}"@ja .\n'
            "<https://mediaarts-db.artmuseums.go.jp/id/A123456> "
            '<https://schema.org/identifier> "A123456" .\n'
        ).encode()

    # \uXXXX escapes decode to the real Japanese title.
    out = ma.render(_body("\\u30de\\u30f3\\u30ac A"), "A123456")
    assert out is not None
    assert "\u30de\u30f3\u30ac A" in out, out
    assert "animation video package series" not in out  # canned claim removed
    # Raw UTF-8 survives too: the old unicode_escape roundtrip returned None.
    out2 = ma.render(_body("マンガ A"), "A123456")
    assert out2 is not None and "\u30de\u30f3\u30ac A" in out2, out2


def test_discovery_survives_a_malformed_crawl_delay():
    from crawl.adapters.discovery import SitemapDiscoveryPort

    port = SitemapDiscoveryPort()
    # A hostile robots.txt with a non-numeric Crawl-delay must not kill the
    # whole discovery call.
    port._remember_robots(
        "https://x.test/robots.txt",
        "User-agent: *\nCrawl-delay: soon\nDisallow:\n",
    )
    assert "https://x.test" not in port._delays  # malformed delay ignored
    # A valid star-group delay on a rule-less robots file is still honored.
    port._remember_robots(
        "https://y.test/robots.txt",
        "User-agent: *\nCrawl-delay: 2.5\n",
    )
    assert port._delays["https://y.test"] == 2.5


def test_kgl_abstract_survives_a_top_level_json_array(monkeypatch):
    import urllib.request

    from crawl.adapters import kgl_abstract as ka

    class FakeResponse:
        status = 200

        def read(self, limit):
            return b"[1, 2, 3]"

    monkeypatch.setattr(
        urllib.request, "urlopen", lambda request, timeout=10.0: FakeResponse()
    )
    assert ka.fetch_text("https://x.test/abs/10.1234/RADE-1") is None


def test_peerj_pmc_survives_a_top_level_json_array(monkeypatch):
    from crawl.adapters import peerj_pmc as pp

    monkeypatch.setattr(pp, "_get", lambda url, timeout=15.0: (b"[1, 2]", 200))
    assert pp.fetch_text("https://peerj.com/articles/21969") is None


def test_impersonate_target_is_configurable_and_validated(monkeypatch):
    from crawl.adapters.http import _impersonate_target
    from crawl.ports import PortError

    monkeypatch.setenv("CRAWL_IMPERSONATE", "chrome120")
    assert _impersonate_target() == "chrome120"

    monkeypatch.setenv("CRAWL_IMPERSONATE", "not-a-browser")
    with pytest.raises(PortError, match="unknown CRAWL_IMPERSONATE"):
        _impersonate_target()
