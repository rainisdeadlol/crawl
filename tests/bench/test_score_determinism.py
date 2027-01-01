import hashlib
import json
import random
import subprocess
import sys
from pathlib import Path

from bench.score import FIXTURES, SCORED_FIELDS, main, render

ROOT = Path(__file__).resolve().parents[2]


def sample_input():
    rows = []
    for index, fixture in enumerate(FIXTURES):
        fields = {}
        for field in SCORED_FIELDS:
            filled = (index + len(field)) % 3 != 0
            fields[field] = f"{field}-{index}" if filled else ""
        rows.append({"fixture": fixture, "fields": fields})
    return {"rows": rows}


def write_input(path, payload):
    path.write_text(json.dumps(payload))
    return path


def run_cli(path):
    done = subprocess.run(
        [sys.executable, "-m", "bench.score", str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return done


def test_manifest_covers_the_v1_battery():
    assert len(FIXTURES) == 22
    assert len(SCORED_FIELDS) == 14


def test_two_render_calls_are_byte_identical():
    payload = sample_input()
    first = render(payload)
    second = render(payload)
    assert hashlib.sha256(first.encode()).hexdigest() == hashlib.sha256(
        second.encode()
    ).hexdigest()
    assert first == second


def test_two_cli_runs_have_identical_stdout_sha(tmp_path):
    path = write_input(tmp_path / "result.json", sample_input())
    first = run_cli(path)
    second = run_cli(path)
    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    sha_first = hashlib.sha256(first.stdout.encode()).hexdigest()
    sha_second = hashlib.sha256(second.stdout.encode()).hexdigest()
    assert sha_first == sha_second


def test_input_order_does_not_change_stdout(tmp_path):
    payload = sample_input()
    shuffled = json.loads(json.dumps(payload))
    random.Random(7).shuffle(shuffled["rows"])
    for row in shuffled["rows"]:
        items = list(row["fields"].items())
        random.Random(11).shuffle(items)
        row["fields"] = dict(items)
    path_a = write_input(tmp_path / "a.json", payload)
    path_b = write_input(tmp_path / "b.json", shuffled)
    first = run_cli(path_a)
    second = run_cli(path_b)
    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert first.stdout == second.stdout


def test_output_lists_fixtures_sorted():
    lines = [line for line in render(sample_input()).splitlines() if line]
    names = [line.split()[0] for line in lines[1:-1]]
    assert names == sorted(names)


def test_missing_fixture_fails(tmp_path, capsys):
    payload = sample_input()
    payload["rows"].pop()
    path = write_input(tmp_path / "result.json", payload)
    assert main(["prog", str(path)]) == 1
    assert "SCORE FAIL" in capsys.readouterr().out


def test_duplicate_fixture_fails(tmp_path, capsys):
    payload = sample_input()
    payload["rows"].append(dict(payload["rows"][0]))
    path = write_input(tmp_path / "result.json", payload)
    assert main(["prog", str(path)]) == 1
    assert "SCORE FAIL" in capsys.readouterr().out


def test_unknown_fixture_fails(tmp_path, capsys):
    payload = sample_input()
    payload["rows"][0]["fixture"] = "not_in_v1"
    path = write_input(tmp_path / "result.json", payload)
    assert main(["prog", str(path)]) == 1
    assert "SCORE FAIL" in capsys.readouterr().out
