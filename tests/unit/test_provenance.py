import pytest

from bench.provenance import main, validate_row

HEX40 = "a" * 40
HEX64 = "b" * 64


def valid_row(**over):
    row = {
        "commit_sha": HEX40,
        "load_state": "quiet",
        "egress": "home",
        "fixture_manifest_sha256": HEX64,
    }
    row.update(over)
    return row


def test_short_commit_sha_rejected():
    with pytest.raises(ValueError):
        validate_row(valid_row(commit_sha="abc"))


def test_non_hex_commit_sha_rejected():
    with pytest.raises(ValueError):
        validate_row(valid_row(commit_sha="g" * 40))


def test_short_fixture_manifest_hash_rejected():
    with pytest.raises(ValueError):
        validate_row(valid_row(fixture_manifest_sha256="sha"))


def test_unknown_load_state_rejected():
    with pytest.raises(ValueError):
        validate_row(valid_row(load_state="UNKNOWN"))


def test_unlisted_load_state_rejected():
    with pytest.raises(ValueError):
        validate_row(valid_row(load_state="party"))


def test_empty_egress_rejected():
    with pytest.raises(ValueError):
        validate_row(valid_row(egress=""))


def test_unknown_egress_rejected_case_insensitive():
    with pytest.raises(ValueError):
        validate_row(valid_row(egress="UnKnOwN"))


def test_valid_minimal_header_passes():
    assert validate_row(valid_row()) is True


def test_sha256_commit_sha_passes():
    assert validate_row(valid_row(commit_sha=HEX64)) is True


def test_valid_optional_fields_pass():
    row = valid_row(
        python="3.14.10",
        execution_mode="cold_process",
        sample_count=5,
        success_count=4,
        failure_count=1,
        timestamp="2026-11-21T11:00:00+00:00",
    )
    assert validate_row(row) is True


def test_count_mismatch_rejected():
    row = valid_row(sample_count=5, success_count=4, failure_count=0)
    with pytest.raises(ValueError):
        validate_row(row)


def test_non_int_sample_count_rejected():
    with pytest.raises(ValueError):
        validate_row(valid_row(sample_count="5"))


def test_bool_sample_count_rejected():
    with pytest.raises(ValueError):
        validate_row(valid_row(sample_count=True))


def test_bad_python_version_rejected():
    with pytest.raises(ValueError):
        validate_row(valid_row(python="three point fourteen"))


def test_bad_timestamp_rejected():
    with pytest.raises(ValueError):
        validate_row(valid_row(timestamp="yesterday"))


def test_bad_execution_mode_rejected():
    with pytest.raises(ValueError):
        validate_row(valid_row(execution_mode="sideways"))


def test_non_dict_rejected():
    with pytest.raises(ValueError):
        validate_row([])  # pyright: ignore[reportArgumentType]


def test_cli_accepts_valid_results(tmp_path, capsys):
    (tmp_path / "result.json").write_text(__import__("json").dumps(valid_row()))
    assert main(["prog", "check", str(tmp_path)]) == 0
    assert "BENCH CHECK OK" in capsys.readouterr().out


def test_cli_rejects_garbage_result(tmp_path, capsys):
    (tmp_path / "result.json").write_text('{"commit_sha": "abc"}')
    assert main(["prog", "check", str(tmp_path)]) == 1
    assert "BENCH CHECK FAIL" in capsys.readouterr().out


def test_cli_rejects_empty_results_dir(tmp_path, capsys):
    assert main(["prog", "check", str(tmp_path)]) == 1
    assert "BENCH CHECK FAIL" in capsys.readouterr().out
