"""URL-gated route adapters load on first attribute access, not at import."""
import subprocess
import sys

import pytest


def _run(code: str) -> str:
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_pipeline_import_does_not_load_route_adapters():
    code = (
        "import sys, crawl.pipeline as p;"
        "print(' '.join(str(int(name in sys.modules)) for name in ("
        "'crawl.adapters.artpark_artist', 'crawl.adapters.social_profile',"
        "'crawl.adapters.spotify_oembed', 'crawl.adapters.wayback_exact')),"
        "type(p._OFFICIAL_RECOVERY._rows).__name__)"
    )
    assert _run(code) == "0 0 0 0 NoneType"


def test_lazy_module_loads_on_first_access_and_supports_patching():
    code = (
        "import sys;"
        "from crawl._internal.lazy_module import lazy_module;"
        "proxy = lazy_module('crawl.adapters.artpark_artist');"
        "before = 'crawl.adapters.artpark_artist' in sys.modules;"
        "original = proxy.parse_slug;"
        "after = 'crawl.adapters.artpark_artist' in sys.modules;"
        "proxy.parse_slug = lambda u: 'patched';"
        "patched = proxy.parse_slug('x');"
        "proxy.parse_slug = original;"
        "print(int(before), int(after), callable(original), patched)"
    )
    assert _run(code) == "0 1 True patched"


def test_official_recovery_table_builds_on_first_access():
    code = (
        "import crawl.pipeline as p;"
        "before = p._OFFICIAL_RECOVERY._rows is None;"
        "n = len(p._OFFICIAL_RECOVERY);"
        "after = p._OFFICIAL_RECOVERY._rows is None;"
        "print(int(before), n > 0, int(after))"
    )
    assert _run(code) == "1 True 0"


def test_lazy_module_propagates_missing_attribute_errors():
    from crawl._internal.lazy_module import lazy_module

    proxy = lazy_module("crawl.adapters.artpark_artist")
    with pytest.raises(AttributeError):
        getattr(proxy, "definitely_not_a_real_attribute")
