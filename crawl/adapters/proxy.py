"""Optional free proxy wiring for the HTTP client.

Paid proxies are rejected by ruling; this honors only an explicitly provided
proxy URL. With nothing set the returned kwargs are empty, so default behavior
does not change.
"""
from __future__ import annotations

from typing import Any

from crawl import appconfig

PROXY_ENV = "CRAWL_PROXY_URL"


def proxy_client_kwargs(proxy_url: str | None = None) -> dict[str, Any]:
    """curl_cffi session kwargs for an explicit proxy, or ``{}`` when unset."""
    url = proxy_url if proxy_url is not None else appconfig.value(PROXY_ENV, "")
    if not url:
        return {}
    return {"proxies": {"http": url, "https": url}}
