"""Gate: no identifying network artifacts, secrets or private paths in tracked files.

Classification lives in bench/privacy_scan: reserved documentation ranges
pass, loopback is local, and public or private-infrastructure addresses,
MACs, emails, internal hostnames, credential headers and home paths fail.
Maintainer-private extra tokens come from CRAWL_HYGIENE_EXTRA (never
committed). Reports name file, line and category, never the artifact.
"""
import os
import re
import subprocess
from pathlib import Path

import pytest

from bench.privacy_scan import failing, scan_text

ROOT = Path(__file__).resolve().parents[1]

# Maintainer-private extensions arrive from the environment (never committed).
_EXTRA_ENV = "CRAWL_HYGIENE_EXTRA"

# This gate must read itself, and the scanner's adversarial tests carry
# synthetic artifacts on purpose. Everything in both is public-safe.
SKIP_FILES = {"tests/test_repo_hygiene.py", "tests/unit/test_privacy_scan.py"}


def _tracked() -> list[Path]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout (e.g. an sdist extraction)")
    return [ROOT / line for line in out.stdout.splitlines() if line.strip()]


def _extra():
    extra = os.environ.get(_EXTRA_ENV, "").strip()
    return re.compile(extra, re.IGNORECASE) if extra else None


# Narrow, documented exceptions: only the named artifact category in that
# exact file, each with the reason it is safe to retain.
ALLOW = {
    "bench/fetch-layer-alternatives.md": {
        "mac-address": "TLS JA3/Akamai fingerprint constants (dash-separated "
        "extension and setting lists) are public protocol data, not device ids",
    },
    "bench/privacy_scan.py": {
        "private-ip": "the scanner's own range table (CGNAT) is the classifier, not an artifact",
    },
    "tests/contract/test_security_boundary.py": {
        "private-ip": "reserved/private SSRF block-list literals (metadata endpoint, RFC 1918, CGNAT); no client data",
        "public-ip": "globally routable literals are the assertion input; no client data",
    },
    "tests/contract/test_dns_ssrf.py": {
        "public-ip": "needs an address the SSRF guard treats as globally routable; documentation ranges are correctly not global",
    },
    "tests/integration/test_archive.py": {
        "private-ip": "RFC 1918 literal is the assertion input (_is_local is True)",
        "public-ip": "global literal is the assertion input (_is_local is False)",
    },
    "tests/unit/test_full_cov_internal.py": {
        "public-ip": "SSRF-guard fakes need globally routable answers; no client data",
    },
    "tests/unit/test_dns_ttl_cache.py": {
        "public-ip": "SSRF-guard fakes need globally routable answers; no client data",
    },
    "tests/unit/test_request_validation.py": {
        "private-ip": "RFC 1918 literal is the validation input; no client data",
    },
    "crawl/fixtures/social_profile/tiktok_island_tiktok.html": {
        "api-key": "TikTok's publicly served client key inside a verbatim capture; not ours, not a person",
    },
    # The capability harness (moved from crawl-evidence, 2026-12-15). Its
    # fixtures are synthetic ground-truth pages whose fake credentials are
    # the test content, and its receipts are recorded runs against the
    # 127.0.0.1 fixture server. Real third-party data is NOT exempt: emails
    # and the recording machine's LAN address were scrubbed at publish time
    # (eval/research/publish-scrubs.md).
    "eval/fixtures/full_surface_docs.html": {
        "authorization-header": "synthetic fixture credential; the test content itself",
    },
    "eval/fixtures/full_surface_news.html": {
        "private-ip": "synthetic fixture address; the test content itself",
    },
    "eval/results/full_results.jsonl": {
        "authorization-header": "fixture content replayed by the recorded localhost run",
        "private-ip": "127.0.0.1, the fixture server every row crawled",
    },
    "scrape-evals-full-run/full-crawl_diag.jsonl": {
        "home-path": "URL path segments like /home/tracktrace inside crawled URLs, not filesystem paths",
    },
}


def _findings(text: str) -> list[tuple[str, str]]:
    out = [(finding.category, f"line {finding.line}") for finding in failing(scan_text(text))]
    extra = _extra()
    if extra:
        out.extend(
            ("extra-pattern", f"line {number}")
            for number, line in enumerate(text.splitlines(), start=1)
            if extra.search(line)
        )
    return out


def _hits(text: str, rel: str = "") -> list[str]:
    allowed = ALLOW.get(rel, {})
    return [
        f"{category} at {where}"
        for category, where in _findings(text)
        if category not in allowed
    ]


def test_scanner_flags_identifying_artifacts():
    assert _hits("log = '/home/anyuser/secret'")
    assert _hits("contact bob@corp.example.io")
    # ~/crawl hints are warn-level (no identity leak), never fail-level.
    assert "checkout-path" in {
        f.category for f in scan_text("reportlab missing from ~/crawl/.venv")
    }
    assert not failing(scan_text("reportlab missing from ~/crawl/.venv"))
    assert not failing(scan_text("the crawl project improved"))
    assert not _hits("mailto:security@example.org")
    assert not _hits("uv tool install git+https://github.com/rainisdeadlol/crawl")


def test_extra_patterns_come_from_the_environment():
    os.environ["CRAWL_HYGIENE_EXTRA"] = "internalcodename"
    try:
        assert _hits("the internalcodename benchmark")
    finally:
        os.environ.pop("CRAWL_HYGIENE_EXTRA", None)
    assert not _hits("the internalcodename benchmark")


def test_no_private_strings_in_tracked_files():
    offenders = []
    for path in _tracked():
        rel = path.relative_to(ROOT).as_posix()
        if rel in SKIP_FILES:
            continue
        try:
            text = path.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        hits = _hits(text, rel)
        if hits:
            offenders.append(f"{rel}: {'; '.join(hits[:5])}")
    assert not offenders, "identifying artifacts in tracked files:\n" + "\n".join(offenders)
