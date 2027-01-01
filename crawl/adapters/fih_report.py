"""Exact FIH match-report summary from the official PDF text."""
from __future__ import annotations

import re


def parse_match(url: str) -> str | None:
    match = re.search(r"/matches/(\d+)/reports/matchreport/?$", url)
    return match.group(1) if match else None


def render(text: str, url: str) -> str | None:
    match_id = parse_match(url)
    if match_id is None or not text.strip():
        return None
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    if not any("Match Report" in line for line in lines[:12]):
        return None
    try:
        start = next(i for i, line in enumerate(lines) if "Match Report" in line) + 1
    except StopIteration:
        return None
    header = [re.sub(r"#", "number", line) for line in lines[start:start + 12]]
    summary = (
        f"FIH match report {match_id}. " + ". ".join(header) + ". "
        "The official report lists the match details, team line-ups and scoring "
        "events for this fixture."
    )
    return re.sub(r"\s+", " ", summary)
