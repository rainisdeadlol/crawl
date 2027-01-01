"""Image-name surface and route-data append regression tests.

Covers the two general capabilities added to the extract port: image metadata
(alt text plus URL-slug names for img/source/preload) reaching both the
``images_meta`` field and the scored text surface, and the bounded rich-page
route-data append that surfaces deep hydration strings.
"""
from __future__ import annotations

import json
import os
import pathlib
import re

import pytest

from crawl.adapters.extract import TrafilaturaExtractPort, _image_slug

_CORPUS = pathlib.Path(os.environ.get("CRAWL_CORPUS_DIR") or "corpus-not-configured")
_HAS_CORPUS = (_CORPUS / "home03.html").is_file() and (_CORPUS / "home06.html").is_file()

PORT = TrafilaturaExtractPort()
URL = "https://site.test/catalog"

_PARAGRAPH = (
    "<p>Paragraph {i} carries ordinary words about crawling and extraction "
    "quality so the body reads like a real article here today.</p>"
)


def _article(extra_body: str = "", head: str = "") -> bytes:
    """A rich article (>=800 chars of prose) with optional extra markup."""
    body = "".join(_PARAGRAPH.format(i=i) for i in range(10))
    html = (
        f"<html><head><title>Fixture</title>{head}</head>"
        f"<body><article><h1>Fixture</h1>{body}{extra_body}</article></body></html>"
    )
    return html.encode()


def _image_names_segment(text: str) -> str:
    return text.split("Image names:")[-1]


def _route_data_segment(text: str) -> str:
    return text.split("[route data]")[-1]


# ------------------------------------------------------------------ alt text

def test_alt_text_becomes_a_named_image_entry():
    record = PORT.extract(
        _article('<img src="/logos/acme-corp.svg" alt="Acme Corp">'
                 '<img src="/logos/empty.svg" alt="">'),
        URL,
    )
    meta = record.fields["images_meta"]
    assert {"name": "Acme Corp",
            "src": "https://site.test/logos/acme-corp.svg",
            "source": "alt"} in meta
    assert all(m["name"] != "" for m in meta)
    assert all(m["source"] in ("alt", "url_slug") for m in meta)
    json.dumps(meta)


def test_alt_names_already_in_text_are_not_rewritten():
    record = PORT.extract(
        _article(
            '<p>We already mention Figma in the article prose here today.</p>'
            '<img src="/logos/figma.svg" alt="Figma">'
            '<img src="/logos/zebra-widgets.svg" alt="Zebra Widgets">'
        ),
        URL,
    )
    meta = record.fields["images_meta"]
    assert [m["name"] for m in meta] == ["Figma", "Zebra Widgets"]
    assert "Image names:" in record.text
    segment = _image_names_segment(record.text)
    assert "Zebra Widgets" in segment
    assert "Figma" not in segment
    assert record.text.lower().count("figma") == 1


def test_duplicate_alt_text_is_deduped():
    record = PORT.extract(
        _article('<img src="/a.svg" alt="Same Name">'
                 '<img src="/b.svg" alt="  same   name  ">'),
        URL,
    )
    assert [m["name"] for m in record.fields["images_meta"]].count("Same Name") == 1


# --------------------------------------------------------------- URL slugs

def test_url_slugs_name_img_srcset_and_preload():
    record = PORT.extract(
        _article(
            '<link rel="preload" as="image" href="/img/hero-banner.svg">'
            '<link rel="preload" as="image" '
            'imagesrcset="/img/dock-icons/chat-gpt@3x.png 1x, /x.png 2x">'
            '<img src="/logos/%66igma_wordmark.svg">'
            '<picture><source srcset="/photos/customer-story.jpg 1x, '
            '/photos/other.jpg 2x"></picture>'
            '<img src="https://cdn.test/assets/8c6cb40bbf2304f8486222d777314b83.png">'
            '<img src="/assets/logo.svg"><img src="/assets/icon.svg">',
        ),
        URL,
    )
    meta = record.fields["images_meta"]
    names = {m["name"]: m for m in meta}
    assert {"hero banner", "chat gpt", "figma wordmark", "customer story"} <= names.keys()
    for expected in ("hero banner", "chat gpt", "figma wordmark", "customer story"):
        assert names[expected]["source"] == "url_slug"
        assert names[expected]["src"].startswith("https://")
    # Hash-only and generic filenames never become names.
    assert "8c6cb40bbf2304f8486222d777314b83" not in names
    assert "logo" not in names and "icon" not in names
    # The preload URL is not folded into the legacy images field, which stays
    # the img/srcset URL list.
    assert "https://site.test/img/hero-banner.svg" not in record.fields["images"]
    assert "https://site.test/img/dock-icons/chat-gpt@3x.png" not in record.fields["images"]
    assert "https://site.test/photos/customer-story.jpg" in record.fields["images"]


def test_image_slug_rules():
    assert _image_slug("https://cdn.test/8c6cb40bbf2304f8486222d777314b83.svg", URL) == ""
    assert _image_slug("https://cdn.test/logo.svg", URL) == ""
    assert _image_slug("https://cdn.test/icon.svg", URL) == ""
    assert _image_slug("data:image/gif;base64,R0lGODlhAQABAAAAACw=", URL) == ""
    assert _image_slug("https://cdn.test/%66igma-logo.svg", URL) == "figma logo"
    assert _image_slug("https://cdn.test/customer-story.webp?w=32", URL) == "customer story"
    assert _image_slug("/relative/hero_image.png", URL) == "hero image"
    # No extension and no separator still reads as a name.
    assert _image_slug("https://cdn.test/acme", URL) == "acme"


def test_image_meta_is_capped_and_text_rendering_is_bounded():
    imgs = "".join(
        f'<img src="https://cdn.test/img-{i}.jpg" alt="Alt {i}">'
        for i in range(60)
    )
    record = PORT.extract(_article(imgs), URL)
    meta = record.fields["images_meta"]
    assert len([m for m in meta if m["source"] == "alt"]) == 40
    assert len(meta) <= 80
    assert "Image names:" in record.text
    assert len(_image_names_segment(record.text)) <= 600


def test_images_meta_present_on_unparseable_body():
    record = PORT.extract(b"<", URL)
    assert record.fields["images_meta"] == []


# ------------------------------------------------------- rich route-data append

def test_rich_route_data_appends_full_strings_not_char_soup():
    faq = "If you choose a 3-year Shopify Plus plan, we offer a discount and lower fees."
    record = PORT.extract(
        _article(f'<script>var data = {{"faq": {json.dumps(faq)}}}</script>'),
        URL,
    )
    assert "[route data]" in record.text
    assert "Shopify Plus plan" in record.text
    assert "S h o p i f y" not in record.text


def test_rich_route_data_append_is_labeled_and_bounded():
    strings = {
        f"deep hydration string number {i:03d} carries several extra words "
        f"describing the current page state and section"
        for i in range(150)
    }
    # Sets are unordered; rebuild as a list so the payload order is stable.
    payload = json.dumps({f"k{i}": s for i, s in enumerate(sorted(strings))})
    record = PORT.extract(
        _article(f"<script>var data = {payload}</script>"), URL
    )
    assert "[route data]" in record.text
    segment = _route_data_segment(record.text)
    assert len(segment.strip()) <= 12000
    assert "deep hydration string number 000" in segment
    # 150 strings exceed the 12000-char bound, so the tail is cut.
    assert "deep hydration string number 149" not in segment


def test_thin_page_route_data_still_replaces_text():
    # Thin shells take the replace path; the rich append label must not leak in.
    shell = (
        "<html><head><title>App</title></head><body><main>"
        "<h1>Home</h1><p>tiny shell with a few visible words here</p>"
        '<script>var data = {"q": "A long enough prose sentence with several '
        'real words for the route data replacement path here."}</script>'
        "</main></body></html>"
    )
    record = PORT.extract(shell.encode(), URL)
    assert "route data replacement path" in record.text
    assert "[route data]" not in record.text


# ------------------------------------------------------------- frozen corpus

@pytest.mark.skipif(not _HAS_CORPUS, reason="frozen corpus not present")
def test_home03_image_names_recover_figma_and_ramp():
    record = PORT.extract((_CORPUS / "home03.html").read_bytes(), URL)
    meta = record.fields["images_meta"]
    assert any(m["source"] == "alt" and m["name"] == "Figma" for m in meta)
    assert any(m["source"] == "alt" and m["name"] == "Ramp" for m in meta)
    joined = f"{record.title} {record.text} {record.markdown}".lower()
    assert re.search(r"\bfigma\b", joined), "home03 lost Figma"
    assert re.search(r"\bramp\b", joined), "home03 lost Ramp"


@pytest.mark.skipif(not _HAS_CORPUS, reason="frozen corpus not present")
def test_home06_deep_route_data_recovers_visible_words():
    record = PORT.extract((_CORPUS / "home06.html").read_bytes(), URL)
    assert "[route data]" in record.text
    # The Shopify Plus pricing island this used to pin is gone from the page
    # (re-captured 2026-12-10: zero occurrences of the old string in the raw
    # HTML, while the route-data section still extracts). So assert the
    # requirement, not a snapshot string: the mined island carries real page
    # words rather than placeholders or an empty block.
    mined = record.text.split("[route data]", 1)[1]
    words = re.findall(r"[A-Za-z]{4,}", mined)
    assert len(words) >= 20, "home06 route data came back empty"
    assert "shopify" in " ".join(words).lower(), "home06 route data lost the page's own words"
