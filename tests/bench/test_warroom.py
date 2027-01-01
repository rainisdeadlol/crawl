import argparse
import json

import bench.warroom as warroom
from crawl.ports import ExtractRecord


def test_triage_verdicts():
    assert warroom._triage(True, 10, 8, (9, 11), (7, 8.5)) == "faster-and-identical"
    assert warroom._triage(True, 10, 10.2, (9, 11), (9.1, 11.1)) == "inconclusive"
    assert warroom._triage(True, 10, 12, (9, 11), (11.5, 12.5)) == "slower"
    assert warroom._triage(False, 10, 8, (9, 11), (7, 8.5)) == "faster-but-different"


def test_discover_warms_up_and_averages_reps(tmp_path, monkeypatch):
    calls = []
    urls = []
    monkeypatch.setattr(
        warroom, "_load_corpus", lambda n: [("a", "<p>a</p>"), ("b", "<p>b</p>")]
    )
    monkeypatch.setattr(warroom, "_corpus_url", lambda name: f"https://{name}.test/p")
    monkeypatch.setattr(warroom, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(warroom, "PROFILES", tmp_path / "profiles")
    monkeypatch.setattr(warroom, "git_sha", lambda: "abc123")

    def fake(html, url=""):
        calls.append(html)
        urls.append(url)
        return ExtractRecord()

    monkeypatch.setattr(warroom, "_profile_extract", fake)
    args = argparse.Namespace(pages=2, top=5, label="t", reps=3)
    assert warroom.cmd_discover(args) == 0
    assert len(calls) == 1 + 3 * 2
    assert urls[0] == "https://a.test/p"
    out = json.loads((tmp_path / "profiles" / "profile-t.json").read_text())
    assert out["reps"] == 3
    assert out["pages"] == 2
    assert out["calls_note"] == "calls are per rep"
    assert "ranked_by_cumulative" in out and "hot_calls" in out
    assert all("owner" in row and "total_calls" in row for row in out["ranked_by_total_contribution"])


def test_corpus_url_reads_ground_truth(tmp_path, monkeypatch):
    (tmp_path / "html").mkdir()
    (tmp_path / "ground-truth").mkdir()
    (tmp_path / "ground-truth" / "0001.json").write_text('{"url": "https://x.test/a"}')
    monkeypatch.setenv("CRAWL_WCXB_DIR", str(tmp_path / "html"))
    assert warroom._corpus_url("0001") == "https://x.test/a"
    assert warroom._corpus_url("missing") == ""


def test_owner_classifies_paths():
    assert warroom._owner("/srv/crawl/crawl/adapters/extract.py") == "crawl"
    assert warroom._owner("/x/.venv/lib/python3.14/site-packages/lxml/html/__init__.py") == "lxml"
    assert warroom._owner("~") == "builtin"
    assert warroom._owner("/usr/lib/python3.14/urllib/parse.py") == "other"


def test_track_records_same_sha_and_reports_delta(tmp_path, monkeypatch):
    monkeypatch.setattr(
        warroom, "_load_corpus", lambda n: [("a", "<p>a</p>"), ("b", "<p>b</p>")]
    )
    monkeypatch.setattr(warroom, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(warroom, "HISTORY", tmp_path / "results" / "history.jsonl")
    monkeypatch.setattr(warroom, "git_sha", lambda: "abc123")

    import crawl.adapters.extract as extract

    monkeypatch.setattr(
        extract,
        "_trafilatura_surface",
        lambda html, document=None: ExtractRecord(
            title="T", text="x", markdown="m", tables=[]
        ),
    )
    args = argparse.Namespace(pages=2, reps=2)
    assert warroom.cmd_track(args) == 0
    assert warroom.cmd_track(args) == 0
    lines = warroom.HISTORY.read_text().splitlines()
    assert len(lines) == 2
    second = json.loads(lines[1])
    assert second["same_sha"] is True
    assert second["digest_drift_pages"] == 0
    assert second["reps"] == 2
    assert "extract_module" in second and "rs_active" in second
    assert "trafilatura_rs_version" in second
    assert set(second["record_digests"]) == {"a", "b"}


def test_experiment_checks_identity_on_every_rep(tmp_path, monkeypatch):
    monkeypatch.setattr(warroom, "_load_corpus", lambda n: [("a", "<p>a</p>")])
    monkeypatch.setattr(warroom, "RESULTS", tmp_path)
    monkeypatch.setattr(warroom, "git_sha", lambda: "abc123")

    import crawl.adapters.flaresolverr as fs

    calls = {"n": 0}

    def candidate(body):
        calls["n"] += 1
        return calls["n"] == 1

    monkeypatch.setattr(fs, "_is_challenge_uncached", lambda body: True)
    monkeypatch.setattr(fs, "is_challenge", candidate)
    args = argparse.Namespace(
        name="t",
        old="crawl.adapters.flaresolverr:_is_challenge_uncached",
        new="crawl.adapters.flaresolverr:is_challenge",
        pages=1,
        reps=2,
    )
    assert warroom.cmd_experiment(args) == 0
    out = json.loads((tmp_path / "experiment-t.json").read_text())
    assert out["outputs_identical"] is False
    assert out["mismatches"] == 1


def test_loop_honours_skip_experiments(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(warroom, "git_sha", lambda: "abc123")
    monkeypatch.setattr(warroom, "cmd_discover", lambda args: seen.append("discover") or 0)
    monkeypatch.setattr(
        warroom, "cmd_experiment", lambda args: seen.append("experiment") or 0
    )
    monkeypatch.setattr(warroom, "cmd_track", lambda args: seen.append("track") or 0)
    monkeypatch.setattr(warroom, "cmd_updates", lambda args: seen.append("updates") or 0)
    args = argparse.Namespace(skip_experiments=True)
    assert warroom.cmd_loop(args) == 0
    assert seen == ["discover", "track", "updates"]
    assert "experiments skipped" in capsys.readouterr().out


def test_requirement_name_strips_extras_and_markers():
    assert warroom._requirement_name("zstandard; python_version < '3.14'") == "zstandard"
    assert warroom._requirement_name("trafilatura>=2.4.0") == "trafilatura"
    assert warroom._requirement_name("patchright[extra]>=1") == "patchright"


def test_dependency_names_are_direct_runtime_and_optional_only():
    names = warroom._dependency_names()
    assert "trafilatura" in names
    assert "trafilatura-rs" not in names
    assert "rs-trafilatura" not in names
    assert "pytest" not in names


def test_cmd_updates_reports_only_outdated_and_records_errors(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(warroom, "_dependency_names", lambda: ["pkg-a", "pkg-b", "pkg-c"])
    installed = {"pkg-a": "1.0.0", "pkg-b": "2.0.0", "pkg-c": "3.0.0"}
    monkeypatch.setattr(warroom, "_installed_version", lambda name: installed.get(name))
    latest = {
        "pkg-a": {"latest": "1.1.0", "released": "2026-12-22"},
        "pkg-b": {"latest": "2.0.0", "released": "2026-12-01"},
    }

    def fake_pypi(name):
        if name == "pkg-c":
            raise RuntimeError("pypi down")
        return latest[name]

    monkeypatch.setattr(warroom, "_pypi_latest", fake_pypi)
    monkeypatch.setattr(warroom, "_accelerator_note", lambda: "trafilatura-rs note")
    monkeypatch.setattr(warroom, "PROFILES", tmp_path)
    monkeypatch.setattr(warroom, "git_sha", lambda: "abc123")
    assert warroom.cmd_updates(argparse.Namespace(label="t")) == 0
    out = capsys.readouterr().out
    assert out.startswith("UPDATES :\n")
    assert "pkg-a: 1.0.0 -> 1.1.0 (released 2026-12-22)" in out
    assert "pkg-b" not in out
    assert "check failed: pkg-c: RuntimeError: pypi down" in out
    assert "trafilatura-rs note" in out
    payload = json.loads((tmp_path / "updates-t.json").read_text())
    assert payload["checked"] == 3
    assert payload["errors"] == ["pkg-c: RuntimeError: pypi down"]
    assert [u["name"] for u in payload["updates"]] == ["pkg-a"]


def test_cmd_updates_kill_switch(monkeypatch, capsys):
    monkeypatch.setenv("CRAWL_WARROOM_UPDATES", "0")

    def no_network(name):
        raise AssertionError("network must not be touched when disabled")

    monkeypatch.setattr(warroom, "_pypi_latest", no_network)
    assert warroom.cmd_updates(argparse.Namespace(label="t")) == 0
    assert "UPDATES : skipped (CRAWL_WARROOM_UPDATES=0)" in capsys.readouterr().out


def test_accelerator_note_when_not_installed(monkeypatch):
    versions = {"trafilatura": "2.4.0"}
    monkeypatch.setattr(warroom, "_installed_version", lambda name: versions.get(name))
    note = warroom._accelerator_note()
    assert "not installed" in note
    assert "2.4.0" in note
