import json
import re
import sys
from datetime import datetime
from pathlib import Path

REQUIRED = ("commit_sha", "load_state", "egress", "fixture_manifest_sha256")
LOAD_STATES = {"quiet", "loaded"}
EXECUTION_MODES = {"cold_process", "warm_process"}
COUNT_FIELDS = ("sample_count", "success_count", "failure_count")
_COMMIT_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", re.IGNORECASE)
_FIXTURE_SHA_RE = re.compile(r"[0-9a-f]{64}", re.IGNORECASE)
_PYTHON_RE = re.compile(r"\d+\.\d+\.\d+")
_UNKNOWN = {"unknown", "n/a", "none", "null"}


def _is_unknown(value: object) -> bool:
    return isinstance(value, str) and value.strip().casefold() in _UNKNOWN


def validate_row(row: dict) -> bool:
    if not isinstance(row, dict):
        raise ValueError("result row must be a JSON object")
    for key in REQUIRED:
        if key not in row or row[key] in (None, "") or _is_unknown(row[key]):
            raise ValueError(f"missing or UNKNOWN: {key}")
    commit = row["commit_sha"]
    if not isinstance(commit, str) or not _COMMIT_RE.fullmatch(commit):
        raise ValueError("commit_sha must be 40 or 64 hex characters")
    if row["load_state"] not in LOAD_STATES:
        raise ValueError(f"load_state must be one of {sorted(LOAD_STATES)}")
    egress = row["egress"]
    if not isinstance(egress, str) or not egress.strip():
        raise ValueError("egress must be a non-empty string")
    fixture_sha = row["fixture_manifest_sha256"]
    if not isinstance(fixture_sha, str) or not _FIXTURE_SHA_RE.fullmatch(
        fixture_sha
    ):
        raise ValueError("fixture_manifest_sha256 must be 64 hex characters")
    if "python" in row and (
        not isinstance(row["python"], str)
        or not _PYTHON_RE.fullmatch(row["python"])
    ):
        raise ValueError("python must be a major.minor.patch version")
    if "execution_mode" in row and row["execution_mode"] not in EXECUTION_MODES:
        raise ValueError(
            f"execution_mode must be one of {sorted(EXECUTION_MODES)}"
        )
    counts: dict[str, int] = {}
    for key in COUNT_FIELDS:
        if key not in row:
            continue
        value = row[key]
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError(f"{key} must be a non-negative integer")
        counts[key] = value
    if counts.get("sample_count", 0) < 1 and "sample_count" in counts:
        raise ValueError("sample_count must be at least 1")
    if {"success_count", "failure_count"} <= counts.keys():
        total = counts["success_count"] + counts["failure_count"]
        if counts.get("sample_count") != total:
            raise ValueError("sample_count must equal success_count + failure_count")
    if "timestamp" in row:
        if not isinstance(row["timestamp"], str):
            raise ValueError("timestamp must be an ISO 8601 string")
        try:
            datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("timestamp must be an ISO 8601 string") from exc
    return True


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] != "check":
        print("usage: python -m bench.provenance check <results-dir>")
        return 2
    root = Path(argv[2])
    paths = sorted((*root.glob("**/*.json"), *root.glob("**/*.jsonl")))
    if not paths:
        print(f"BENCH CHECK FAIL: no json/jsonl under {root}")
        return 1
    count = 0
    for path in paths:
        lines = path.read_text().splitlines() if path.suffix == ".jsonl" else [path.read_text()]
        for line in lines:
            if not line.strip():
                continue
            try:
                validate_row(json.loads(line))
            except (ValueError, OSError) as exc:
                print(f"BENCH CHECK FAIL: {path}: {exc}")
                return 1
            count += 1
    print(f"BENCH CHECK OK: {count} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
