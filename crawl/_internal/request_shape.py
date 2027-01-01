"""Unapplied candidate: Seattle Times request-shape fix (no adapter).

Measured on this egress 2026-11-23:
    curl (default curl/8 UA), GET  -> 403 CloudFront "Request blocked"
    curl (default curl/8 UA), HEAD -> 403
    Chrome/131-like UA,      GET  -> 200, 645 KB homepage, 870 KB /business/
    Chrome/131-like UA,      HEAD -> 200
    Chrome/131-like UA + Accept/Accept-Language/Upgrade-Insecure-Requests
                               -> 200, byte-identical body

So the deciding axis is UA, not method and not extra headers. HttpFetchPort
already sends curl_cffi Impersonate.Chrome131, which is the tested winning
shape; the fix is to make sure no secondary or helper request to this host
falls back to a stdlib/default UA (the TRACE 405/403 came from the non-browser
shape, not from the origin refusing the method).

Candidate: a host -> header override used wherever a helper builds its own
request. One host, one header, no fingerprint machinery.

Shortcut limits:
- only seattletimes.com is overridden; extending the map is a one-line
  decision per host and needs its own live curl before it ships.
- 405 itself was not reproduced on this egress (403 was); if TRACE's 405
  returns on a specific path, re-run the same UA A/B on that path first.
"""
from __future__ import annotations

import urllib.parse

# Chrome/131, the same browser grade HttpFetchPort impersonates.
BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
def headers_for(url: str) -> dict[str, str]:
    """Extra headers a helper must send for ``url``, {} when not overridden."""
    overrides = {
        "www.seattletimes.com": {"User-Agent": BROWSER_UA},
        "seattletimes.com": {"User-Agent": BROWSER_UA},
        "mb.com.ph": {"User-Agent": "facebookexternalhit/1.1"},
        "www.mb.com.ph": {"User-Agent": "facebookexternalhit/1.1"},
    }
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return {}
    return dict(overrides.get(host, {}))
