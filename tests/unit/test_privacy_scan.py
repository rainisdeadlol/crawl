"""Adversarial cases for the privacy scanner.

Identifying values are assembled at runtime so this file itself carries no
real address, key or MAC; the scanner sees them only in memory.
"""
import pytest

from bench.privacy_scan import classify_ip, failing, scan_text

PUBLIC_V4 = ".".join(str(part) for part in (93, 184, 216, 34))
PUBLIC_V6 = ":".join(("2606", "4700", "0000", "0000", "0000", "0000", "6814", "d001"))
PRIVATE_V4 = ".".join(str(part) for part in (10, 1, 2, 3))
FAKE_KEY = "sk-" + "a" * 24
FAKE_MAC = ":".join(("de", "ad", "be", "ef", "00", "01"))
FAKE_BEARER = "Bearer " + "b" * 24


@pytest.mark.parametrize(
    "text",
    [
        f"client was {PUBLIC_V4}",
        f"X-Real-Ip: {PUBLIC_V4}",
        f'{{"ip": "{PUBLIC_V4}"}}',
        f"<span>{PUBLIC_V4}</span>",
        f"https://{PUBLIC_V4}/path",
        f"v6 {PUBLIC_V6}",
        f"mapped ::ffff:{PUBLIC_V4}",
        f"internal {PRIVATE_V4}",
        f"mac {FAKE_MAC}",
        "mail someone@real-host.io",
        "path /home/somebody/project/x.py",
        "path /Users/somebody/x",
        r"path C:\Users\somebody\x",
        "host db.corp",
        f"Authorization: {FAKE_BEARER}",
        f"key {FAKE_KEY}",
        "-----BEGIN RSA PRIVATE KEY-----",
    ],
)
def test_identifying_artifacts_fail(text):
    assert failing(scan_text(text)), text


@pytest.mark.parametrize(
    "text",
    [
        "docs use 192.0.2.10 and 198.51.100.7 and 203.0.113.9",
        "v6 docs 2001:db8::1",
        "loopback 127.0.0.1 and ::1",
        "bind 0.0.0.0",
        "mail security@example.org or x@sub.example.com",
        "mail noreply@whatever.io",
        "no address here: version 1.2.3 and port 8080",
        "table row with 2026-12-11 and 1,234,567",
    ],
)
def test_documentation_safe_values_pass(text):
    assert failing(scan_text(text)) == [], text


def test_classify_ip_ranges():
    assert classify_ip("192.0.2.1") == "safe"
    assert classify_ip("127.0.0.1") == "loopback"
    assert classify_ip("10.0.0.1") == "private"
    assert classify_ip(PUBLIC_V4) == "public"
    assert classify_ip("not-an-ip") is None
