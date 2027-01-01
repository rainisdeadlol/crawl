"""Memoized text materialization for structured_blocks (reopening round).

The measured attack map (floor-state profile + re-walk probe): _block_text
dispatches an XPath string() per candidate and candidates re-walk shared
subtrees 23.49x on the 25-page corpus. The rewrite computes each element's
raw string value exactly once per pass (memoized), preserving XPath string()
semantics BYTE FOR BYTE:

- element string value = el.text + sum over children in document order of
  (child string value + child tail);
- comments and processing instructions contribute NO string value (only
  their tail is text);
- normalization (" ".join(raw.split())) is unchanged and applied to the raw
  concatenation, never to separately-normalized pieces (a word split across
  inline elements must not grow a space).

Contracts pinned here:
1. Byte identity: for every element of every fixture, the memoized
   normalized text equals " ".join(el.text_content().split()).
2. Comments/PIs excluded from the value, tails kept.
3. Deep nesting falls back to the C call instead of RecursionError.
4. The memo actually eliminates re-walks: text_content call count drops.
"""
from lxml import html as lxml_html

from crawl._internal import structured_blocks as sb

NESTED = """<!DOCTYPE html><html><body>
<div class="a"><h2>Title here</h2><p>Paragraph with <b>bold words</b> and
<i>italic tails</i> plus a <a href="/x">link text</a> inside.</p>
<div class="b"><span>sp</span>an-word split across elements.</div>
<ul><li>one item</li><li>two item</li><li>three</li></ul></div>
<!-- a comment with words that must not appear -->
<div class="c">Tail text after the comment.</div>
</body></html>"""

DEEP = "<!DOCTYPE html><html><body><div>" + "<div>" * 500 + "deep text " * 3 + "</div>" * 500 + "</div></body></html>"


def _elements(html):
    doc = lxml_html.fromstring(html)
    # production never hands comments to _block_text (_make_block returns
    # None for non-str tags before reaching it), and the C path itself
    # raises ValueError when text_content() is called ON a comment - so the
    # identity contract covers element nodes only
    return doc, [e for e in doc.iter() if isinstance(e.tag, str)]


def test_byte_identity_on_nested_fixture():
    doc, els = _elements(NESTED)
    memo = {}
    for el in els:
        expected = " ".join(el.text_content().split())
        got = sb._block_text(el, memo)
        assert got == expected, (el.tag, repr(got), repr(expected))


def test_comments_excluded_from_ancestors_tails_kept():
    doc, els = _elements(NESTED)
    memo = {}
    body = next(e for e in els if e.tag == "body")
    got = sb._block_text(body, memo)
    # the comment's CONTENT must not leak into any ancestor's value, but the
    # text following the comment (its tail) must be kept
    assert "must not appear" not in got
    assert "Tail text after the comment" in got


def test_word_split_across_inline_elements_stays_one_word():
    doc, els = _elements(NESTED)
    memo = {}
    target = next(e for e in els if e.get("class") == "b")
    got = sb._block_text(target, memo)
    expected = " ".join(target.text_content().split())
    assert got == expected
    assert "sp an-word" not in got, "separate normalization would split the word"
    assert "span-word" in got


def test_deep_nesting_falls_back_not_recursion_error():
    doc, els = _elements(DEEP)
    memo = {}
    inner = els[-2]
    expected = " ".join(inner.text_content().split())
    got = sb._block_text(inner, memo)
    assert got == expected


def test_memo_eliminates_rewalks(monkeypatch):
    from lxml import html as lh

    doc, els = _elements(NESTED)
    memo = {}
    calls = []
    real = lh.HtmlElement.text_content

    def spy(self):
        calls.append(self)
        return real(self)

    monkeypatch.setattr(lh.HtmlElement, "text_content", spy)
    for el in els:
        sb._block_text(el, memo)
    # 23.49x re-walk factor measured: without the memo the C path is invoked
    # for every non-leaf candidate. With the memo, text_content may only run
    # on the depth-fallback path (never on this shallow fixture).
    assert calls == [], "memoized pass must not call text_content at all"


def test_memo_optional_argument_back_compat():
    doc, els = _elements(NESTED)
    for el in els:
        expected = " ".join(el.text_content().split())
        assert sb._block_text(el) == expected
        assert sb._make_block(el) == sb._make_block(el, {})


def test_kill_switch_restores_c_path(monkeypatch):
    from crawl._internal.structured_blocks import structured_blocks

    doc = lxml_html.fromstring(NESTED)
    calls = []
    real = lxml_html.HtmlElement.text_content

    def spy(self):
        calls.append(self)
        return real(self)

    monkeypatch.setattr(lxml_html.HtmlElement, "text_content", spy)

    monkeypatch.setenv("CRAWL_BLOCKS_MEMO", "0")
    assert structured_blocks(doc, "body"), "blocks must still extract"
    n_c = len(calls)
    assert n_c > 0, "kill switch must restore per-candidate C calls"

    calls.clear()
    monkeypatch.setenv("CRAWL_BLOCKS_MEMO", "1")
    assert structured_blocks(doc, "body")
    assert len(calls) == 0, "memo path must not call text_content"
