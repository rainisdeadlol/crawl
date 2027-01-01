"""Stage-1 layered configuration: precedence, strict booleans, validation."""
from __future__ import annotations

import tomllib

import pytest

from crawl import appconfig


def test_defaults_are_source_tagged():
    merged = appconfig.load(environ={})
    assert merged["crawl.deadline_s"] == (45.0, "default")
    assert merged["providers.firecrawl.url"][0] == "http://localhost:3002"


def test_env_beats_default(tmp_path, monkeypatch):
    monkeypatch.setenv("CRAWL_ARCHIVE_TODAY", "1")
    monkeypatch.chdir(tmp_path)
    merged = appconfig.load(environ=None)
    assert merged["recovery.archive_today"] == (True, "env:CRAWL_ARCHIVE_TODAY")


def test_file_beats_default_and_env_beats_file(tmp_path, monkeypatch):
    (tmp_path / "crawl.toml").write_text('[crawl]\ndeadline_s = 10.0\n[cache]\nzstd = false\n')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CRAWL_ARCHIVE_TODAY", "1")
    merged = appconfig.load(environ=None)
    assert merged["crawl.deadline_s"] == (10.0, "file:crawl.toml")
    assert merged["cache.zstd"] == (False, "file:crawl.toml")
    assert merged["recovery.archive_today"] == (True, "env:CRAWL_ARCHIVE_TODAY")
    # untouched keys keep their defaults
    assert merged["crawl.workers"] == (4, "default")


def test_cli_beats_everything(tmp_path, monkeypatch):
    (tmp_path / "crawl.toml").write_text("[crawl]\ndeadline_s = 10.0\n")
    monkeypatch.chdir(tmp_path)
    merged = appconfig.load(cli_overrides={"crawl.deadline_s": 5.0}, environ={})
    assert merged["crawl.deadline_s"] == (5.0, "cli")


def test_unknown_toml_key_is_an_error(tmp_path):
    (tmp_path / "crawl.toml").write_text("[crawl]\ndeadilne_s = 10.0\n")
    with pytest.raises(ValueError, match="unknown config key 'crawl.deadilne_s'"):
        appconfig.load(config_path=str(tmp_path / "crawl.toml"), environ={})


def test_invalid_combo_is_reported():
    merged = appconfig.load(environ={
        "CRAWL_ARCHIVE_TODAY": "1", "CRAWL_FRESH_ONLY": "1",
    })
    errors, _ = appconfig.validate(merged)
    assert any("archive_today cannot be combined" in e for e in errors)


def test_strict_boolean_convention():
    # a non-boolean value is a load-time error, never a silent "on"
    with pytest.raises(ValueError, match="not a boolean"):
        appconfig.load(environ={"CRAWL_HEDGE": "yes"})


def test_firecrawl_key_without_firecrawl_warns():
    merged = appconfig.load(environ={"CRAWL_FIRECRAWL_API_KEY": "k"})
    errors, warnings = appconfig.validate(merged)
    assert errors == []
    assert any("the key does nothing" in w for w in warnings)


def test_secrets_are_redacted_in_print_config():
    merged = appconfig.load(environ={"CRAWL_FIRECRAWL_API_KEY": "sk-live"})
    text = appconfig.print_config(merged)
    assert "sk-live" not in text
    assert "= ***" in text


def test_deprecated_archive_alias_is_gone(monkeypatch):
    # The pre-launch alias CRAWL_ARCHIVE was removed; only CRAWL_ARCHIVE_TODAY
    # enables archive.today recovery.
    monkeypatch.setenv("CRAWL_ARCHIVE", "1")
    merged = appconfig.load(environ=None)
    assert merged["recovery.archive_today"] == (False, "default")


def test_inert_file_only_keys_are_not_in_the_schema(tmp_path):
    # Challenger r2 F7: ten crawl.toml keys had no env var and no runtime
    # reader, so they were accepted, printed, and silently ignored. The
    # schema now rejects them at load time instead of pretending they work.
    (tmp_path / "crawl.toml").write_text('[crawl]\nmax_urls = 5\n')
    with pytest.raises(ValueError, match="unknown config key 'crawl.max_urls'"):
        appconfig.load(config_path=str(tmp_path / "crawl.toml"), environ={})


def test_toml_parse_errors_surface(tmp_path):
    bad = tmp_path / "crawl.toml"
    bad.write_text("[crawl\nbroken")
    with pytest.raises(tomllib.TOMLDecodeError):
        appconfig.load(config_path=str(bad), environ={})


def test_third_party_recovery_lanes_are_opt_in():
    # Consent posture (2026-12-06 review): keenable.ai, Bing snippets, and
    # keyless Firecrawl send the crawl target to a third party, so they ship
    # disabled. Wayback stays default-on (the documented default).
    merged = appconfig.load(environ={})
    assert merged["recovery.keenable_public"] == (False, "default")
    assert merged["recovery.bing_news_snippet"] == (False, "default")
    assert merged["recovery.firecrawl_keyless"] == (False, "default")


def test_explicit_missing_config_file_is_an_error():
    import pytest

    from crawl import appconfig

    # An explicitly named file is a user decision: absence is an error, not
    # a silent fall-through to defaults. The implicit discovery candidates
    # keep their silent-skip behavior.
    with pytest.raises(ValueError, match="not found"):
        appconfig.load("/tmp/crawl-test-definitely-missing.toml")
    # Implicit candidates that do not exist stay silent.
    assert appconfig.load(None, environ={})  # no raise


def test_markdown_mode_defaults_to_the_shipped_renderer():
    merged = appconfig.load(environ={})
    assert merged["extraction.md_mode"] == ("default", "default")


def test_markdown_mode_env_beats_the_toml_file(tmp_path):
    (tmp_path / "crawl.toml").write_text('[extraction]\nmd_mode = "no_links"\n')
    merged = appconfig.load(
        config_path=str(tmp_path / "crawl.toml"),
        environ={"CRAWL_WMB_MD_MODE": "official_h2t"},
    )
    assert merged["extraction.md_mode"] == (
        "official_h2t", "env:CRAWL_WMB_MD_MODE",
    )


def test_unknown_markdown_mode_is_a_config_error():
    merged = appconfig.load(environ={"CRAWL_WMB_MD_MODE": "mystery"})
    errors, _ = appconfig.validate(merged)
    assert any("extraction.md_mode" in e for e in errors)


def test_env_flag_one_convention(monkeypatch):
    monkeypatch.delenv("CRAWL_TEST_FLAG", raising=False)
    assert appconfig.env_flag("CRAWL_TEST_FLAG") is False
    assert appconfig.env_flag("CRAWL_TEST_FLAG", default=True) is True
    for raw, expected in (("1", True), ("true", True), ("0", False), ("false", False)):
        monkeypatch.setenv("CRAWL_TEST_FLAG", raw)
        assert appconfig.env_flag("CRAWL_TEST_FLAG") is expected, raw
    monkeypatch.setenv("CRAWL_TEST_FLAG", "mystery")
    with pytest.raises(ValueError):
        appconfig.env_flag("CRAWL_TEST_FLAG")


def test_env_flag_reads_the_config_file(tmp_path, monkeypatch):
    """crawl.toml is a real input, not a --print-config preview: an unset env
    switch takes the file's value, and the environment still wins over it."""
    from crawl.appconfig import env_flag, reset_cache

    (tmp_path / "crawl.toml").write_text("[extraction]\nno_markdown = true\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CRAWL_NO_MARKDOWN", raising=False)
    reset_cache()
    try:
        assert env_flag("CRAWL_NO_MARKDOWN") is True
        monkeypatch.setenv("CRAWL_NO_MARKDOWN", "0")
        assert env_flag("CRAWL_NO_MARKDOWN") is False
    finally:
        reset_cache()
