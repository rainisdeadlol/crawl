"""Thread replies the primary extractor drops entirely.

Rank-2 attribution class: content-dropped pages where the reference is tens of
thousands of chars and the port ships a nav/OP shell. Diagnosis on the in-hand
bytes said the content is in comment-shaped containers (``div.comments`` and
friends). trafilatura prunes those containers when ``include_comments`` is
off, so the thread never reaches ``text``; with it on, the replies ship.
"""

from __future__ import annotations

from crawl.adapters.extract import TrafilaturaExtractPort


def _thread_page() -> bytes:
    """A thread whose replies live in a comment container, no schema seed.

    Trafilatura only routes captured posts into the body when the page carries
    a DiscussionForumPosting seed; without one the comment container is the
    posts' only home, so ``include_comments`` is what decides whether they
    survive. Small on purpose: under ``_THIN_MIN_HTML`` the lxml-floor swap
    cannot mask the drop.
    """
    posts = "".join(
        f'<li class="post"><p>User{i} wrote a detailed reply here with several '
        f"words of substance about the topic under discussion.</p></li>"
        for i in range(1, 6)
    )
    html = (
        '<html><head><title>Thread about widgets</title></head><body>'
        '<nav><a href="/a">Home</a><a href="/b">Forums</a><a href="/c">Help</a></nav>'
        "<main><h1>Thread about widgets</h1>"
        "<p>The original poster asks a detailed question about how widgets behave.</p>"
        f'<div class="comments">{posts}</div></main>'
        "<footer>Copyright 2026 Example Site</footer></body></html>"
    )
    return html.encode()


def test_thread_replies_survive_the_primary_extraction() -> None:
    record = TrafilaturaExtractPort().extract(
        _thread_page(), "https://forum.test/t/thread"
    )

    for user in range(1, 6):
        assert f"User{user} wrote a detailed reply" in record.text, (
            f"reply {user} is page content, not a comment to prune"
        )
