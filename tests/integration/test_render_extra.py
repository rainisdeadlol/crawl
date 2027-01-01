"""The render extra: default installs ship no driver, and the error says so."""

import asyncio
from pathlib import Path

import pytest

from crawl.adapters.browser import BrowserError, BrowserLauncher


def test_render_extra_is_not_a_runtime_dependency():
    import tomllib

    data = tomllib.loads(Path("pyproject.toml").read_text())
    deps = " ".join(data["project"]["dependencies"])
    assert "patchright" not in deps
    assert data["project"]["optional-dependencies"]["render"] == ["patchright>=1.66.1"]


def test_missing_driver_error_names_the_render_extra(monkeypatch):
    """Without patchright installed, start() fails with the install command."""
    monkeypatch.setattr(
        "crawl.adapters.browser.chromium_path", lambda engine: Path("/fake/chromium")
    )
    monkeypatch.setattr(
        "crawl.adapters.browser.BrowserLauncher._endpoint",
        lambda self: "http://127.0.0.1:1",
    )

    def raise_missing(name, *args, **kwargs):
        raise ModuleNotFoundError(f"No module named '{name}'")

    monkeypatch.setattr("crawl.adapters.browser.import_module", raise_missing)
    with pytest.raises(BrowserError, match=r"crawl\[render\]"):
        asyncio.run(BrowserLauncher("headless-shell").start())
