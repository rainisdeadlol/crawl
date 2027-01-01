"""Deterministic fixture generator for the structure-quality suite (Stage 4.3).

Writes 5 seeded HTML pages with known structure (h1-h4 hierarchy, tables with
known row/col counts) plus 2 minimal DOCX packages (hand-written OOXML, no
deps) into this directory, and the sha256 manifest at
bench/comprehensive/fixtures/MANIFEST-structure.json.

Run: .venv/bin/python bench/comprehensive/fixtures/structure/make_fixtures.py --force
Re-running reproduces identical bytes (fixed seed, fixed zip timestamps).
"""

import hashlib
import io
import json
import random
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MANIFEST = HERE.parent / "MANIFEST-structure.json"
SEED = 7

WORDS = (
    "alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel",
    "india", "juliet", "kilo", "lima", "mike", "november", "oscar", "papa",
)

# Heading tree per fixture, in document order: list of (level, text). Fixed, known.
SPECS = {
    "fx-01_tables.html": {
        "headings": [(1, "Fixture One Overview"), (2, "Methods"), (3, "Details"),
                     (4, "Footnote"), (2, "Results")],
        "tables": [(3, 4), (2, 2)],
    },
    "fx-02_wide.html": {
        "headings": [(1, "Fixture Two Wide Table"), (2, "First Section"),
                     (2, "Second Section"), (3, "Last Section")],
        "tables": [(5, 3)],
    },
    "fx-03_nested.html": {
        "headings": [(1, "Fixture Three Nested"), (2, "Alpha"), (3, "Beta"),
                     (4, "Gamma"), (4, "Delta"), (3, "Epsilon"), (2, "Zeta")],
        "tables": [(4, 2)],
    },
    "fx-04_sections.html": {
        "headings": [(1, "Fixture Four Sections"), (2, "Part A"), (3, "A-1"),
                     (3, "A-2"), (2, "Part B"), (3, "B-1")],
        "tables": [(3, 3), (2, 2)],
    },
    "fx-05_table_only.html": {
        "headings": [(1, "Fixture Five Table Only")],
        "tables": [(6, 4)],
    },
}

DOCX_SPECS = {
    "docx-a.docx": [
        "Docx Alpha first paragraph.",
        "Docx Alpha second paragraph with more text.",
        "Docx Alpha third paragraph.",
    ],
    "docx-b.docx": [
        "Docx Beta one.",
        "Docx Beta two.",
        "Docx Beta three.",
        "Docx Beta four.",
        "Docx Beta five.",
        "Docx Beta six.",
    ],
}

DOCX_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    "</Types>"
)

DOCX_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/>'
    "</Relationships>"
)


def _filler(rng, count, base):
    return " ".join(rng.choice(WORDS) for _ in range(count)) + f" section {base}."


def build_html(spec, rng):
    lines = [
        f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>{spec["headings"][0][1]}</title></head>',
        "<body><header><nav><a href=\"/\">Home</a></nav></header><main>",
    ]
    facts = []
    for level, text in spec["headings"]:
        lines.append(f"<h{level}>{text}</h{level}>")
        facts.append(text)
        lines.append(f"<p>{_filler(rng, 24 + level * 7, text)}</p>")
    for t, (rows, cols) in enumerate(spec["tables"], start=1):
        lines.append("<table>")
        for r in range(rows):
            tag = "th" if r == 0 else "td"
            cells = "".join(
                f"<{tag}>t{t}-r{r}c{c}</{tag}>" for c in range(cols)
            )
            lines.append(f"<tr>{cells}</tr>")
        lines.append("</table>")
        facts.append(f"t{t}-r0c0")
    lines.append("</main><footer><p>Fixture footer.</p></footer></body></html>")
    return "\n".join(lines), facts


def build_docx(paragraphs):
    doc = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>']
    for p in paragraphs:
        doc.append(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>")
    doc.append("</w:body></w:document>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, stamp in (("[Content_Types].xml", (2020, 1, 1, 0, 0, 0)),
                            ("_rels/.rels", (2020, 1, 1, 0, 0, 0)),
                            ("word/document.xml", (2020, 1, 1, 0, 0, 0))):
            info = zipfile.ZipInfo(name, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, DOCX_CONTENT_TYPES if name == "[Content_Types].xml"
                       else DOCX_RELS if name == "_rels/.rels" else "\n".join(doc))
    return buf.getvalue()


def _verify(pairs):
    """Ensure re-generation would reproduce identical bytes before writing."""
    for name, data in pairs.items():
        path = HERE / name
        if path.exists() and path.read_bytes() != data:
            raise SystemExit(f"{name} differs from committed generator output; stale manifest?")


def main(argv):
    if "--force" not in argv:
        raise SystemExit("refusing to touch fixtures; pass --force to regenerate")
    pairs = {}
    manifest_files = {}
    for i, (name, spec) in enumerate(SPECS.items()):
        rng = random.Random(SEED + i)
        html, facts = build_html(spec, rng)
        data = html.encode()
        pairs[name] = data
        manifest_files[name] = {
            "kind": "html",
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
            "headings": [[lvl, txt] for lvl, txt in spec["headings"]],
            "tables": [[rows, cols] for rows, cols in spec["tables"]],
            "facts": facts,
        }
    for i, (name, paragraphs) in enumerate(DOCX_SPECS.items()):
        data = build_docx(paragraphs)
        pairs[name] = data
        manifest_files[name] = {
            "kind": "docx",
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
            "paragraphs": paragraphs,
            "facts": [p.split()[0] for p in paragraphs],
        }
    _verify(pairs)
    for name, data in pairs.items():
        (HERE / name).write_bytes(data)
    manifest = {
        "kind": "structure-fixtures",
        "seed": SEED,
        "generator": "bench/comprehensive/fixtures/structure/make_fixtures.py",
        "files": manifest_files,
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(f"wrote {len(pairs)} fixtures + {MANIFEST}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
