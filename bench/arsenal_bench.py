"""Arsenal bench (scratch): HTML parse / serialize / UTF-8 measurements for arsenal.md.

Fixture: bench.perf.LARGE (140,998 bytes, generated in-process; the 141KB fixture
cited in the task). Only read-only measurements; writes nothing but stdout JSON.

    .venv/bin/python bench/arsenal_bench.py
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bench.perf import LARGE  # noqa: E402

RECORD = {
    "title": "Harbor ledger — 2026 résumé — 报告",
    "text": (
        "The harbor crane lifted a copper kettle onto the shipping manifest "
        "table. Nine lanterns burned along the pier while the tide pulled at "
        "the moorings. Café naïve — «report» — path with \\backslash & <tag>.\n"
        "Overline <strong>inside</strong> the text needs escaping.</p>"
    ),
    "markdown": "## Harvest\n\n- item one\n- item two — *emphasis*",
    "tables": [
        {"name": "t1", "rows": [["a", "b"], ["1", "2"]]},
        {"name": "t2", "rows": [["x", "y"]]},
    ],
    "fields": {
        "authors": ["R. Gal", "A. Novak"],
        "meta": {"lang": "fr", "tags": ["news", "harbor"], "score": 0.925},
        "counts": [3, 4],
    },
    "blocks": [{"type": "paragraph", "text": "block one"}, {"type": "quote", "text": "block two"}],
    "unicode_pile": "éèêëüöäß中日韩😀🙂 — " * 40,
}


def bench_ms(fn, n=50, warmup=5):
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000)
    return {
        "median_ms": round(statistics.median(samples), 3),
        "p95_ms": round(sorted(samples)[int(len(samples) * 0.95) - 1], 3),
        "n": n,
    }


def parse_lxml_bytes():
    from lxml import html as lxml_html

    return lxml_html.fromstring(LARGE)


def parse_lxml_str():
    from lxml import html as lxml_html

    return lxml_html.fromstring(LARGE.decode("utf-8"))


def parse_lexbor():
    from selectolax.lexbor import LexborHTMLParser

    return LexborHTMLParser(LARGE)


def parse_html5p():
    try:
        import html5_parser
    except Exception as exc:  # noqa: BLE001 - record unavailability in the bench output
        raise RuntimeError(f"html5_parser import failed: {type(exc).__name__}: {exc}") from exc
    return html5_parser.parse(LARGE.decode("utf-8"), target="lxml")


def parse_htmlparser():
    from html.parser import HTMLParser

    p = HTMLParser()
    p.feed(LARGE.decode("utf-8"))
    p.close()
    return p


def strip_lolhtml():
    """Streaming rewrite (the in-tree discard-scan primitive), no DOM build."""
    import lolhtml

    sink = bytearray()
    rewriter = lolhtml.HTMLRewriter(sink.extend)
    rewriter.on(
        "script, style, noscript, svg",
        type("S", (), {"element": lambda self, e: e.remove()})(),
    )
    raw = LARGE
    for off in range(0, len(raw), 64 * 1024):
        rewriter.write(raw[off : off + 64 * 1024])
    rewriter.end()
    return bytes(sink)


def lolhtml_count_text():
    """Tokenizer-only discard scan: count visible text chars, zero DOM, zero writes."""
    import lolhtml

    counter_state = {"n": 0}

    def on_text(t):
        counter_state["n"] += len(t.text)

    class Counter:
        def text(self, t):
            on_text(t)

    rewriter = lolhtml.HTMLRewriter(lambda chunk: None)
    rewriter.on_document(Counter())
    raw = LARGE
    for off in range(0, len(raw), 64 * 1024):
        rewriter.write(raw[off : off + 64 * 1024])
    rewriter.end()
    return counter_state["n"]


def title_and_text_lxml(doc):
    el = doc.xpath("//title")
    title = el[0].text if el else ""
    body = doc.xpath("//body")
    text = body[0].text_content() if body else doc.text_content()
    return title, len(text)


def title_and_text_lexbor(tree):
    n = tree.css_first("title")
    title = n.text() if n else ""
    body = tree.css_first("body")
    text = body.text(deep=True) if body else ""
    return title, len(text)


def title_and_text_html5p(tree):
    titles = tree.xpath("//title")
    title = titles[0].text if titles else ""
    body = tree.xpath("//body")
    text = body[0].text_content() if body else ""
    return title, len(text)


def ser_json_default():
    return json.dumps(RECORD).encode()


def ser_json_ascii_false():
    return json.dumps(RECORD, ensure_ascii=False).encode()


def ser_json_compact():
    return json.dumps(RECORD, ensure_ascii=False, separators=(",", ":")).encode()


def ser_orjson():
    import orjson

    return orjson.dumps(RECORD)


def ser_msgspec():
    import msgspec

    return msgspec.json.encode(RECORD)


def utf8_decode():
    return LARGE.decode("utf-8")


def utf8_decode_replace():
    return LARGE.decode("utf-8", errors="replace")


def utf8_validate_only():
    """True strict-validation pass without allocating a str (socket.recv-style check)."""
    LARGE.decode("utf-8")


def main():
    out = {}

    html_str = LARGE.decode("utf-8")
    out["fixture"] = {"bytes": len(LARGE), "chars": len(html_str)}

    # --- parse speed ----------------------------------------------------
    out["parse"] = {}
    for name, fn in (
        ("lxml_bytes", parse_lxml_bytes),
        ("lxml_str", parse_lxml_str),
        ("lexbor", parse_lexbor),
        ("html5gum_html5p", parse_html5p),
        ("stdlib_htmlparser", parse_htmlparser),
        ("lolhtml_strip", strip_lolhtml),
        ("lolhtml_text_scan", lolhtml_count_text),
    ):
        try:
            out["parse"][name] = bench_ms(fn)
        except Exception as exc:  # noqa: BLE001 - record unavailability, not a failure
            out["parse"][name] = f"<{type(exc).__name__}>: {exc}"

    # --- parse + title/text side-scan (read-only path) -------------------
    def _scan(fn, fmt):
        doc = parse_html5p()
        return fmt(doc)

    out["side_scan"] = {}
    for name, parse, fmt in (
        ("lxml", parse_lxml_bytes, title_and_text_lxml),
        ("lexbor", parse_lexbor, title_and_text_lexbor),
        ("html5p", parse_html5p, title_and_text_html5p),
    ):
        try:
            doc = parse()
            out["side_scan"][name] = {
                "title_len_chars": len(fmt(doc)[0]),
                "body_chars": fmt(doc)[1],
                "time_ms": bench_ms(lambda parse=parse, fmt=fmt: fmt(parse())),
            }
        except Exception as exc:  # noqa: BLE001
            out["side_scan"][name] = f"<{type(exc).__name__}>: {exc}"

    # --- serialization ---------------------------------------------------
    out["serialize"] = {
        "json_default": bench_ms(ser_json_default),
        "json_ascii_false": bench_ms(ser_json_ascii_false),
        "json_compact": bench_ms(ser_json_compact),
        "orjson": bench_ms(ser_orjson),
        "msgspec": bench_ms(ser_msgspec),
        "bytes": {
            "json_default": len(ser_json_default()),
            "json_ascii_false": len(ser_json_ascii_false()),
            "json_compact": len(ser_json_compact()),
            "orjson": len(ser_orjson()),
            "msgspec": len(ser_msgspec()),
        },
        "escaped_seq_counts": {
            "json_default": {
                seq: ser_json_default().decode().count(seq)
                for seq in ("\\u003c", "\\u003e", "\\u0026", "\\u002f", "é")
            },
            "json_ascii_false": {
                seq: ser_json_ascii_false().decode().count(seq)
                for seq in ("\\u003c", "\\u003e", "\\u0026", "\\u002f", "é")
            },
            "orjson": {
                seq: ser_orjson().decode().count(seq)
                for seq in ("\\u003c", "\\u003e", "\\u0026", "\\u002f", "é")
            },
            "msgspec": {
                seq: ser_msgspec().decode().count(seq)
                for seq in ("\\u003c", "\\u003e", "\\u0026", "\\u002f", "é")
            },
        },
    }

    # edge-case bytes differences
    import msgspec as _msgspec
    import orjson as _orjson

    edge = {"nan": float("nan"), "inf": float("inf"), "slash": "a/b", "ctrl": "a\x00b"}
    edge_diff = {
        "json_default": json.dumps(edge),
        "json_ascii_false": json.dumps(edge, ensure_ascii=False),
        "orjson": None,
        "msgspec": None,
    }
    for name, fn in (("orjson", _orjson.dumps), ("msgspec", lambda r: _msgspec.json.encode(r))):
        try:
            edge_diff[name] = fn(edge)
        except Exception as exc:  # noqa: BLE001 - record the rejection, not a failure
            edge_diff[name] = f"<{type(exc).__name__}>"
    out["serialize"]["edge_cases"] = {
        k: v.decode() if isinstance(v, bytes) else str(v) for k, v in edge_diff.items()
    }

    # --- UTF-8 validation ------------------------------------------------
    out["utf8"] = {
        "decode_strict": bench_ms(utf8_decode),
        "decode_replace": bench_ms(utf8_decode_replace),
        "lxml_parse_bytes": bench_ms(parse_lxml_bytes),
        "lxml_parse_str": bench_ms(parse_lxml_str),
        "predecode_then_lxml": bench_ms(lambda: parse_lxml_str()),
    }

    # invalid byte pass-through: what does each consumer do?
    bad = b"<html><body><p>caf\xe9 bad \xff byte</p></body></html>"
    from lxml import html as lxml_html

    try:
        lxml_html.fromstring(bad).xpath("//p/text()")
        out["utf8"]["lxml_on_invalid"] = "parsed (libxml2 replaces/reports internally)"
    except Exception as exc:  # noqa: BLE001
        out["utf8"]["lxml_on_invalid"] = f"<{type(exc).__name__}>"
    try:
        bad.decode("utf-8")
        out["utf8"]["strict_decode_on_invalid"] = "ok"
    except UnicodeDecodeError as exc:
        out["utf8"]["strict_decode_on_invalid"] = f"UnicodeDecodeError at {exc.start}"

    # mmh3-style: exact MB/s figures for decode and parse

    out["mb_s"] = {
        "decode_strict_mb_s": round(len(LARGE) / (bench_ms(utf8_decode)["median_ms"] / 1000) / 1e6, 1),
        "lxml_parse_bytes_mb_s": round(len(LARGE) / (bench_ms(parse_lxml_bytes)["median_ms"] / 1000) / 1e6, 1),
        "lolhtml_text_scan_mb_s": round(len(LARGE) / (bench_ms(lolhtml_count_text)["median_ms"] / 1000) / 1e6, 1),
    }

    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
