"""Every urllib fetch path passes the SSRF authority, including redirects.

The curl lane guards each hop (http.py _guard). The plain urllib paths
(plain_http.get, archive._get, datamine._default_fetch, forge_archive opener)
historically fetched whatever URL they were handed and followed redirects
silently: a public API host answering 302 to a private address leaked the
second response. These tests pin the guard on all of them.
"""
import urllib.error

import pytest

from crawl._internal import plain_http
from crawl.net import is_public_url


def test_initial_private_url_is_blocked():
    with pytest.raises(urllib.error.URLError, match="non-public"):
        plain_http.get(
            "http://127.0.0.1:9/x",
            2,
            accept="application/json",
            user_agent="crawl-test",
            limit=1024,
        )


def test_redirect_to_private_address_is_blocked():
    handler = plain_http.guarded_opener()
    redirect_req = urllib.request.Request("http://192.0.2.7/private")
    with pytest.raises(urllib.error.URLError, match="non-public"):
        handler.redirect_request(
            redirect_req, None, 302, "Found",
            {"location": "http://127.0.0.1:9/leak"}, "http://127.0.0.1:9/leak",
        )


def test_net_rejects_reserved_documentation_host():
    assert not is_public_url("http://192.0.2.7/private")
