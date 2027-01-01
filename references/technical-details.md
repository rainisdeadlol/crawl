# Technical details

## Result shape

The CLI prints one JSON object per URL, one per line (abridged; `--mode full`
prints every field):

```json
{
  "url": "https://example.com",
  "status": "ok",
  "fields": {
    "title": "Example Domain",
    "text": "Example Domain This domain is for use in illustrative examples...",
    "markdown": "# Example Domain\n\n...",
    "links": [],
    "images": [],
    "iframes": [],
    "citations": [],
    "json_ld": [],
    "tables": [],
    "page_type": "static",
    "http_status": 200
  },
  "errors": []
}
```

`status` is `ok` or `error`. A failed row has empty `fields` and a non-empty `errors` list. Exit code is 0 only when every URL succeeds.

## CLI flags

| Flag | Use |
|---|---|
| `--workers N` | Worker processes for a URL list. Default is 4. |
| `--worker-mode fresh\|persistent` | Retire a worker after each URL, or reuse it up to the recycle ceiling. |
| `--cache-mode bypass\|read_write\|hit_only\|miss_only` | Cache behavior. Use `bypass` for fresh extraction. |
| `--deadline SECONDS` | Per-URL budget, capped by the configured ceiling. |
| `--frontier N` | Treat one URL as a seed and crawl up to N URLs. Same-origin and bounded. |
| `--depth N` | With `--frontier`: follow links found in crawled pages for N more rounds. Same-origin, robots-gated, still capped at N URLs. |
| `--allow-local-fixture` | Permit loopback and private addresses. Tests only. |
| `--mode full\|content\|structured\|metadata\|changes\|digest` | Smallest useful output shape per task. |
| `--no-retry` | Disable the automatic second attempt for unusable rows. |
| `--version` | Print `crawl <version>` and exit. |
| `--config PATH` | Configuration file; search paths and rules below. |
| `--print-config` | Print the effective configuration with source tags, secrets redacted, and exit. |
| `--check-config` | Validate the configuration and exit; nonzero on errors, warnings on stderr. |
| `--enhanced` | Authorize third-party enrichment lanes (each sends the target URL to its service); a lane can still be switched off by its own `CRAWL_*` variable. |

### Configuration file

`crawl.toml` resolves as: CLI flags, then environment variables, then the
file, then defaults. The file is found at `./crawl.toml` first, then
`~/.config/crawl/config.toml` (`XDG_CONFIG_HOME` respected); `--config PATH`
overrides both and the first file found wins. Sections are tables named after
the key prefix: `[crawl]`, `[cache]`, `[network]`, `[browser]`,
`[recovery]`, `[consent]`, `[providers]`, `[extraction]`, `[render]`,
`[transport]`, `[diagnostics]`, `[social]`. Unknown keys and non-table
sections are configuration errors reported by `--check-config`. Booleans accept
only `1`/`true` and `0`/`false`.

A run reads the file for the settings wired through the config layer: the
worker count, the cache directory and the extraction switches
(`CRAWL_NO_MARKDOWN`, `CRAWL_OVERLAP_DOM`,
`CRAWL_DISABLE_GC`, `CRAWL_COLLAPSE_C`, `CRAWL_CONTENT_REGION_C`). An unset
environment switch takes the file's value; the other settings read the
environment directly and stay env-only for now (the roadmap tracks them).

```toml
# crawl.toml
[cache]
dir = "/var/cache/crawl"

[extraction]
no_markdown = true
```

```bash
crawl --check-config && crawl --print-config
```

The default cache directory is `$TMPDIR/crawl-cache` (`CRAWL_CACHE_DIR` to
move it).

## Request fields

`CrawlRequest` requires `schema_version=1`, a URL, and a `request_id` of 1 to
128 characters; anything else fails validation. Optional fields:

- `cache_mode`: same values as the CLI flag.
- `deadline_s`: must be greater than 0 and within the configured ceiling.
- `allow_local_fixture`: tests only.
- `query`: enables BM25 block focus for query-specific extraction.

## Fields worth checking

- `text`: primary extraction result.
- `markdown`: Markdown rendering of the same content.
- `title`: page title.
- `links`, `images`, `iframes`, `citations`: structured lists, capped in size.
- `tables`: extracted tables.
- `structured_data`: JSON-LD, microdata and route-data structured values.
- `page_type`: the content classifier's verdict: `static` (default),
  `article`, `document`, `documentation`, `ecommerce`, `forum`, `github`,
  `image`, `maps`, `pdf`, `pricing`, `search`, `structured`, `youtube`.
- `http_status`: final HTTP status.
- `archive_source`, `archived`, `archive_timestamp`: set only for archived
  results.
- `render_error`: diagnostic detail when a render attempt failed (for
  example, the browser is not installed). A static result needs no recovery;
  pages that did not need a render have no `render_error`.
- `social_profile`: on recognized social profile URLs (GitHub, GitLab,
  Codeberg, Bluesky, Mastodon, Telegram, X, TikTok, Instagram), the
  provenance-bound profile row; every field carries its value, source
  endpoint, HTTP status and parser key. `social_profile_error` replaces it
  when the lane itself crashed.

An HTTP 200 with no usable text anywhere is reported as an error. Do not treat it as an empty successful page.

## Optional render engines

The default engine is `patchright` (full chromium, launched headless),
installed by `patchright install chromium`: the full browser build leaves
three fewer detection tells than the headless-only shell. Other engines are
opt-in:

- `headless-shell` (Playwright's chromium-headless-shell, headless-only,
  ~0.9s faster per launch) with `engine="headless-shell"`.
- `clearcote` is a bring-your-own engine: no download is provided. Place a
  Chromium build you trust at `~/.local/share/crawl/clearcote/chrome`,
  verifying it against whatever source you obtained it from, and select it
  with `engine="clearcote"`.

## Access levels

What the anti-bot story actually is, level by level:

| Level | What it does | Default | Evidence |
|---|---|---|---|
| Browser-grade client | Chrome's TLS and HTTP shape via curl_cffi (`CRAWL_IMPERSONATE` picks the shape) | on | the shipped default |
| Browser render | a real browser for JS shells and challenge pages (patchright by default) | on when a page needs it | the render trigger |
| Desktop browser lane | attaches to YOUR running Chromium over raw CDP (`CRAWL_DESKTOP_CDP=<port>`) when a headless render is still a wall | off | measured: AWS WAF refused headless Chrome on two different IPs, a real headed browser passed untouched |
| Third-party recovery | sends the target URL to an opt-in service (keenable, Bing snippets, keyless Firecrawl) under `--enhanced` | off | each lane has its own switch |
| Managed anti-bot, paid proxies, CAPTCHA services | commercial evasion | out of scope | the project does not depend on them; paid paths are your own configuration |

A "stealth mode" switch is not a product feature: the measured ceiling says the deciding signal is the browser's identity, not a flag set. The default already does the legitimate part of it (honest TLS shape, real render, no automation tells); the rest is evasion.

## Environment

Rule of thumb: product switches live on the CLI (`--mode`, `--enhanced`); environment variables are for deployment (paths, endpoints,
credentials, kill switches). Every name read by the code is registered in
`crawl/appconfig.py`, and a test fails when the two drift apart.

| Variable | Effect |
|---|---|
| `CRAWL_CACHE_DIR` | Cache directory (default `$TMPDIR/crawl-cache`) |
| `CRAWL_ARCHIVE_TODAY=1` | Enable archive.today recovery |
| `CRAWL_CC_REPLAY=1` | Enable Common Crawl WARC recovery |
| `CRAWL_FIRECRAWL=1` | Enable self-hosted Firecrawl recovery |
| `CRAWL_FIRECRAWL_URL` | Firecrawl endpoint, default `http://localhost:3002` |
| `CRAWL_FIRECRAWL_API_KEY` | Optional Firecrawl key |
| `CRAWL_PROXY_URL` | Proxy URL |
| `CRAWL_FLARESOLVERR_URL` | FlareSolverr endpoint for the hostile-page last resort (default `http://127.0.0.1:8191`) |
| `CRAWL_IMPERSONATE` | Client TLS/HTTP shape: any curl_cffi browser target (default `chrome131`); an unknown name fails the first fetch with a typed error. A 403 or 405 retries once with the next shape in a short ladder (newest Chrome, then Firefox), charged to the same host bucket |
| `CRAWL_BROWSER_NO_SANDBOX=1` | Last-resort sandbox escape for constrained containers |
| `CRAWL_CACHE_ZSTD=0` | Disable cache compression |
| `CRAWL_FRESH_ONLY=1` | Fetch fresh, never replay from cache; cannot be combined with `CRAWL_ARCHIVE_TODAY=1` |
| `CRAWL_TEXT_CAP_CHARS=N` | Cap extracted text at N characters (default 250000) |
| `CRAWL_WMB_MD_MODE=official_h2t` | WebMainBench-canonical markdown (trafilatura HTML through html2text; requires the `[wmb]` extra); `no_links` runs the shipped renderer with links off |
| `CRAWL_NO_TRANSPORT_RETRY=1` | Disable transport-level retries (default 2) |
| `CRAWL_HEDGE=0` | Disable hedged reads |
| `CRAWL_OVERLAP_DOM=0` | Disable the DOM work overlapping the extraction (restores serial order) |
| `CRAWL_COLLAPSE_C=0` | Kill switch for the C repeated-region collapse accelerator |
| `CRAWL_CONTENT_REGION_C=0` | Kill switch for the C content-region accelerator |
| `CRAWL_BLOCKS_MEMO=0` | Disable the per-element XPath memo (recomputes each candidate's string value per pass; byte-identical output, slower) |
| `CRAWL_FLOOR_COPY=1` | Restore the deepcopy + drop_tree boundary copy before extraction (the default no-copy path hands the document through unmutated; byte-identical output) |
| `CRAWL_DISABLE_GC=0` | Keep the cyclic GC enabled during the extraction body |
| `CRAWL_NO_MARKDOWN=1` | Skip the markdown surface (empty field); the second extraction pass is ~25% of large-page CPU, text and every other field are unchanged |
| `CRAWL_RAW_HTML=1` | Opt-in `fields["raw_html"]`, the fetched body verbatim (off by default) |
| `CRAWL_LOOP_DEBUG=1` | Run the event loop in debug mode; slow callbacks (100 ms threshold) are logged |
| `CRAWL_WREQ_SOCKET` | Path of a running wreqd sidecar (a Rust Chrome-shaped fetch daemon): when set and the socket is alive, fetches go through it; any failure falls back to curl_cffi |
| `CRAWL_DAEMON=0` | Kill switch: the thin CLI never forwards to a live `crawl serve` daemon (default: forward when the socket is alive) |
| `CRAWL_DAEMON_SOCKET` | Override the daemon unix-socket path (default `$XDG_RUNTIME_DIR/crawl-daemon.sock`) |
| `CRAWL_BROWSER_DAEMON=1` | Opt-in: `crawl serve` holds one warm browser across requests; JS-shell crawls skip the ~1.1 s launch after the first. Fresh context per render, so cookies/storage never carry between crawls |
| `CRAWL_SEE=0` | Disable structured e-commerce extraction: without it, commerce pages gain a `fields["see"]` product list with per-field provenance; non-commerce pages pay only a raw-bytes prescreen |
| `CRAWL_CACHE_MEM=0` | Disable the in-process hot LRU in front of the disk cache (64 entries, 512 KB body cap); the cache port is also memoized per directory either way |
| `CRAWL_RENDER_WAIT=networkidle` | Wait for the browser's own network-idle detection on a render instead of the default bounded settle (still bounded by the deadline) |
| `CRAWL_OCR_MAX_PAGES` | OCR page cap per PDF (default 10, clamped >= 1) |
| `CRAWL_OCR_DPI` | OCR render resolution (default 200, clamped 72-600) |
| `CRAWL_DESKTOP_CDP=<port>` | Opt-in render through an already-running Chromium browser on that `--remote-debugging-port`, tried only when the headless render is still a challenge. It drives one existing tab and restores it; never launches a browser |
| `CRAWL_TREE_EXTRACT=listing\|service\|all` | Experimental ContentTree slices (default off): structure-gated repeated-item / section aggregation. Measured below the promotion gate, see the commit record |
| `CRAWL_SOCIAL_<PLATFORM>=0` | Per-platform kill switch for the social adapters (X, TIKTOK, INSTAGRAM, TELEGRAM, MASTODON, BLUESKY, GITLAB, CODEBERG); each is free and keyless by default, a switch disables its branch before any request |
| `CRAWL_PDF_INSPECTOR=0` | Kill switch for the scanned-page classifier |
| `CRAWL_ENHANCED=1` | Authorize third-party enrichment lanes (same as `--enhanced`); each lane can still be switched off |
| `CRAWL_FIRECRAWL_KEYLESS` | Keyless Firecrawl switch: on under enhanced consent, `=0` disables; the target URL is sent to api.firecrawl.dev |
| `CRAWL_KEENABLE_PUBLIC` | keenable.ai switch: on under enhanced consent, `=0` disables; the target URL is sent to api.keenable.ai |
| `CRAWL_BING_NEWS_SNIPPET` | Bing news-snippet switch: on under enhanced consent, `=0` disables; the target URL is sent to Bing |
| `CRAWL_FORGE_ARCHIVE=N` | Archive budget per forge host (default 1; 0 disables) |

Wayback is on by default. archive.today, Common Crawl, Firecrawl, keenable.ai,
Bing snippets, and keyless Firecrawl are opt-in and best-effort; enabling a
third-party lane sends your target URL to that service. A missing page can go
through the ladder in that order.

## Archive labels

An archived result is never a live result. Check:

```python
fields.get("archived")
fields.get("archive_source")
fields.get("archive_timestamp")
fields.get("archive_url")
```

Report the archive source and timestamp in the final answer.

## Limits

- The frontier is same-origin and bounded by `--frontier`; `--depth` only adds link-following rounds.
- A JavaScript-shell page gets one bounded browser render.
- PDF OCR is capped at 10 pages at 200 dpi.
- The per-hop SSRF guard covers the main fetch path and discovery. The
  site-specific and third-party recovery lanes perform their own fetches and
  follow redirects without re-applying the hop guard.
- No paid proxy, CAPTCHA service, or credential bypass is used.
