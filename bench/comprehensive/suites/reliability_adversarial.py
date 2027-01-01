"""reliability_adversarial: extraction robustness over pathological fixtures.

Each fixture is extracted in a SUBPROCESS (timeout 30s) and classified:
ok / clean-error / hang-timeout / garbage-output. --smoke caps the 50MB
fixture extraction time budget at 15s instead of 30s.
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness

from suites.make_fixtures import FIX, build_all, marker_of

EXTRACT_SCRIPT = """
import json, sys
from crawl.adapters.extract import TrafilaturaExtractPort
body = open(sys.argv[1], "rb").read()
rec = TrafilaturaExtractPort().extract(body, "https://adversarial.test/" + sys.argv[2])
print(json.dumps({"title": rec.title or "", "text": rec.text or "",
                  "markdown": rec.markdown or ""}))
"""


def classify(rc: int, timed_out: bool, output: str, marker) -> str:
    if timed_out:
        return "hang-timeout"
    if rc != 0:
        return "clean-error"
    if marker is None:
        return "ok" if not output.strip() else "garbage-output"
    return "ok" if marker in output else "garbage-output"


def run_one(path: Path, name: str, timeout_s: float) -> dict:
    t = time.perf_counter()
    timed_out = False
    try:
        proc = subprocess.run(
            [sys.executable, "-c", EXTRACT_SCRIPT, str(path), name],
            capture_output=True, text=True, timeout=timeout_s)
        rc = proc.returncode
        try:
            rec = json.loads(proc.stdout)
            out = rec.get("text", "") + "\n" + rec.get("markdown", "") + "\n" + rec.get("title", "")
        except json.JSONDecodeError:
            out = proc.stdout
    except subprocess.TimeoutExpired:
        timed_out, rc, out = True, 1, ""
    ms = (time.perf_counter() - t) * 1000
    marker = marker_of(name)
    return {"fixture": name, "outcome": classify(rc, timed_out, out, marker),
            "ms": round(ms, 1), "timeout_s": timeout_s,
            "planted": marker}


def main(args):
    smoke = "--smoke" in args
    manifest = build_all(smoke=smoke)
    rows = []
    for name, meta in manifest.items():
        if name == "redirect-chain.json":
            rows.append({"fixture": name, "outcome": "not-extractable-offline",
                         "planted": meta["planted"]})
            continue
        budget = 15.0 if smoke else 30.0
        rows.append(run_one(FIX / name, name, budget))
    summary = {}
    for r in rows:
        summary[r["outcome"]] = summary.get(r["outcome"], 0) + 1
    harness.record("reliability_adversarial", rows,
                   {"summary": summary, "smoke": smoke})
    print(f"reliability_adversarial outcomes: {summary}")


if __name__ == "__main__":
    main(sys.argv[1:])
