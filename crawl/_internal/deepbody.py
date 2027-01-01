"""Deep-body windows: recover h2/h3 and table-row prose trafilatura drops.

Twenty windows of 1000 chars is the 20KB total cap; the loop also tracks the
sum so separators cannot push the result past it.
"""
from __future__ import annotations

from typing import Any

from lxml import html as lxml_html

_MAX_WINDOWS = 20
_WINDOW_CHARS = 1000
_MAX_ADDED = 20_000
_TRUNCATION_FLOOR = 1000


def extend(text: str, html: str, document: Any = None) -> str:
    """Append windows around h2/h3 and table rows when text is truncated.

    Never raises: a body lxml cannot parse returns the input unchanged.
    ``document``: a pre-parsed tree whose text universe should be used
    (round 9's variant, measured a QUALITY win on WCXB dev: macro F1
    0.8202 -> 0.8205, 24 wins vs 2 losses - the raw universe's script text
    polluted the gate and windows). When None, html is parsed as before.
    """
    if not text:
        return text
    try:
        if document is None:
            document = lxml_html.fromstring(html)
        full = " ".join(document.text_content().split())
        if len(full) - len(text) < _TRUNCATION_FLOOR:
            return text
        windows: list[str] = []
        anchors: set[str] = set()
        existing = text
        added = 0
        for element in document.xpath("//h2|//h3|//tr"):
            if len(windows) >= _MAX_WINDOWS:
                break
            anchor = " ".join(element.text_content().split())
            if not anchor or anchor in existing or anchor in anchors:
                continue
            window = _window(element)
            if not window or window in existing:
                continue
            extra = len(window) + (1 if windows else 0)
            if added + extra > _MAX_ADDED:
                continue
            windows.append(window)
            anchors.add(anchor)
            added += extra
            existing += "\n" + window
        suffix = "\n".join(windows)
        return f"{text}\n{suffix}" if suffix else text
    except Exception:
        return text


def _window(element) -> str:
    """Element text plus its next two siblings, whitespace-normalized."""
    parts = [element.text_content()]
    sibling = element.getnext()
    for _ in range(2):
        if sibling is None:
            break
        parts.append(sibling.text_content())
        sibling = sibling.getnext()
    return " ".join(" ".join(parts).split())[:_WINDOW_CHARS]
