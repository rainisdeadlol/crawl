"""Privacy artifact scanner for tracked repository content.

Classifies network identifiers instead of blindly flagging every number:

- safe:     documentation/benchmark reserved ranges (RFC 5737, RFC 3849)
- loopback: local development addresses (127/8, ::1)
- private:  private, link-local or reserved infrastructure addresses
- public:   addresses that can identify a real client or host

Findings are redacted by construction: a report carries the category, the
line and the severity, never the artifact itself.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass

_SAFE_NETS = tuple(
    ipaddress.ip_network(value)
    for value in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")
)
# Shared address space (carrier-grade NAT): infrastructure, never a client.
_SHARED_NETS = (ipaddress.ip_network("100.64.0.0/10"),)

# Candidate network tokens: dotted quads and colon-hex runs. Parsing decides.
_IP_TOKEN = re.compile(
    r"(?<![0-9A-Za-z.:])"
    r"((?:[0-9]{1,3}\.){3}[0-9]{1,3}|(?:[0-9A-Fa-f]{1,4}:){2,}[0-9A-Fa-f]{0,4})"
    r"(?![0-9A-Za-z])"
)
# IPv4-mapped IPv6 (::ffff:a.b.c.d) embeds a dotted quad after a colon.
_MAPPED_V4 = re.compile(r"::ffff:((?:[0-9]{1,3}\.){3}[0-9]{1,3})", re.IGNORECASE)
_MAC = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}(?![0-9A-Fa-f])")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_HOME_PATH = re.compile(
    r"/(?:home|Users|root)/[A-Za-z0-9._-]+/|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\"
)
# Dev-checkout hints (~/crawl) are warn-level: they reveal no identity, only
# where the author's clone lives. Absolute /home/ paths stay fatal.
_CHECKOUT_PATH = re.compile(r"~/crawl(?=\W|$)")
_INTERNAL_HOST = re.compile(r"\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:internal|corp|lan)\b")
_SECRETS = (
    ("authorization-header", re.compile(r"(?i)authorization\s*:\s*(?:bearer|basic)\s+\S{8,}")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{12,}")),
    ("api-key", re.compile(
        r"\b(?:sk|pk)-[A-Za-z0-9]{16,}\b|\bghp_[A-Za-z0-9]{20,}\b|\bAKIA[0-9A-Z]{16}\b"
        r"|\bxox[bap]-[A-Za-z0-9-]{10,}\b|\bAIza[0-9A-Za-z_-]{30,}\b"
    )),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)

_FAIL = frozenset({"public-ip", "private-ip", "mac-address", "email", "home-path", "internal-hostname"})


@dataclass(frozen=True)
class Finding:
    category: str
    severity: str  # "fail" | "local"
    line: int


def classify_ip(value: str) -> str | None:
    """safe | loopback | private | public, or None when not an address."""
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if any(ip in net for net in _SAFE_NETS) or ip.is_unspecified:
        return "safe"
    if ip.is_loopback:
        return "loopback"
    if any(ip in net for net in _SHARED_NETS):
        return "private"
    if ip.is_private or ip.is_link_local or ip.is_reserved:
        return "private"
    return "public"


def scan_text(text: str) -> list[Finding]:
    findings: list[Finding] = []
    for number, line in enumerate(text.splitlines(), start=1):
        for match in _MAPPED_V4.finditer(line):
            verdict = classify_ip(match.group(1))
            if verdict in ("public", "private"):
                findings.append(Finding(f"{verdict}-ip", "fail", number))
        for match in _IP_TOKEN.finditer(line):
            start = match.start(1)
            before = line[start - 1] if start else ""
            before2 = line[start - 2] if start >= 2 else ""
            # Version context (Chrome/131.0.0.0) has one slash; a URL has two.
            if before == "/" and before2 != "/":
                continue
            verdict = classify_ip(match.group(1))
            if verdict in ("public", "private"):
                findings.append(Finding(f"{verdict}-ip", "fail", number))
        if _MAC.search(line):
            findings.append(Finding("mac-address", "fail", number))
        for match in _EMAIL.finditer(line):
            address = match.group(0).lower()
            domain = address.rsplit("@", 1)[-1]
            labels = domain.split(".")
            reserved = (
                labels[-1] in ("test", "invalid", "localhost", "example")
                or ".".join(labels[-2:]) in ("example.com", "example.net", "example.org")
            )
            if reserved:
                continue
            if address.startswith("noreply@") or domain.startswith("noreply."):
                continue
            if domain.endswith((".png", ".jpg", ".svg", ".webp", ".gif")):
                continue
            findings.append(Finding("email", "fail", number))
        if _HOME_PATH.search(line):
            findings.append(Finding("home-path", "fail", number))
        if _CHECKOUT_PATH.search(line):
            findings.append(Finding("checkout-path", "warn", number))
        if _INTERNAL_HOST.search(line.lower()):
            findings.append(Finding("internal-hostname", "fail", number))
        for category, pattern in _SECRETS:
            if pattern.search(line):
                findings.append(Finding(category, "fail", number))
    return findings


def failing(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.severity == "fail"]
