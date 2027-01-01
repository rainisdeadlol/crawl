"""The catalog-lane strip keeps its exact structural contract, cheaply.

The reference algorithm (one XPath per ancestor per checkbox, a list
membership in the ancestor dedupe) is kept here as the oracle: the shipped
implementation must produce the same bytes for the same structural rules.
"""

from __future__ import annotations

from lxml import html as lxml_html

import crawl.adapters.extract_chrome as chrome


def _reference_strip(html: str) -> str:
    try:
        document = lxml_html.fromstring(html)
    except (ValueError, TypeError):
        return html
    try:
        doomed = chrome._chrome_elements(document)
        doomed.extend(document.xpath("//select"))
        for control in document.xpath("//input[@type='checkbox' or @type='radio']"):
            parent = control.getparent()
            while (
                parent is not None
                and isinstance(getattr(parent, "tag", None), str)
                and parent.tag not in ("body", "html")
            ):
                if len(parent.xpath(".//input[@type='checkbox' or @type='radio']")) >= 5:
                    doomed.append(parent)
                    break
                parent = parent.getparent()
    except Exception:
        return html
    drop = []
    for node in doomed:
        if any(ancestor in doomed for ancestor in node.iterancestors()):
            continue
        if node not in drop:
            drop.append(node)
    for node in drop:
        try:
            node.drop_tree()
        except Exception:
            continue
    return str(lxml_html.tostring(document, encoding="unicode", method="html"))


def _facet_page() -> str:
    inner = "".join(
        f'<label><input type="checkbox"> inner {i}</label>' for i in range(6)
    )
    outer = "".join(
        f'<label><input type="checkbox"> outer {i}</label>' for i in range(8)
    )
    small = "".join(
        f'<label><input type="radio" name="s"> small {i}</label>' for i in range(4)
    )
    pager = "".join(f'<a href="/p/{i}">{i}</a>' for i in range(1, 6))
    return (
        "<html><head><title>Facets</title></head><body>"
        f"<nav><a href='/'>Home</a><a href='/c'>Catalog</a></nav>"
        f"<div role='search'><form action='/s'><input type='search' name='q'>"
        f"<select><option>Sort</option></select></form></div>"
        f"<main><div class='facets'>{outer}<div class='nested'>{inner}</div></div>"
        f"<ul class='pagination'>{pager}</ul>"
        "<article><p>The product description keeps its own prose and must stay.</p>"
        "</article></main>"
        f"<div class='small'>{small}</div>"
        "<footer><a href='/legal'>Legal</a></footer>"
        "</body></html>"
    )


def test_strip_catalog_boilerplate_matches_the_reference_algorithm() -> None:
    html = _facet_page()
    assert chrome._strip_catalog_boilerplate(html) == _reference_strip(html)


def test_strip_removes_nested_facets_and_keeps_small_groups() -> None:
    out = chrome._strip_catalog_boilerplate(_facet_page())
    assert "outer 0" not in out
    assert "inner 0" not in out
    assert "small 0" in out, "fewer than five controls is content"
    assert "The product description" in out
    assert "Home" not in out and "Legal" not in out
    assert "Sort" not in out


def test_facet_containers_picks_the_nearest_qualifying_ancestor() -> None:
    document = lxml_html.fromstring(_facet_page())
    containers = chrome._facet_containers(document)
    classes = {el.get("class") for el in containers}
    assert "nested" in classes, "the 6-checkbox inner group is its own container"
    assert "facets" in classes, "the outer group also holds >=5 controls"
    assert "small" not in classes, "a 4-control group is not a facet rail"


def test_chrome_elements_matches_the_xpath_definition() -> None:
    document = lxml_html.fromstring(_facet_page())
    got = chrome._chrome_elements(document)
    expected = list(document.xpath(chrome._CHROME_XPATH))
    for element in document.xpath("//ol | //ul"):
        if chrome._is_rail(element) or chrome._is_pager_list(element):
            expected.append(element)
    for form in document.xpath("//form"):
        text = " ".join(form.text_content().split())
        if len(text) < 400 and form.xpath(chrome._FORM_CONTROLS_XPATH):
            expected.append(form)
    assert got == expected
