from __future__ import annotations

import json
from pathlib import Path


def _last_line(path: Path) -> str | None:
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if line.strip():
            return line.strip()
    return None


def is_done(run_dir: Path) -> bool:
    target_line = _last_line(run_dir / "TARGET")
    if target_line is None or not target_line.isdigit():
        return False
    target = int(target_line)
    if target < 1:
        return False
    resume = _last_line(run_dir / "RESUME")
    if resume is None:
        return False
    resume_parts = resume.split()
    if len(resume_parts) < 2 or not resume_parts[0] or not resume_parts[1]:
        return False
    run_id, pointer = resume_parts[0], resume_parts[1]
    if not pointer:
        return False
    exit_line = _last_line(run_dir / "EXIT")
    if exit_line is None:
        return False
    exit_parts = exit_line.split()
    if len(exit_parts) != 2 or exit_parts[0] != run_id:
        return False
    if not exit_parts[1].isdigit() or int(exit_parts[1]) != 0:
        return False
    results_path = run_dir / "results.jsonl"
    try:
        lines = results_path.read_text().splitlines()
    except OSError:
        return False
    count = 0
    seen: set[str] = set()
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            return False
        if not isinstance(row, dict):
            return False
        request_id = row.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            return False
        if row.get("run_id") != run_id:
            return False
        if request_id in seen:
            return False
        seen.add(request_id)
        count += 1
    return count >= target
