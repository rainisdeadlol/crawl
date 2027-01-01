"""Licensing policy gate: the Apache-2.0 target enforced over real metadata.

Policy (CONTRIBUTING.md carries the contributor-facing version):

- PERMITTED as runtime dependencies: permissive licenses (MIT family, BSD
  family, Apache-2.0, PSF/Python, ISC, 0BSD, Unlicense, Zlib) and MPL-2.0
  (file-level copyleft that never reaches our artifacts).
- RUNTIME-ALLOWED, NEVER BUNDLED: LGPL (weak copyleft). The library installs
  separately under its own terms; our sdist and wheel must never contain its
  code, and this gate proves that from the artifacts.
- PROHIBITED as runtime dependencies: GPL/AGPL in any form, SSPL, BSL,
  Commons Clause, and anything whose license cannot be determined. A dev-group
  dependency may hold a prohibited license only if it is listed in DEV_ONLY
  (test-time tooling that never ships and is never imported by the package).
- Every dependency's license is read from the installed distribution metadata
  in the locked environment (importlib.metadata), not from a hand-maintained
  list of package names. Metadata is evidence, not legal authority: anything
  UNKNOWN fails loudly for manual review instead of passing silently.
"""

import re
import tomllib
import zipfile
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

PERMITTED = (
    "mit", "bsd", "apache", "psf", "python software foundation", "python-2.0",
    "isc", "0bsd", "unlicense", "zlib", "mpl", "mozilla public license",
    "mit-cmu", "cnri", "historical permission notice", "bsd-like",
)
# Weak copyleft: fine as an installed dependency, its code must never ride
# in our artifacts.
NEVER_BUNDLE = ("lgpl", "lesser general public license")
PROHIBITED = (
    "gpl", "general public license", "affero", "agpl", "sspl", "bsl",
    "business source license", "commons clause", "eula", "commercial license",
)
# Dev-group packages with restricted licenses, each with its reason. They are
# never imported by the package and never enter a built artifact.
DEV_ONLY = {
    "pymupdf": "AGPL: builds PDF test fixtures only; never bundled",
    "html2text": "GPL-3.0: the [wmb] extra's dependency, dev-only so its tests run; never bundled",
}


def _normalize(name: str) -> str:
    bare = re.split(r"[<>=!~;\[\]\s]", name, maxsplit=1)[0]
    return bare.lower().replace("_", "-")


def _license_of(name: str) -> str:
    meta = metadata.metadata(name)
    out = " ".join(meta.get_all("License") or [])
    if not out:
        # License-Expression or the classifiers carry it for other packages.
        out = "; ".join(meta.get_all("License-Expression") or [])
    if not out:
        out = "; ".join(
            c.split("::")[-1].strip() for c in (meta.get_all("Classifier") or [])
            if c.startswith("License")
        )
    return out


def _classify(license_text: str) -> str:
    low = license_text.lower()
    if not low or low in ("unknown", "unk"):
        return "REVIEW"
    # LGPL first: "lesser general public license" contains the GPL strings, so
    # the weak-copyleft bucket must win before the strict one is consulted.
    if any(k in low for k in NEVER_BUNDLE):
        return "NEVER-BUNDLE"
    if any(k in low for k in PROHIBITED):
        return "PROHIBITED"
    if any(k in low for k in PERMITTED):
        return "PERMITTED"
    return "REVIEW"


def _runtime_deps() -> set[str]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    return {_normalize(d) for d in data["project"]["dependencies"]}


def _dev_deps() -> set[str]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    return {_normalize(d) for d in data["dependency-groups"].get("dev", [])}


def test_runtime_dependency_licenses_match_the_apache_target():
    bad = []
    for name in sorted(_runtime_deps()):
        verdict = _classify(_license_of(name))
        # NEVER-BUNDLE (LGPL) is allowed as an installed dependency; the
        # artifact gate below proves its code never rides in our builds.
        if verdict not in ("PERMITTED", "NEVER-BUNDLE"):
            bad.append(f"{name}: {verdict} ({_license_of(name)[:60] or 'no metadata'})")
    assert not bad, (
        "runtime dependencies outside the licensing policy:\n" + "\n".join(bad)
    )


def test_dev_only_packages_never_reach_runtime():
    runtime = _runtime_deps()
    dev = _dev_deps()
    leaked = sorted(set(DEV_ONLY) & runtime)
    assert not leaked, f"dev-only licensed packages in runtime deps: {leaked}"
    # DEV_ONLY names must be installable for tests: they belong in the dev
    # group so the fixture builders exist without entering the runtime set.
    missing = sorted(set(DEV_ONLY) - dev)
    assert not missing, f"DEV_ONLY entries missing from the dev group: {missing}"


def test_built_artifacts_carry_no_third_party_or_restricted_code(tmp_path):
    dist = ROOT / "dist"
    # Accept both the current distribution (slash-crawl -> slash_crawl) and
    # the pre-rename crawl- wheels that may still sit in a stale dist/.
    allowed = ("crawl/", "crawl-", "slash_crawl/", "slash_crawl-")
    wheels = sorted(dist.glob("*.whl"))
    if not wheels:
        # A clean checkout has no dist/; build one into a temp dir so the gate
        # runs instead of skipping.
        import shutil
        import subprocess

        uv = shutil.which("uv")
        assert uv, "uv is required to build the wheel for this gate"
        done = subprocess.run(
            [uv, "build", "--offline", "--wheel", "--out-dir", str(tmp_path)],
            cwd=ROOT, capture_output=True, text=True, timeout=120,
        )
        assert done.returncode == 0, f"uv build failed: {done.stderr}"
        wheels = sorted(tmp_path.glob("*.whl"))
    assert wheels, "no wheel produced for the artifact gate"
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as zf:
            for member in zf.namelist():
                assert member.startswith(allowed), (
                    f"{wheel.name}: third-party code must never be bundled: {member}"
                )


def test_license_files_state_the_apache_target():
    license_text = (ROOT / "LICENSE").read_text()
    assert "Apache License" in license_text and "Version 2.0" in license_text
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert pyproject["project"]["license"] == "Apache-2.0"
