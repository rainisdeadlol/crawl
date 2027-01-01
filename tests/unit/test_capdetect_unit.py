"""select_lanes: capability signal -> score-ranked lane fan."""
from __future__ import annotations

from crawl._internal.capdetect import select_lanes

ALL_SIGNALS = (
    "http2",
    "cloudflare",
    "json",
    "pdf",
    "image",
    "js_shell",
    "safari_impersonation",
)


def test_cloudflare_puts_browser_lane_first() -> None:
    assert select_lanes({"cloudflare": True})[0] == "patchright"


def test_pdf_puts_pdf_lane_first() -> None:
    assert select_lanes({"pdf": True})[0] == "pdf"


def test_fan_is_capped_at_four_lanes() -> None:
    lanes = select_lanes({name: True for name in ALL_SIGNALS})
    assert len(lanes) == 4


def test_no_signals_returns_default_http_extract_pair() -> None:
    assert select_lanes({}) == ("http", "trafilatura")


def test_unknown_signal_keys_are_ignored() -> None:
    assert select_lanes({"websocket": True, "grpc": False}) == ("http", "trafilatura")


def test_safari_impersonation_promotes_http_first() -> None:
    # Impersonating fetch wins where plain clients get a 401.
    assert select_lanes({"safari_impersonation": True})[0] == "http"
