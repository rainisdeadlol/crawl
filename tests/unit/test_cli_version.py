import subprocess
import sys
import tomllib
from pathlib import Path


def test_cli_reports_version():
    # The expected version comes from pyproject.toml, the single source of
    # truth, so a release bump never has to touch this test.
    expected = tomllib.loads(
        (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text()
    )["project"]["version"]
    out = subprocess.run(
        [sys.executable, "-m", "crawl", "--version"],
        capture_output=True, text=True, check=True,
    )
    assert out.stdout.strip() == f"crawl {expected}"
