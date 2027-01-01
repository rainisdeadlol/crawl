"""Summarize one TRACE run file: success rate, failure classes, flips."""
import json
import re
import sys
from collections import Counter


def load(path):
    return {row["url"]: row for row in map(json.loads, open(path))}


def classify(row):
    if row.get("status") == "ok":
        return "ok"
    err = (row.get("errors") or ["<none>"])[0]
    if err.startswith("HTTP "):
        return f"HTTP {err.split()[1]}"
    return re.sub(r"\d+", "N", re.sub(r"https?://\S+", "", err)).strip()[:40]


def main(argv):
    run = load(argv[0])
    ok = sum(1 for row in run.values() if row.get("status") == "ok")
    print(f"{argv[0]}: {ok}/{len(run)} = {100 * ok / len(run):.2f}%")
    failed = [row for row in run.values() if row.get("status") != "ok"]
    for name, n in Counter(classify(row) for row in failed).most_common():
        print(f"  {n:4d}  {name}")
    if len(argv) > 1:
        other = load(argv[1])
        gained = [u for u in run if run[u].get("status") == "ok" and other.get(u, {}).get("status") != "ok"]
        lost = [u for u in run if run[u].get("status") != "ok" and other.get(u, {}).get("status") == "ok"]
        print(f"vs {argv[1]}: gained={len(gained)} lost={len(lost)}")


if __name__ == "__main__":
    main(sys.argv[1:])
