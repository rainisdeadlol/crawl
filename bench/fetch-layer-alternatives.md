# Fetch-layer alternatives (curl_cffi replacements)

Investigated 2026-12-16. Scope: five fetch-layer options for /crawl, whether any
beats curl_cffi while keeping Chrome TLS impersonation parity (chrome131-grade
TLS+HTTP/2+header fingerprints). Method: GitHub API source reads (`gh api`),
PyPI wheel listings, and live probes against tls.peet.ws (raw ClientHello and
/api/all), all seconds-scale; no multi-minute benchmarks. License gate applied:
Apache-2.0/MIT/BSD-3/ISC/MPL-2.0 only.

Verified baseline: /crawl `.venv` has curl_cffi 0.17.0; PyPI latest stable is
0.17.1 (2026-12-09), beta 0.17.2b1 (2026-12-11) adds Chrome 154 + Firefox 160.
Ladder in force: `CRAWL_IMPERSONATE` default `chrome131`, `_SHAPE_LADDER =
("chrome152", "firefox135")` (seattletimes: chrome131 -> 405, chrome152 ->
200, measured 2026-12-10).

## Verdict table

| repo | verdict | reason (one line) |
|---|---|---|
| rnet (0x676e67/rnet) | REJECT | repo renamed; PyPI `rnet` 2.4.2 stale since 2025-08, successor is `wreq` |
| primp (deedy5/primp) | REJECT | impersonation coverage starts at chrome_144: no chrome131, no firefox135, fails the ladder |
| impit (apify/impit) | REJECT | chrome152 missing (151->155 gap); chrome131 HTTP/2 settings fingerprint deviates from canonical |
| Scrapling (D4Vinci/Scrapling) | REJECT | Fetcher/AsyncFetcher are literal curl_cffi wrappers; nothing to integrate or steal |
| curl_cffi (incumbent) | STAY | only option with canonical chrome131 JA3 + Akamai fingerprint + full ladder coverage |

## 1. rnet (0x676e67/rnet) — REJECT

Repo state verified 2026-12-16: the repo has been renamed. `github.com/0x676e67/rnet`
now serves the wreq-python README ("# wreq", wheels from python.wreq.org, repo
links to 0x676e67/wreq-python). PyPI `rnet` is 2.4.2, uploaded 2025-08-02, dead
since. The live successor is PyPI `wreq` 0.13.1 (2026-12-11), requires-python
>=3.11, Apache-2.0, cp314 + cp314t wheels present (verified via PyPI JSON).

wreq itself: async + blocking `Client` over BoringSSL, 100+ device emulation
profiles, Chrome100-154 + Firefox109-152 (docs verified). Parity probes against
tls.peet.ws with `Emulation.Chrome131`:

- Spec-sorted JA3: identical to curl_cffi chrome131 (verified by parsing raw
  ClientHello from /api/raw; both produce
  `771.4865-...-53.0-5-10-11-13-16-18-23-27-35-43-45-51-17513-65037-65281.4588-29-23-24.1-0`).
- UA: identical (`Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) ... Chrome/131.0.0.0`).
- Akamai HTTP/2 fingerprint + hash: identical
  (`1:65536;2:0;4:6291456;6:262144|15663105|0|m,a,s,p`, hash
  `52d84b11737d980aef856699f885ca86`).
- Deviation: raw wire extension order differs from curl-impersonate's captured
  chrome131 (wreq sends 65037-16-0-43-23-45-35-13-18-11-5-65281-51-27-10-17513
  vs curl_cffi's 11-51-5-18-65037-45-16-13-35-0-27-23-65281-43-17513-10).
  JA3/JA4_r sort extensions, so this is invisible to those fingerprints; it is
  visible only to origins doing deep ClientHello wire inspection. curl_cffi's
  chrome131 is the one that matches the canonical Chrome 131 wire order.

Speed: wreq's own benchmark suite (their harness, warm local HTTP/2, 1KiB,
2000 sequential, median of 11, 2026-10-03) shows wreq ~26-28k req/s vs
curl_cffi ~6k req/s on their workload; impit's comparison table (2026-12-01)
shows rnet 3806 vs curl_cffi 2665 req/s. Both are vendor-run, warm-local,
throughput-bench style: indicative only. /crawl's fetch is network-bound
(4.6-28 ms per fetch, warm crawl 60 ms for a 50 KB page; extraction dominates).
My micro-probe (example.com, 8 sequential requests, warm session, this machine):
curl_cffi 37.2 ms median, wreq 36.7 ms median — within noise.

Verdict REJECT for now. wreq is the designated flip-candidate (see STAY/LEAVE
below): the only other option with full ladder coverage (Chrome131/152/154,
Firefox135), identical JA3/Akamai fingerprints, Apache-2.0, 3.14 wheels, and
active maintenance. But no measured advantage on /crawl's actual network-bound
workload, plus a real port cost: SessionPool (curl_cffi is one curl handle per
session; wreq is a real pooled Client), CurlError code mapping, streaming
semantics (`aiter_content`, `aclose`), and request_shape interplay would all
need rework for zero measured speedup.

## 2. primp (deedy5/primp) — REJECT

MIT, v2.0.2 (2026-12-02), actively maintained, cp314 + cp314t wheels
(verified via PyPI JSON). Rust rquest-lineage client, Python + Rust crates,
with a pyo3-bridged async client (async/ modules in crates/primp-python/src/,
tokio runtime). Impersonation profile list from
crates/primp-python/src/impersonate.rs (verified): chrome_144 through chrome_158,
firefox_140 through firefox_153, safari, edge, opera, random.

Hard fail: primp has no chrome_131 and no firefox_135. /crawl's default target
(chrome131) and ladder fallback (firefox135) are both unavailable; its lowest
Chrome is chrome_144. Speed champion in impit's benchmark table (3927 req/s
vs curl_cffi 2665, warm local) is irrelevant when the client cannot emit the
tested winning shape. A client that cannot do chrome131 cannot replace curl_cffi
for /crawl, full stop.

## 3. impit (apify/impit) — REJECT

Apache-2.0, active: pushed 2026-12-16 (today), releases py-0.15.4 (2026-12-02)
and js-0.14.10 (2026-12-08), 673 stars. Python bindings verified working:
`impit.Client(browser="chrome131")` and `impit.AsyncClient` both fetched
example.com with HTTP 200 (live probe). Fingerprint list from
impit-python/src/fingerprint.rs (verified): chrome100-125, chrome131, chrome136,
chrome142, chrome151, chrome155-157, firefox128-158, okhttp variants, ios18.

Parity probes against tls.peet.ws:

- Spec-sorted JA3: identical to curl_cffi chrome131.
- UA: identical.
- Akamai HTTP/2 fingerprint: deviates. impit chrome131 sends
  `1:65536;2:0;4:6291456;5:16384;6:262144|...` (extra setting 5 = MAX_FRAME_SIZE
  16384); canonical Chrome 131 (and curl_cffi) send `1:65536;2:0;4:6291456;6:262144|...`.
- Raw extension order also differs (65281 first).

Hard fail: no chrome152 (151 then 155). The ladder's first fallback target is
unavailable. Ecosystem signal (Apify's own migration path away from
got-scraping is impit) is recorded and gives impit
weight, but it does not override the coverage + HTTP/2 fingerprint gaps.

## 4. Scrapling (D4Vinci/Scrapling) — REJECT

BSD-3-Clause (gate passes), 109,539 stars, v0.5.4 (2026-12-13), active. Source
read: scrapling/fetchers/requests.py docstrings state Fetcher and AsyncFetcher
are "based on curl_cffi" — the fetcher layer is a curl_cffi wrapper (BaseFetcher
in scrapling/engines/toolbelt/custom.py, add Response.parse(), .markdown(),
follow(), status text). StealthyFetcher is a real-browser lane built on
patchright (Playwright fork), a different tier entirely (seconds per page,
browser fingerprint, not TLS impersonation).

Nothing to integrate (same transport, different API surface around it) and
nothing to steal for the fetch layer: /crawl already has proxy support
(proxy_client_kwargs), host-specific header overrides (request_shape.py), and
SSRF guarding. The toolbelt's ProxyRotator is generic rotation, not transport
parity. What Scrapling validates is the substrate: curl_cffi is the de facto
standard underneath a 109k-star scraping framework.

## 5. curl_cffi (lexiforest/curl_cffi, incumbent) — STAY

Current state verified 2026-12-16:

- Version: .venv has 0.17.0; PyPI stable 0.17.1 (2026-12-09), beta 0.17.2b1
  (2026-12-11) adding Chrome 154 + Firefox 160. Maintenance: commits every few
  days, 7,014 stars, MIT.
- Impersonation targets (BrowserType list, installed 0.17.0): chrome99-152
  including chrome131 and chrome152, firefox133/135/144/147/153/154/155, safari,
  edge. Full ladder coverage: chrome131 (default), chrome152, firefox135 all
  present.
- Chrome 131 fingerprint verified canonical: spec-sorted JA3 matches the JA3
  database entry, wire extension order matches the captured Chrome 131 order,
  Akamai HTTP/2 fingerprint matches canonical Chrome 131 exactly.
- 3.14 support: cp314 + cp314t wheels on PyPI (verified; 0.17.0 runs in the
  crawl venv on 3.14.11).
- License: MIT.

Known gaps (not blockers): AsyncSession is one curl handle, so concurrent
requests on one session lose per-request timeouts (worked around by
SessionPool in crawl/adapters/http.py, sized MAX_WORKERS * 2); py3.10+ API
shape is non-requests-standard (response.aclose, aiter_content). 56 open
issues, none blocking this use.

## STAY/LEAVE

**STAY.** No candidate beats curl_cffi while keeping impersonation parity.
wreq is the only close runner (full ladder, identical JA3 + Akamai fingerprints,
active, Apache-2.0) but offers no measured speed advantage on /crawl's
network-bound workload (37.2 vs 36.7 ms median, 8 runs, example.com) and its
raw chrome131 wire order does not match canonical Chrome. impit deviates on the
HTTP/2 settings fingerprint and lacks chrome152. primp lacks the default
target entirely. Scrapling is curl_cffi in a wrapper.

What would flip this (concrete evidence, not vibes):

1. wreq passing /crawl's own crawl battery — the seattletimes shape ladder
   (chrome131 -> 405, chrome152 -> 200, firefox135 -> 200) plus a wall-rate
   comparison — with equal or better pass rate, AND
2. a measured >2x client-side throughput gain on /crawl's actual targets at
   /crawl's concurrency (warm crawl 60 ms / 50 KB; fetch 4.6-28 ms, extraction
   dominates), AND
3. the port cost (SessionPool semantics, CurlError mapping, streaming) paid off
   by that measurement.

curl_cffi itself would also flip the decision if it stalled on profile
releases (evidence today says otherwise: it is shipping Chrome 154/Firefox 160
while stable Chrome is at 151, roughly six months ahead).
