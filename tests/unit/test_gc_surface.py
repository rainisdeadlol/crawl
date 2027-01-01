"""The GC-disable wrapper around the extraction body."""

import gc

from crawl.adapters.extract import _trafilatura_surface


def test_gc_restored_after_extraction(monkeypatch):
    """The wrapper must leave the interpreter's GC enabled, with or
    without the kill switch, and the record must be intact."""
    monkeypatch.delenv("CRAWL_DISABLE_GC", raising=False)
    r = _trafilatura_surface("<html><body><p>gc test text for the surface</p></body></html>")
    assert gc.isenabled()
    assert "gc test text" in r.text

    monkeypatch.setenv("CRAWL_DISABLE_GC", "0")
    r2 = _trafilatura_surface("<html><body><p>gc test text for the surface</p></body></html>")
    assert gc.isenabled()
    assert "gc test text" in r2.text
