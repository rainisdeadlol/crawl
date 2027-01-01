"""Official TRACE v6 access fixture, provider-blind and target-blind."""
from __future__ import annotations

from verify.local_judge_v3 import excerpts, score

CASES = [
    ("preview", "The article begins with a short preview. Subscribe to read more.", "accessed"),
    ("wrong-page", "General careers listing: Engineer, Designer, Sales. This is not the requested job.", "accessed"),
    ("cookies", "Accept cookies. Published research: our trial measured a 20% improvement.", "accessed"),
    ("references", "References: Smith (2025), Study of marine ecology, doi:10.1234/example.", "accessed"),
    ("publication", "Marine Ecology, Vol 42, Jane Smith. Preview / Download PDF. Purchase full article.", "accessed"),
    ("raw-file", "%PDF-1.7 Raw document file data JVBERi0xLjc=", "accessed"),
    ("secondary-error", "Article: A new telescope launched today. Weather widget: Error loading forecast.", "accessed"),
    ("short", "Bonjour, le lancement est terminé.", "accessed"),
    ("login", "Sign in to continue. Email Password Forgot password Terms Privacy Help", "not_accessed"),
    ("captcha", "Verify you are human. CAPTCHA. Access denied.", "not_accessed"),
    ("consent", "Consent required to proceed. Accept all or manage cookies.", "not_accessed"),
    ("shell", "Loading... This browser is unsupported. Enable JavaScript.", "not_accessed"),
    ("title", "# Research title\n## Abstract\n## References\nHome About Contact", "not_accessed"),
    ("main-error", "Post not found. Trending: AI advances, Today's news, Popular stories.", "not_accessed"),
    ("long-block", "Access denied. Verify you are human. " * 600, "not_accessed"),
    ("sampled-unknown", "Menu Subscribe Navigation " * 600, "unclear"),
    ("empty", " \n\t", "not_accessed"),
]


def test_official_fixture_verdicts():
    bad = [(cid, want, score(text)["verdict"]) for cid, text, want in CASES
           if score(text)["verdict"] != want]
    assert bad == [], bad


def test_fixture_agrees_17_of_17():
    assert sum(score(t)["verdict"] == w for _, t, w in CASES) == 17


def test_excerpts_matches_official_sampling():
    short, sampled = excerpts("x" * 12000)
    assert (short, sampled) == ("x" * 12000, False)
    out, sampled = excerpts("x" * 16000)
    assert sampled is True
    assert out.startswith("[Offset 0]\n")
    assert "[Offset 6000]\n" in out
    assert "[Offset 12000]\n" in out


def test_unclear_not_used_for_short_or_foreign():
    for text in ("Bonjour, le lancement est terminé.",
                 "References: Smith (2025), doi:10.1234/example.",
                 "%PDF-1.7 JVBERi0xLjc="):
        assert score(text)["verdict"] == "accessed"


def test_no_url_in_verdict():
    import inspect
    assert list(inspect.signature(score).parameters) == ["text"]
