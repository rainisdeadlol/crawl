#!/usr/bin/env python3
"""Validate crawl CLI JSONL output.

Usage: python scripts/validate_results.py [results.jsonl ...]

With no path, reads stdin. Exit 0 only when every row is a successful crawl
result with extracted content. Exit 1 for failures and malformed rows.
"""
from __future__ import annotations

import json
import sys
from typing import Any

REQUIRED = {"url", "status", "fields", "errors"}
CONTENT_KEYS = ("text", "markdown", "structured_data", "tables")


def has_content(fields: Any) -> bool:
    if not isinstance(fields, dict):
        return False
    for key in CONTENT_KEYS:
        value = fields.get(key)
        if isinstance(value, str) and value.strip():
            return True
        if isinstance(value, (list, dict)) and value:
            return True
    return False


def check(line: str, where: str) -> str | None:
    try:
        row = json.loads(line)
    except json.JSONDecodeError as exc:
        return f"{where}: invalid JSON: {exc.msg}"
    if not isinstance(row, dict):
        return f"{where}: row is not an object"
    missing = sorted(REQUIRED - row.keys())
    if missing:
        return f"{where}: missing keys: {', '.join(missing)}"
    if row["status"] != "ok":
        return f"{where}: status is {row['status']!r}, expected 'ok'"
    if row["errors"]:
        return f"{where}: errors present: {row['errors']}"
    if not has_content(row["fields"]):
        return f"{where}: no extracted content"
    return None


def main(argv: list[str]) -> int:
    paths = argv[1:]
    failures: list[str] = []
    count = 0
    if paths:
        for path in paths:
            try:
                with open(path, encoding="utf-8") as handle:
                    lines = list(handle)
            except OSError as exc:
                print(f"FAIL {path}: {exc}")
                return 1
            for number, line in enumerate(lines, 1):
                if not line.strip():
                    continue
                count += 1
                error = check(line, f"{path}:{number}")
                if error:
                    failures.append(error)
    else:
        for number, line in enumerate(sys.stdin, 1):
            if not line.strip():
                continue
            count += 1
            error = check(line, f"stdin:{number}")
            if error:
                failures.append(error)

    if not count:
        print("FAIL: no result rows")
        return 1
    for failure in failures:
        print(f"FAIL {failure}")
    if failures:
        print(f"{len(failures)} of {count} rows failed")
        return 1
    print(f"OK: {count} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
