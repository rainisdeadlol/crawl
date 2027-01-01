"""One plain synchronous urllib GET with caller-supplied headers and read cap.

Every hop passes the SSRF authority (crawl.net). urllib follows redirects
silently, so checking only the initial URL is not enough: a public API host
answering 302 to a private address must be blocked before the second
connection. The guarded redirect handler installs once; tests that stub
urllib.request.urlopen bypass it entirely, as they bypass the network.
"""

from __future__ import annotations

import urllib.error
import urllib.request
from collections.abc import Callable

from crawl.net import is_public_url


class SsrfRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_public_url(str(newurl)):
            raise urllib.error.URLError(f"non-public redirect blocked: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(SsrfRedirectHandler())
# urlopen() uses the installed default opener: every urllib fetch in the
# process (archive, datamine, forge_archive, plain_http.get) gets the redirect
# guard without each site threading an opener through. Tests that stub
# urlopen bypass both the function and the opener, unchanged.
urllib.request.install_opener(_OPENER)


def guarded_opener() -> SsrfRedirectHandler:
    """A fresh SSRF-validated redirect handler (per-hop check for direct use)."""
    return SsrfRedirectHandler()


def check_url(url: str) -> None:
    """Raise URLError unless the URL passes the SSRF authority."""
    if not is_public_url(url):
        raise urllib.error.URLError(f"non-public address blocked: {url}")


def get(
    url: str, timeout: float, *, accept: str, user_agent: str, limit: int
) -> tuple[bytes, int]:
    check_url(url)
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": user_agent})
    # urlopen, not _OPENER.open: the installed opener above already carries the
    # redirect guard, and tests stub exactly this function.
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(limit + 1), int(resp.status)


def getter(accept: str, user_agent: str, limit: int) -> Callable[[str, float], tuple[bytes, int]]:
    """Bind one adapter's constants and return the two-argument GET it calls."""

    def _get(url: str, timeout: float) -> tuple[bytes, int]:
        return get(url, timeout, accept=accept, user_agent=user_agent, limit=limit)

    return _get
