# Security policy

## Supported versions

| Version | Supported |
|---|---|
| 0.2.x | yes |
| 0.1.x | yes |

## Reporting a vulnerability

Use GitHub's private vulnerability reporting: on this repository choose
Security -> Report a vulnerability. Reports stay private until a fix ships.

Include the crawl version, the affected surface (CLI, Python API, fetcher,
renderer, extractor, archive replay, PDF/OCR parsing, browser launcher), and
a minimal reproducer. An offline fixture in the style of tests/ is ideal.

## Scope

crawl processes untrusted web content. Reports that a documented guard can be
bypassed (per-hop SSRF guard, response and decompression size caps, archive
replay validation, launcher process-group handling) are security bugs, not
feature requests.

## Known limitation: DNS re-check race

The per-hop SSRF guard resolves a hostname, blocks private addresses, and
then the transport connects. DNS can return a different address between the
check and the connection (a "DNS rebinding" race), and the guarded check
cannot see it. The window is small and requires an attacker-controlled DNS
server, but it exists. Closing it means pinning the checked address into the
connection itself, which is on the roadmap. Until then, treat this as a
documented limitation rather than an unknown bug.

## Responsible use

crawl is a technical capability, not a permission grant. Respect the target
site's terms, robots.txt, rate limits, and applicable law. Do not use crawl
to reach content or systems you are not authorized to access.
