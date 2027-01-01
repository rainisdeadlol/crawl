"""Surface-field additions: JSON-LD parsing and image variants."""

from crawl.adapters.extract import _surface_fields

HTML = """<html><head>
<meta property="og:image" content="https://x.test/og.png">
<script type="application/ld+json">{"@type": "Article", "headline": "Hi"}</script>
<script type="application/ld+json">not json at all</script>
</head><body>
<img src="https://x.test/a.jpg" srcset="https://x.test/a-640.jpg 640w, https://x.test/a-1600.jpg 1600w">
<iframe src="https://x.test/frame"></iframe>
</body></html>"""


def test_json_ld_blocks_are_parsed_and_invalid_blocks_skipped():
    fields = _surface_fields(HTML, "https://x.test/page")
    assert fields["json_ld"] == [{"@type": "Article", "headline": "Hi"}]


def test_json_ld_list_type_merges_with_microdata_without_crashing():
    # JSON-LD @type may legally be a list; a list in the dedupe set raised
    # TypeError and cost the page its whole extraction (8 WCXB pages, 12-30).
    html = """<html><head>
<script type="application/ld+json">{"@type": ["Article", "NewsArticle"], "headline": "Hi"}</script>
</head><body>
<div itemscope itemtype="https://schema.org/Article"><span itemprop="headline">Hi</span></div>
</body></html>"""
    fields = _surface_fields(html, "https://x.test/page")
    assert fields["json_ld"][0]["headline"] == "Hi"


def test_duplicated_og_description_stays_a_string():
    # A page with two og:description tags shipped og_description as a list;
    # the description consumer .casefold()ed it and lost the page (0195).
    from crawl.adapters.extract_surface import _page_metadata
    html = """<html><head>
<meta property="og:description" content="First summary.">
<meta property="og:description" content="Second summary.">
<meta name="description" content="Bare description.">
</head><body><p>Body text.</p></body></html>"""
    meta = _page_metadata(html)
    assert meta["og_description"] == "First summary. Second summary."
    assert meta["description"] == "Bare description."


def test_image_variants_cover_every_srcset_candidate_and_og_image():
    fields = _surface_fields(HTML, "https://x.test/page")
    urls = {v["url"] for v in fields["image_variants"]}
    assert {
        "https://x.test/a-640.jpg",
        "https://x.test/a-1600.jpg",
        "https://x.test/og.png",
    } <= urls


def test_image_variants_descriptor_is_kept_when_present():
    fields = _surface_fields(HTML, "https://x.test/page")
    by_url = {v["url"]: v.get("descriptor", "") for v in fields["image_variants"]}
    assert by_url["https://x.test/a-1600.jpg"] == "1600w"


def test_link_role_skip_nav_footer_content():
    from lxml import html as lxml_html

    from crawl.adapters.extract import _link_role

    def anchor(markup):
        return lxml_html.fromstring(f"<html><body>{markup}</body></html>").xpath("//a")[0]

    assert _link_role(anchor('<a href="#x" class="skip">Skip</a>')) == "skip"
    assert _link_role(anchor('<nav><a href="/x" class="menu">Menu</a></nav>')) == "nav"
    assert _link_role(anchor('<footer><a href="/c" class="copyright">c</a></footer>')) == "footer"
    assert _link_role(anchor('<main><a href="/x">Read</a></main>')) == "content"


def test_resolve_http_absolute_relative_and_rejected():
    from urllib.parse import urlsplit

    from crawl.adapters.extract import _resolve_http

    base = "https://base.test/page"
    base_parts = urlsplit(base)
    assert _resolve_http("https://x.test/a", base) == "https://x.test/a"
    assert _resolve_http("/a", base) == "https://base.test/a"
    assert _resolve_http("/a", base, base_parts) == "https://base.test/a"
    assert _resolve_http("mailto:a@b", base) == ""


def test_chrome_ratio_accepts_precomputed_chrome_text(monkeypatch):
    from lxml import html as lxml_html

    from crawl.adapters import extract_chrome

    document = lxml_html.fromstring(
        "<html><body><nav>menu home</nav><p>hello world</p></body></html>"
    )
    calls = []

    def fake_chrome_text(_document):
        calls.append(_document)
        return "menu home"

    monkeypatch.setattr(extract_chrome, "_chrome_text", fake_chrome_text)
    assert extract_chrome._chrome_ratio(document, "menu home hello", "menu home") > 0
    assert calls == []


def test_external_flag_matches_hostname_not_string_prefix():
    html = (
        "<html><body>"
        '<a href="https://Base.Test:8443/x">port and case</a>'
        '<a href="https://base.test.evil.test/x">prefix lookalike</a>'
        '<a href="https://other.test/x">other</a>'
        '<a href="/local">local</a>'
        "</body></html>"
    )
    fields = _surface_fields(html, "https://base.test/page")
    by_url = {item["url"]: item["meta"]["external"] for item in fields["links_meta"]}
    assert by_url["https://Base.Test:8443/x"] is False
    assert by_url["https://base.test.evil.test/x"] is True
    assert by_url["https://other.test/x"] is True
    assert by_url["https://base.test/local"] is False


def test_page_metadata_matches_the_per_tag_reference():
    from lxml import html as lxml_html

    from crawl.adapters import extract_surface

    html = (
        "<html><head>"
        '<meta name="description" content=" first description ">'
        '<meta name="description" content="second">'
        '<meta name="keywords" content="">'
        '<meta name="keywords" content="later">'
        '<meta property="og:title" content="OG title">'
        '<meta name="author" property="og:url" content="both">'
        '<meta property="og:image">'
        '<meta property="og:image" content="https://x.test/late.png">'
        '<link rel="canonical" href=" https://x.test/c ">'
        "</head><body></body></html>"
    )
    document = lxml_html.fromstring(html)
    got = extract_surface._page_metadata(html, document=document)

    def first(path):
        values = document.xpath(path)
        return (values[0] or "").strip() if values else ""

    # Per-tag reference of the faithful-metadata contract: every named or
    # property meta carries its own key (blank values dropped), duplicates
    # join for the prose keys and array otherwise, og:/article: keys keep
    # their underscored names.
    seen: dict[str, list[str]] = {}
    for element in document.xpath(".//meta[@content][@name or @property]"):
        for attr in ("name", "property"):
            key = element.get(attr)
            if key:
                seen.setdefault(key, []).append(
                    (element.get("content") or "").strip()
                )
    meta: dict = {}
    for key, entries in seen.items():
        clean = [e for e in entries if e]
        if not clean:
            continue
        if key in ("description", "keywords"):
            value = " ".join(clean)[:400]
        elif len(clean) == 1:
            value = clean[0][:400]
        else:
            value = [e[:400] for e in clean]
        meta[key.replace(":", "_") if key.startswith(("og:", "article:"))
             else key] = value
    canonical = first('.//link[@rel="canonical"]/@href')
    if canonical:
        meta["canonical"] = canonical
    assert got == meta
    assert list(got.items()) == list(meta.items())


def test_page_metadata_uses_one_xpath_scan():
    from lxml import html as lxml_html

    from crawl.adapters import extract_surface

    html = (
        '<html><head><meta name="description" content="d">'
        '<meta property="og:image" content="/i.png">'
        '<link rel="canonical" href="/c"></head><body></body></html>'
    )
    document = lxml_html.fromstring(html)
    scans: list[str] = []

    class CountingDocument:
        def xpath(self, query):
            scans.append(query)
            return document.xpath(query)

    meta = extract_surface._page_metadata(html, document=CountingDocument())
    assert meta == {
        "description": "d", "og_image": "/i.png", "canonical": "/c",
    }
    assert len(scans) == 1


def test_surface_fields_resolves_each_raw_url_once(monkeypatch):
    from crawl.adapters import extract_surface

    calls: list[str] = []
    real = extract_surface._resolve_http

    def counting(raw, base, base_parts=None):
        calls.append(raw)
        return real(raw, base, base_parts)

    monkeypatch.setattr(extract_surface, "_resolve_http", counting)
    html = (
        '<html><head><meta property="og:image" content="/img/a.png"></head><body>'
        '<a href="/img/a.png">x</a><img src="/img/a.png" alt="A">'
        '<img src="/img/a.png" srcset="/img/a.png 1x"></body></html>'
    )
    fields = _surface_fields(html, "https://x.test/page")
    assert calls.count("/img/a.png") == 1
    assert fields["images"] == ["https://x.test/img/a.png"]


def test_resolve_http_simple_absolute_fast_path_matches_general_parser():
    from crawl.adapters.extract import _resolve_http

    base = "https://base.test/dir/page"
    assert _resolve_http("https://example.com/a?b=1", base) == "https://example.com/a?b=1"
    assert _resolve_http("http://example.com", base) == "http://example.com"
    assert _resolve_http("https://203.0.113.10/x", base) == "https://203.0.113.10/x"
    # Inputs outside the fast path stay on urlsplit/urljoin.
    assert _resolve_http("https://example.com:8443/x", base) == "https://example.com:8443/x"
    assert _resolve_http("https://user:pass@example.com/x", base) == "https://user:pass@example.com/x"
    assert _resolve_http("HTTPS://Example.com/x", base) == "https://Example.com/x"
    assert _resolve_http("http://[::1", base) == ""
    assert _resolve_http("http://", base) == ""
    assert _resolve_http("http:///path", base) == ""
