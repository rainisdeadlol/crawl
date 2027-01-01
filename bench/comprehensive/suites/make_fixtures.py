"""make_fixtures: deterministic pathological fixture generator.

Same seed and code -> byte-identical fixtures (sha256-pinned in the MANIFEST).
Run: run_suite.py make_fixtures [--smoke]
--smoke skips the 50MB fixture (slow at smoke tier).
"""
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
FIX = HERE / "fixtures" / "pathological"

FILLER = ("<p>Filler paragraph with ordinary prose content used to pad the "
          "document body so parsers see a realistic volume of markup and "
          "text nodes. No planted tokens appear in this filler.</p>\n")


def _page(body: str) -> str:
    return f"<!doctype html><html><head><title>t</title></head><body>\n{body}</body></html>"


def _nested(depth: int, marker: str) -> str:
    inner = f"<p>{marker}</p>"
    for _ in range(depth):
        inner = f"<div>{inner}</div>"
    return _page(inner)


def build_all(smoke: bool = False) -> dict:
    specs = {
        "empty.html": b"",
        "tiny.html": _page("<p>PLANTED-tiny content</p>").encode(),
        "deep-nesting.html": _nested(10000, "PLANTED-deep").encode(),
        "malformed.html": _page(
            "<div><p>PLANTED-malformed text<div><span>unclosed<i>tags").encode(),
        "encoding-utf16.html": _page("<p>PLANTED-utf16 content</p>").encode("utf-16"),
        "encoding-latin1.html": _page(
            "<p>PLANTED-latin1 caf\u00e9 na\u00efve</p>").encode("latin-1"),
        "encoding-mislabeled.html": (
            '<!doctype html><html><head><meta charset="iso-8859-1"></head>'
            "<body><p>PLANTED-mislabeled \u00e9\u00e9</p></body></html>").encode("utf-8"),
        "script-only.html": b"<html><body><script>var x = 1;</script></body></html>",
        "many-links.html": _page(
            "<p>PLANTED-links</p>\n" +
            "".join(f'<a href="/p{i}">link {i}</a>\n' for i in range(10000))).encode(),
        "redirect-chain.json": json.dumps(
            {"hops": [f"https://redirect.test/hop/{i}" for i in range(100)]},
            indent=1).encode(),
    }
    if not smoke:
        body = _page("<p>PLANTED-50mb head</p>\n" + FILLER * 270000)
        specs["50mb.html"] = body.encode()
    FIX.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for name, data in specs.items():
        (FIX / name).write_bytes(data)
        manifest[name] = {"sha256": hashlib.sha256(data).hexdigest(),
                          "bytes": len(data),
                          "planted": marker_of(name)}
    out = HERE / "fixtures" / "MANIFEST-pathological.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=1))
    return manifest


_PLANTED = {
    "tiny.html": "PLANTED-tiny",
    "deep-nesting.html": "PLANTED-deep",
    "malformed.html": "PLANTED-malformed",
    "encoding-utf16.html": "PLANTED-utf16",
    "encoding-latin1.html": "PLANTED-latin1",
    "encoding-mislabeled.html": "PLANTED-mislabeled",
    "many-links.html": "PLANTED-links",
    "50mb.html": "PLANTED-50mb",
}


def marker_of(name: str):
    """Planted token to search for in extracted output; None = expect empty."""
    if name in ("empty.html", "script-only.html"):
        return None
    if name == "redirect-chain.json":
        return "https://redirect.test/hop/0"
    return _PLANTED[name]


def main(args):
    smoke = "--smoke" in args
    manifest = build_all(smoke)
    total = sum(m["bytes"] for m in manifest.values())
    print(f"make_fixtures: {len(manifest)} fixtures, {total} bytes -> {FIX}")
