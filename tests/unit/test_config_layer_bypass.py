"""File-driven config must reach every call site that reads an env-backed key.

r3-02 class regression guard: a crawl.toml value for a schema key is honored
even when the call site historically read os.environ directly. Env still wins
over the file; an unset env with no file falls back to the site default.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

from crawl import appconfig


@pytest.fixture()
def toml_config(tmp_path, monkeypatch):
    def _write(body: str) -> Path:
        (tmp_path / "crawl.toml").write_text(body)
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("CRAWL_PROXY_URL", raising=False)
        monkeypatch.delenv("CRAWL_FORGE_ARCHIVE", raising=False)
        monkeypatch.delenv("CRAWL_FIRECRAWL_URL", raising=False)
        monkeypatch.delenv("CRAWL_FIRECRAWL_API_KEY", raising=False)
        monkeypatch.delenv("CRAWL_FLARESOLVERR_URL", raising=False)
        monkeypatch.delenv("CRAWL_WMB_MD_MODE", raising=False)
        monkeypatch.delenv("CRAWL_PDF_INSPECTOR", raising=False)
        monkeypatch.delenv("CRAWL_DAEMON_SOCKET", raising=False)
        appconfig.reset_cache()
        return tmp_path

    yield _write
    appconfig.reset_cache()


def test_proxy_url_from_file(toml_config):
    toml_config('[network]\nproxy_url = "http://192.0.2.10:8080"\n')
    from crawl.adapters.proxy import proxy_client_kwargs

    kwargs = proxy_client_kwargs()
    assert kwargs["proxies"]["http"] == "http://192.0.2.10:8080"


def test_env_still_beats_file_for_proxy(toml_config, monkeypatch):
    toml_config('[network]\nproxy_url = "http://192.0.2.10:8080"\n')
    monkeypatch.setenv("CRAWL_PROXY_URL", "http://192.0.2.99:9")
    from crawl.adapters.proxy import proxy_client_kwargs

    assert proxy_client_kwargs()["proxies"]["http"] == "http://192.0.2.99:9"


def test_forge_archive_budget_from_file(toml_config):
    toml_config("[recovery]\nforge_archive_budget = 5\n")
    from crawl._internal.forge_archive import budget

    assert budget() == 5


def test_forge_archive_budget_zero_disables(toml_config):
    toml_config("[recovery]\nforge_archive_budget = 0\n")
    from crawl._internal.forge_archive import budget

    assert budget() == 0


def test_firecrawl_url_from_file(toml_config):
    toml_config('[providers]\nfirecrawl.url = "http://127.0.0.1:9999"\n')
    from crawl.adapters.firecrawl import FirecrawlPort

    provider = FirecrawlPort()
    assert provider.base_url == "http://127.0.0.1:9999"


def test_flaresolverr_endpoint_from_file(toml_config):
    toml_config('[providers]\nflaresolverr.endpoint = "http://127.0.0.1:9998"\n')
    from crawl.adapters.flaresolverr import FlareSolverrPort

    assert FlareSolverrPort().endpoint == "http://127.0.0.1:9998"


def test_md_mode_from_file(toml_config):
    toml_config('[extraction]\nmd_mode = "official_h2t"\n')
    from crawl.adapters.markdown import _resolve_mode

    assert _resolve_mode(None) == "official_h2t"


def test_pdf_inspector_kill_switch_from_file(toml_config):
    toml_config("[extraction]\npdf_inspector = false\n")
    from crawl.adapters.pdf import _pdf_kind

    kind, pages = _pdf_kind(b"%PDF-1.4 nothing", "")
    assert kind == "unknown"
    assert not pages


def test_daemon_socket_from_file(toml_config):
    toml_config('[cli]\ndaemon_socket = "/tmp/audit-daemon.sock"\n')
    from crawl.__main__ import _daemon_socket

    assert _daemon_socket() == "/tmp/audit-daemon.sock"
