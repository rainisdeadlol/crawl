"""One SSRF authority for every acquisition lane.

String-only host checks miss IPv4 alias literals (``0x7f000001``, ``127.1``,
``2130706433``) and wildcard-DNS names that resolve to private addresses.
This module canonicalizes both forms and resolves names before deciding. It is
the only place that decides whether a target is public, so schema validation,
HTTP, archives, discovery and browser targets cannot disagree.
"""
from __future__ import annotations

import ipaddress
import re
import socket
import time
from urllib.parse import unquote, urlsplit

_LOCAL_NAMES = frozenset({"localhost", ""})
# RFC 2606 names are reserved and never resolve, so there is no address for an
# attacker to point at; they stay eligible for offline fixture use.
_RESERVED_SUFFIXES = (".test", ".example", ".invalid")
# getaddrinfo does not expose the record TTL, so the caller-owned cache holds
# a positive answer for a fixed window. Short enough that a moved host is
# caught within a monitor run, long enough to collapse a frontier's repeats.
_DNS_CACHE_TTL_S = 300.0


def _lookup(
    host: str, cache: dict[str, tuple[float, tuple[str, ...]]] | None
) -> list[str]:
    """Addresses for host from the caller's cache or the OS resolver.

    Only a positive answer is cached. An empty or failed lookup is the
    resolver saying "I do not know", which is a transient condition and must
    be retried on the next guard call instead of pinned for five minutes.
    """
    if cache is not None:
        entry = cache.get(host)
        if entry is not None:
            expires_at, addresses = entry
            if time.monotonic() < expires_at:
                return list(addresses)
            cache.pop(host, None)
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    addresses = [str(info[4][0]) for info in infos]
    if cache is not None and addresses:
        cache[host] = (time.monotonic() + _DNS_CACHE_TTL_S, tuple(addresses))
    return addresses


def _is_reserved_name(host: str) -> bool:
    return any(
        host == suffix.removeprefix(".") or host.endswith(suffix)
        for suffix in _RESERVED_SUFFIXES
    )


def _canonical_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse a literal, including inet_aton's hex/octal/short forms."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    # inet_aton accepts 0x7f000001, 0177.0.0.1, 127.1 and 2130706433.
    try:
        packed = socket.inet_aton(host)
    except OSError:
        return None
    return ipaddress.IPv4Address(packed)


def _tunnel_embedded_ipv4(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | None:
    """The IPv4 an IPv6 transition mechanism embeds, when one is present.

    NAT64 (``64:ff9b::/96``) is the one ``ipaddress`` does not unwrap: it has
    no property for the prefix and reads it as global, so a literal like
    ``64:ff9b::7f00:1`` (loopback) passes ``is_global``. IPv4-mapped, 6to4 and
    Teredo are already handled by ``ipaddress`` itself (probed 2026-12-27).
    """
    if not isinstance(address, ipaddress.IPv6Address):
        return None
    packed = address.packed
    if packed[:12] == b"\x00\x64\xff\x9b" + b"\x00" * 8:
        return ipaddress.IPv4Address(packed[12:16])
    return None


def is_public_host(
    host: str,
    *,
    resolve: bool = True,
    cache: dict[str, tuple[float, tuple[str, ...]]] | None = None,
) -> bool:
    """True only when the target is a public IP or a name resolving to one.

    ``resolve=False`` is for offline validation where DNS is unavailable; the
    literal checks still apply. Any resolved private address rejects the name.
    Reserved names (RFC 2606) are accepted without a lookup because they can
    never resolve. ``cache`` is a caller-owned TTL dict, never module state.
    """
    host = host.lower().strip("[]").rstrip(".")
    if host in _LOCAL_NAMES or host.endswith(".localhost"):
        return False
    literal = _canonical_ip(host)
    if literal is not None:
        embedded = _tunnel_embedded_ipv4(literal)
        if embedded is not None:
            return embedded.is_global
        return literal.is_global
    if not resolve or _is_reserved_name(host):
        return True
    try:
        addresses = _lookup(host, cache)
    except (OSError, UnicodeError):
        return False
    if not addresses:
        return False
    for address in addresses:
        try:
            parsed = ipaddress.ip_address(address.split("%", 1)[0])
        except ValueError:
            return False
        embedded = _tunnel_embedded_ipv4(parsed)
        if embedded is not None:
            parsed = embedded
        if not parsed.is_global:
            return False
    return True


def is_public_url(url: str, *, resolve: bool = True) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    return is_public_host(parts.hostname, resolve=resolve)


def dns_lookup_failed(
    host: str, *, cache: dict[str, tuple[float, tuple[str, ...]]] | None = None
) -> bool:
    """True only when a non-reserved name has no DNS answer.

    NXDOMAIN is a transport failure, not evidence that the name points at a
    private address. Reserved names are accepted without a lookup.
    """
    host = host.lower().strip("[]").rstrip(".")
    if host in _LOCAL_NAMES or host.endswith(".localhost"):
        return False
    if _canonical_ip(host) is not None or _is_reserved_name(host):
        return False
    try:
        addresses = _lookup(host, cache)
    except (OSError, UnicodeError):
        return True
    return not addresses


_URLDEFENSE_HOSTS = frozenset({"urldefense.com", "urldefense.proofpoint.com"})
_URLDEFENSE_V3 = re.compile(r"^/v3/__(https?://.+?)__;")


def unwrap_urldefense(url: str) -> str | None:
    """Return the embedded public URL from a URLDefense v3 wrapper."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in _URLDEFENSE_HOSTS:
        return None
    match = _URLDEFENSE_V3.match(unquote(parts.path))
    if match is None:
        return None
    target = match.group(1)
    return target if is_public_url(target) else None
