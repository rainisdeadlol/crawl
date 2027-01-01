"""Thin dispatcher: run_suite.py <suite> [args...] | --list.

A suite is a module in bench/comprehensive/suites/<suite>.py exposing
main(args). Failures are written to RAW/<suite>/ERROR-<ts>.txt, never skipped.
"""
import importlib
import sys
import traceback
from datetime import UTC, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = HERE / "RAW"
SUITES = HERE / "suites"


def list_suites() -> list[str]:
    if not SUITES.is_dir():
        return []
    return sorted(p.stem for p in SUITES.glob("*.py") if p.name != "__init__.py")


def main(argv: list[str]) -> int:
    if argv == ["--list"]:
        for name in list_suites():
            print(name)
        return 0
    if not argv or argv[0] in ("-h", "--help"):
        print(f"usage: {Path(sys.argv[0]).name} <suite> [args...] | --list")
        return 0
    suite = argv[0]
    try:
        module = importlib.import_module(f"suites.{suite}")
        module.main(argv[1:])
        return 0
    except Exception:
        out_dir = RAW / suite
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"ERROR-{datetime.now(UTC):%Y%m%d-%H%M%S}.txt"
        out.write_text(traceback.format_exc())
        print(f"SUITE {suite} FAILED -> {out}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
