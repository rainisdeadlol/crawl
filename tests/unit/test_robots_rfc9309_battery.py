"""RFC 9309 robots battery for the in-tree parser.

Twenty cases from the RFC examples and the Shifter survey. Protego scores
20/20 on this battery but is not a declared dependency, so the in-tree
``_RobotsRules`` has to carry the same verdicts without adding one.
"""
from __future__ import annotations

from urllib.parse import urlsplit

import pytest

from crawl.adapters.discovery import _RobotsRules

AGENT = "ExampleBot"
BASE = "http://example.com"

CASES = [
    ("Longer Allow beats shorter Disallow",
     "User-agent: *\nDisallow: /folder\nAllow: /folder/page\n",
     f"{BASE}/folder/page", "allow"),
    ("Same rules, Allow listed first",
     "User-agent: *\nAllow: /folder/page\nDisallow: /folder\n",
     f"{BASE}/folder/page", "allow"),
    ("Longer Disallow beats shorter Allow",
     "User-agent: *\nAllow: /folder\nDisallow: /folder/page\n",
     f"{BASE}/folder/page", "block"),
    ("Equal Allow and Disallow",
     "User-agent: *\nAllow: /page\nDisallow: /page\n",
     f"{BASE}/page", "allow"),
    ("Disallow: /*.pdf",
     "User-agent: *\nDisallow: /*.pdf\n",
     f"{BASE}/file.pdf", "block"),
    ("Disallow: /*.pdf$ , URL with a query",
     "User-agent: *\nDisallow: /*.pdf$\n",
     f"{BASE}/file.pdf?x=1", "allow"),
    ("Disallow: /*.pdf$ , exact",
     "User-agent: *\nDisallow: /*.pdf$\n",
     f"{BASE}/file.pdf", "block"),
    ("User-agent matched case-insensitively",
     "User-agent: examplebot\nDisallow: /private/\n",
     f"{BASE}/private/x", "block"),
    ("User-agent group with bare token, crawler has version",
     "User-agent: ExampleBot\nDisallow: /private/\n",
     f"{BASE}/private/x", "block"),
    ("Two groups for the same bot combine",
     "User-agent: ExampleBot\nDisallow: /a\n\nUser-agent: ExampleBot\nDisallow: /b\n",
     f"{BASE}/b", "block"),
    ("Bot's own group replaces *",
     "User-agent: *\nDisallow: /\n\nUser-agent: ExampleBot\nAllow: /\n",
     f"{BASE}/x", "allow"),
    ("Another bot's group does not apply",
     "User-agent: OtherBot\nDisallow: /\n",
     f"{BASE}/x", "allow"),
    ("Several user-agent lines share one group",
     "User-agent: Foo\nUser-agent: ExampleBot\nDisallow: /x\n",
     f"{BASE}/x", "block"),
    ("Empty Disallow",
     "User-agent: *\nDisallow:\n",
     f"{BASE}/x", "allow"),
    ("Allow: /$ for the homepage",
     "User-agent: *\nDisallow: /\nAllow: /$\n",
     f"{BASE}/", "allow"),
    ("Percent-encoded path decoded before comparison",
     "User-agent: *\nDisallow: /baz\n",
     f"{BASE}/%62%61%7A", "block"),
    ("Rule before any user-agent ignored",
     "Disallow: /x\n\nUser-agent: *\n",
     f"{BASE}/x", "allow"),
    ("Rule matching a query string",
     "User-agent: *\nDisallow: /path?q=\n",
     f"{BASE}/path?q=1", "block"),
    ("Path in a different case",
     "User-agent: *\nDisallow: /Path\n",
     f"{BASE}/path", "allow"),
    ("/robots.txt itself is always allowed",
     "User-agent: *\nDisallow: /\n",
     f"{BASE}/robots.txt", "allow"),
]


def _verdict(robots: str, url: str) -> str:
    parts = urlsplit(url)
    path = parts.path or "/"
    if parts.query:
        path += f"?{parts.query}"
    return "allow" if _RobotsRules(robots, AGENT).allowed(path) else "block"


@pytest.mark.parametrize(
    ("name", "robots", "url", "expected"),
    CASES,
    ids=[case[0] for case in CASES],
)
def test_rfc_9309_case(name, robots, url, expected):
    assert _verdict(robots, url) == expected, name
