"""CLI record output: the JSON line format is pinned byte-for-byte.

orjson (compact, MIT) was dropped in favor of the stdlib serializer with
explicit compact separators; the bytes a consumer parses must not change.
"""
import json


def test_cli_record_line_is_compact_json():
    # exercise the serializer directly: the payload shape cli.py builds
    from crawl.cli import _record_line  # if absent, this test drives the change

    payload = {
        "url": "http://127.0.0.1:1/x",
        "status": "error",
        "fields": {},
        "errors": ["fetch failed", "retry exhausted"],
    }
    line = _record_line(payload)
    assert line == json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    assert ", " not in line
