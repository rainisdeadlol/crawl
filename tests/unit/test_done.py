import json

from verify.done import is_done


def make_run(
    tmp_path,
    *,
    target=3,
    run_id="run-a",
    pointer="/runs/a",
    resume_lines=None,
    exit_lines=("run-a 0",),
    rows=None,
    target_text=None,
):
    d = tmp_path / "run"
    d.mkdir()
    (d / "TARGET").write_text(
        str(target) if target_text is None else target_text
    )
    if resume_lines is not None:
        resume_text = "\n".join(resume_lines)
    else:
        resume_text = f"{run_id} {pointer}"
    (d / "RESUME").write_text(resume_text)
    (d / "EXIT").write_text("\n".join(exit_lines))
    if rows is None:
        rows = [
            json.dumps({"request_id": f"r{i}", "run_id": run_id})
            for i in range(target)
        ]
    (d / "results.jsonl").write_text("\n".join(rows))
    return d


def test_matching_live_state_marks_done(tmp_path):
    assert is_done(make_run(tmp_path)) is True


def test_under_target_not_done(tmp_path):
    d = make_run(tmp_path)
    (d / "results.jsonl").write_text(
        json.dumps({"request_id": "r0", "run_id": "run-a"})
    )
    assert is_done(d) is False


def test_target_is_a_floor(tmp_path):
    d = make_run(tmp_path, target=2)
    rows = [
        json.dumps({"request_id": f"r{i}", "run_id": "run-a"})
        for i in range(5)
    ]
    (d / "results.jsonl").write_text("\n".join(rows))
    assert is_done(d) is True


def test_stale_exit_does_not_mark_done(tmp_path):
    d = make_run(tmp_path, exit_lines=("run-old 0",))
    assert is_done(d) is False


def test_last_exit_wins(tmp_path):
    d = make_run(tmp_path, exit_lines=("run-old 0", "run-a 0"))
    assert is_done(d) is True


def test_empty_resume_pointer_not_done(tmp_path):
    d = make_run(tmp_path, resume_lines=[])
    assert is_done(d) is False


def test_last_resume_wins(tmp_path):
    d = make_run(tmp_path, resume_lines=["run-old /old", "run-a /new"])
    assert is_done(d) is True


def test_missing_resume_not_done(tmp_path):
    d = make_run(tmp_path)
    (d / "RESUME").unlink()
    assert is_done(d) is False


def test_missing_target_not_done(tmp_path):
    d = make_run(tmp_path)
    (d / "TARGET").unlink()
    assert is_done(d) is False


def test_malformed_target_not_done(tmp_path):
    d = make_run(tmp_path, target_text="twenty")
    assert is_done(d) is False


def test_missing_exit_not_done(tmp_path):
    d = make_run(tmp_path)
    (d / "EXIT").unlink()
    assert is_done(d) is False


def test_nonzero_exit_not_done(tmp_path):
    d = make_run(tmp_path, exit_lines=("run-a 7",))
    assert is_done(d) is False


def test_missing_results_not_done(tmp_path):
    d = make_run(tmp_path)
    (d / "results.jsonl").unlink()
    assert is_done(d) is False


def test_junk_row_not_done(tmp_path):
    d = make_run(tmp_path, rows=["x", "y", "z"])
    assert is_done(d) is False


def test_row_without_request_id_not_done(tmp_path):
    rows = [
        json.dumps({"request_id": f"r{i}", "run_id": "run-a"})
        for i in range(2)
    ]
    rows.append(json.dumps({"run_id": "run-a"}))
    d = make_run(tmp_path, rows=rows)
    assert is_done(d) is False


def test_row_from_other_run_not_done(tmp_path):
    rows = [
        json.dumps({"request_id": f"r{i}", "run_id": "run-a"})
        for i in range(2)
    ]
    rows.append(json.dumps({"request_id": "r9", "run_id": "run-old"}))
    d = make_run(tmp_path, rows=rows)
    assert is_done(d) is False


def test_duplicate_request_id_not_done(tmp_path):
    rows = [
        json.dumps({"request_id": "same", "run_id": "run-a"})
        for _ in range(3)
    ]
    d = make_run(tmp_path, rows=rows)
    assert is_done(d) is False


def test_blank_lines_are_ignored(tmp_path):
    d = make_run(tmp_path)
    with (d / "results.jsonl").open("a") as fh:
        fh.write("\n   \n")
    assert is_done(d) is True
