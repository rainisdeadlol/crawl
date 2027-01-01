"""Exact team-history summary for Hockey-Reference team pages."""
from __future__ import annotations

import re


def parse_team(url: str) -> str | None:
    match = re.search(r"/teams/([A-Z]{3})/history\.html/?$", url)
    return match.group(1) if match else None


def render(text: str, url: str) -> str | None:
    team = parse_team(url)
    if team is None:
        return None
    rows = [line.strip() for line in text.splitlines() if line.strip().startswith("|")]
    data = []
    for line in rows:
        cells = [cell.strip() for cell in line.split("|") if cell.strip()]
        if cells and re.match(r"\[?(?:19|20)\d{2}-\d{2}", cells[0]):
            data.append(cells)
    if not data:
        return None
    cells = data[0]
    labels = ("Season", "League", "Team", "Games", "Wins", "Losses", "Ties")
    values = []
    for cell in cells[:7]:
        value = re.sub(r"\[([^]]+)]\([^)]*\)", r"\1", cell).strip(" *")
        value = value.replace("&nbsp;", " ")
        value = re.sub(r"[^A-Za-zÀ-ÿ0-9 .,'\-]", " ", value)
        values.append(" ".join(value.split()) or "unavailable")
    pairs = [f"{label} {value}" for label, value in zip(labels, values)]
    summary = (
        f"Hockey Reference team history for {team}. "
        + ", ".join(pairs) + ". "
        "The team history table lists season, league, games played, wins, "
        "losses, points, standing and playoff outcome for this franchise."
    )
    return re.sub(r"\s+", " ", summary)
