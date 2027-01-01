"""ContentTree core: handlers, prune, and the listing slice behind its flag."""
import lxml.html

from crawl._internal import content_tree
from crawl._internal.content_tree import Block, TreeState, prune, repeated_items, walk
from crawl.adapters.extract import TrafilaturaExtractPort

CARD_TEXT = "A product card with a name and a short marketing sentence."


def listing_html(cards: int = 6) -> str:
    items = "".join(
        f'<div class="card"><h3>Item {i}</h3><p>{CARD_TEXT} Number {i}.</p></div>'
        for i in range(cards)
    )
    return f"<html><body><nav><a href='/'>home</a></nav><div class='grid'>{items}</div></body></html>"


def test_repeated_items_finds_card_grid():
    text = repeated_items(listing_html().encode())
    assert CARD_TEXT in text
    assert "Number 5" in text


def test_repeated_items_returns_empty_for_article():
    html = "<html><body><article><p>" + "Real article prose. " * 30 + "</p></article></body></html>"
    assert repeated_items(html.encode()) == ""


def test_dominance_gate_keeps_rails_out_of_prose_pages():
    cards = "".join(f'<div class="c"><p>{CARD_TEXT} {i}</p></div>' for i in range(6))
    page = ("<html><body><div>" + cards + "</div><article><p>"
            + "Long prose outside the grid. " * 60 + "</p></article></body></html>")
    assert repeated_items(page.encode()) == ""
    assert repeated_items(page.encode(), dominance=0.1) != ""


def test_prune_drops_nav():
    tree = lxml.html.fromstring(listing_html())
    prune(tree)
    assert not tree.xpath("//nav")


def test_walk_normalizes_blocks():
    tree = lxml.html.fromstring(
        "<div><h2>Heading text long enough</h2><p>" + "A paragraph. " * 5 + "</p>"
        "<table><tr><td>a</td><td>b</td></tr></table></div>"
    )
    blocks = walk(tree, TreeState())
    kinds = [b.kind for b in blocks]
    assert "h" in kinds and "p" in kinds and "table" in kinds
    assert blocks[0].level == 2
    assert isinstance(blocks[0], Block)


def test_markdown_renders_blocks():
    tree = content_tree.ContentTree(blocks=[Block("h", "Title", 2), Block("li", "one"), Block("p", "two")])
    md = tree.markdown()
    assert md.startswith("## Title")
    assert "- one" in md


def test_flag_off_never_runs_the_slice(monkeypatch):
    monkeypatch.delenv("CRAWL_TREE_EXTRACT", raising=False)
    monkeypatch.setattr("crawl.adapters.extract.repeated_items",
                        lambda body: (_ for _ in ()).throw(AssertionError("slice ran while off")))
    TrafilaturaExtractPort().extract(b"<html><body><p>hello world</p></body></html>", "https://example.com/")


def test_flag_on_uses_a_longer_slice(monkeypatch):
    monkeypatch.setenv("CRAWL_TREE_EXTRACT", "listing")
    sentinel = ("SLICE-SENTINEL " * 200).strip()
    monkeypatch.setattr("crawl.adapters.extract.repeated_items", lambda body: sentinel)
    rec = TrafilaturaExtractPort().extract(
        b"<html><body><p>short page</p></body></html>", "https://example.com/")
    assert sentinel in rec.text


def service_html(sections: int = 4) -> str:
    prose = "We handle this part of the work with a clear process and a real team behind it. "
    body = "".join(
        f"<section><h2>Part {i}</h2><p>Part {i}. {prose * 3}</p></section>"
        for i in range(sections)
    )
    return f"<html><body><main>{body}</main></body></html>"


def test_aggregate_sections_merges_service_page():
    text = content_tree.aggregate_sections(service_html().encode())
    assert "part 3" in text.lower()


def test_aggregate_sections_skips_single_section():
    html = "<html><body><article><p>" + "One long prose block. " * 40 + "</p></article></body></html>"
    assert content_tree.aggregate_sections(html.encode()) == ""


def test_service_flag_uses_section_slice(monkeypatch):
    monkeypatch.setenv("CRAWL_TREE_EXTRACT", "service")
    sentinel = ("SERVICE-SLICE " * 200).strip()
    monkeypatch.setattr("crawl.adapters.extract.aggregate_sections", lambda body: sentinel)
    rec = TrafilaturaExtractPort().extract(
        b"<html><body><p>short page</p></body></html>", "https://example.com/")
    assert sentinel in rec.text
