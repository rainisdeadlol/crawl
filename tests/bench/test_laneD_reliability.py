import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "bench" / "comprehensive"))

from suites.make_fixtures import marker_of
from suites.reliability_adversarial import classify


def test_fixtures_byte_reproducible(tmp_path, monkeypatch):
    import suites.make_fixtures as mf
    monkeypatch.setattr(mf, "FIX", tmp_path / "pathological")
    monkeypatch.setattr(mf, "HERE", tmp_path)
    m1 = mf.build_all(smoke=True)
    first = {n: (tmp_path / "pathological" / n).read_bytes() for n in m1}
    m2 = mf.build_all(smoke=True)
    second = {n: (tmp_path / "pathological" / n).read_bytes() for n in m2}
    assert first == second                       # same seed, same bytes
    assert m1["tiny.html"]["sha256"] == m2["tiny.html"]["sha256"]
    assert m1["tiny.html"]["planted"] == "PLANTED-tiny"


def test_classify_maps_all_outcomes():
    assert classify(0, False, "has PLANTED-x inside", "PLANTED-x") == "ok"
    assert classify(0, False, "no token here", "PLANTED-x") == "garbage-output"
    assert classify(1, False, "", "PLANTED-x") == "clean-error"
    assert classify(1, True, "", "PLANTED-x") == "hang-timeout"
    assert classify(0, False, "", None) == "ok"          # expect-empty fixture
    assert classify(0, False, "junk", None) == "garbage-output"


def test_marker_of_expect_empty_fixtures():
    assert marker_of("empty.html") is None
    assert marker_of("script-only.html") is None
    assert marker_of("redirect-chain.json").startswith("https://redirect.test")
    assert marker_of("many-links.html") == "PLANTED-links"   # explicit map, not stem-derived
    assert marker_of("50mb.html") == "PLANTED-50mb"
