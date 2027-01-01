from crawl._internal.url import dedupe, normalize


def test_dot_segments_removed():
    assert normalize("https://example.com/a/../b") == "https://example.com/b"
    assert normalize("https://example.com/a/./b") == "https://example.com/a/b"
    assert normalize("https://example.com/a/b/..") == "https://example.com/a/"
    assert normalize("https://example.com/../a") == "https://example.com/a"


def test_percent_encoding_normalized():
    # Unreserved characters are decoded; reserved stay encoded with upper hex.
    assert normalize("https://example.com/%61") == "https://example.com/a"
    assert normalize("https://example.com/%2f") == "https://example.com/%2F"
    assert normalize("https://example.com/a%20b") == "https://example.com/a%20b"


def test_equivalent_spellings_dedupe_to_one():
    urls = [
        "https://example.com/a/../b",
        "https://example.com/b",
        "https://example.com/%62",  # %62 == 'b'
    ]
    assert dedupe(urls) == ["https://example.com/b"]


def test_existing_canonical_rules_still_hold():
    assert normalize("HTTPS://Example.COM:443/x#frag") == "https://example.com/x"
    assert normalize("https://example.com") == "https://example.com/"
    assert normalize("ftp://example.com/x") == ""
    assert normalize("not a url") == ""


def test_tracking_params_stripped():
    # Analytics tags fragment the dedupe key so the same page is crawled once
    # per campaign tag (trawl's canonicalization policy). Names only: the
    # surviving segments keep their raw encoding.
    assert normalize("https://example.com/p?utm_source=newsletter&id=1") == (
        "https://example.com/p?id=1"
    )
    assert normalize("https://example.com/p?fbclid=x&id=1") == "https://example.com/p?id=1"
    assert normalize("https://example.com/p?gclid=x") == "https://example.com/p"
    assert normalize("https://example.com/p?mc_cid=a&mc_eid=b") == "https://example.com/p"
    assert normalize("https://example.com/p?_ga=1.2.3") == "https://example.com/p"


def test_non_tracking_params_untouched():
    assert (
        normalize("https://example.com/p?id=1&tab=2") == "https://example.com/p?id=1&tab=2"
    )
    assert (
        normalize("https://example.com/p?utm_medium=cpc&time=2")
        == "https://example.com/p?time=2"
    )
