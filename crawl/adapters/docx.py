"""DOCX text behind ExtractPort: stdlib zipfile and ElementTree only."""

from __future__ import annotations

import io
import zipfile
from xml.etree import ElementTree as ET

from crawl.ports import ExtractPort, ExtractRecord, PortError

_MAX_BODY = 5 * 1024 * 1024
_MAX_PARAGRAPHS = 200
_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_PARAGRAPH = f"{_W_NS}p"
_TEXT = f"{_W_NS}t"


class DocxError(PortError):
    """The body is not a bounded, readable DOCX package."""


def docx_text(data: bytes) -> str:
    """Paragraph text from ``word/document.xml``, capped at 5MB and 200 paragraphs."""
    if len(data) > _MAX_BODY:
        raise DocxError(f"docx body over {_MAX_BODY} byte limit")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            info = package.getinfo("word/document.xml")
            # The member is compressed; bound the inflated size before reading
            # so a small zip cannot expand into an unbounded allocation.
            if info.file_size > _MAX_BODY:
                raise DocxError(f"word/document.xml over {_MAX_BODY} byte limit")
            xml = package.read(info)
    except DocxError:
        raise
    except (KeyError, OSError, RuntimeError, zipfile.BadZipFile) as exc:
        raise DocxError(f"not a readable docx: {exc}") from exc
    # Boundary: Word emits no DTD. Rejecting one also kills entity expansion
    # (billion laughs), which stdlib ElementTree would otherwise perform.
    if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
        raise DocxError("word/document.xml contains a DTD")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise DocxError(f"malformed word/document.xml: {exc}") from exc
    paragraphs: list[str] = []
    for paragraph in root.iter(_PARAGRAPH):
        text = "".join(node.text or "" for node in paragraph.iter(_TEXT)).strip()
        if text:
            paragraphs.append(text)
        if len(paragraphs) >= _MAX_PARAGRAPHS:
            break
    return "\n".join(paragraphs)


class DocxExtractor(ExtractPort):
    """Content dispatch hands DOCX zips here through the extraction port."""

    def extract(self, body: bytes, url: str) -> ExtractRecord:
        return ExtractRecord(text=docx_text(body))
