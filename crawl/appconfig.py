"""Layered configuration: CLI > env > crawl.toml > defaults.

The merge powers --print-config and --check-config, and the crawl path reads
crawl.toml through `value()` (the cache directory), `env_flag()` (the
extraction switches) and the CLI's worker-count lookup. Call sites that
still read os.environ directly stay env-only for now.

Boolean convention (one for every variable): 1/true -> True, 0/false -> False,
anything else is a configuration error reported by --check-config.
"""
from __future__ import annotations

import os
import tomllib
from pathlib import Path
from types import MappingProxyType

_TRUE = frozenset({"1", "true"})
_FALSE = frozenset({"0", "false"})

# key -> (env var | None, parser, default).
# Parsers: bool, int, float, str, plus three special forms:
#   "no_retry"    CRAWL_NO_TRANSPORT_RETRY=1 -> transport_retries = 0
#   "not_sandbox" CRAWL_BROWSER_NO_SANDBOX=1 -> sandbox = False
#   "not_zero"    any value of "0" disables; unset or anything else enables
SCHEMA = MappingProxyType({
    # run shape (the three keys the run path applies; everything else a run
    # takes from CLI flags or env vars - challenger r2 F7: keys with no env
    # var and no reader were accepted, printed, and silently ignored)
    "crawl.deadline_s": (None, float, 45.0),
    "crawl.workers": (None, int, 4),
    "crawl.worker_mode": (None, str, "persistent"),
    # cache
    "cache.dir": ("CRAWL_CACHE_DIR", str, ""),
    "cache.zstd": ("CRAWL_CACHE_ZSTD", bool, True),
    # F.3 hot tier: CRAWL_CACHE_MEM=0 disables the in-process LRU in front
    # of the disk rows (default on; 64 entries, 512 KB body cap).
    "cache.mem": ("CRAWL_CACHE_MEM", bool, True),
    # network
    "network.proxy_url": ("CRAWL_PROXY_URL", str, ""),
    "network.impersonate": ("CRAWL_IMPERSONATE", str, "chrome131"),
    "network.hedge": ("CRAWL_HEDGE", bool, True),
    "network.transport_retries": ("CRAWL_NO_TRANSPORT_RETRY", "no_retry", 2),
    # browser
    "browser.sandbox": ("CRAWL_BROWSER_NO_SANDBOX", "not_sandbox", True),
    # O13 daemon-held browser: one launcher per process, reused across
    # requests. CRAWL_BROWSER_DAEMON=1 opts in; the default keeps the
    # per-crawl launch lifecycle.
    "browser.daemon": ("CRAWL_BROWSER_DAEMON", bool, False),
    # SEE (structured e-commerce extraction): CRAWL_SEE=0 disables the hook;
    # the default enriches commerce pages with a `see` field.
    "extraction.see": ("CRAWL_SEE", bool, True),
    # recovery
    "recovery.fresh_only": ("CRAWL_FRESH_ONLY", bool, False),
    "recovery.archive_today": ("CRAWL_ARCHIVE_TODAY", bool, False),
    "recovery.common_crawl": ("CRAWL_CC_REPLAY", bool, False),
    "recovery.firecrawl": ("CRAWL_FIRECRAWL", bool, False),
    "recovery.firecrawl_keyless": ("CRAWL_FIRECRAWL_KEYLESS", bool, False),
    "recovery.keenable_public": ("CRAWL_KEENABLE_PUBLIC", bool, False),
    "recovery.bing_news_snippet": ("CRAWL_BING_NEWS_SNIPPET", bool, False),
    "consent.enhanced": ("CRAWL_ENHANCED", bool, False),
    "recovery.forge_archive_budget": ("CRAWL_FORGE_ARCHIVE", int, 1),
    # providers
    "providers.firecrawl.url": ("CRAWL_FIRECRAWL_URL", str, "http://localhost:3002"),
    "providers.firecrawl.api_key": ("CRAWL_FIRECRAWL_API_KEY", str, ""),
    "providers.flaresolverr.endpoint": ("CRAWL_FLARESOLVERR_URL", str, "http://127.0.0.1:8191"),
    # extraction
    "extraction.text_cap_chars": ("CRAWL_TEXT_CAP_CHARS", int, 250000),
    "extraction.tree": ("CRAWL_TREE_EXTRACT", str, ""),
    "render.desktop_cdp_port": ("CRAWL_DESKTOP_CDP", str, ""),
    "extraction.ocr_max_pages": ("CRAWL_OCR_MAX_PAGES", int, 10),
    "extraction.ocr_dpi": ("CRAWL_OCR_DPI", int, 200),
    # the render wait strategy: the bounded settle (default) or the browser's
    # own networkidle detection (opt-in; still bounded by the deadline)
    "extraction.render_wait": ("CRAWL_RENDER_WAIT", str, ""),
    "extraction.overlap_dom": ("CRAWL_OVERLAP_DOM", bool, True),
    # structured_blocks text materialization memo (reopening round): computes
    # each element's XPath string() value once per pass instead of a
    # re-walking C XPath per candidate (23.49x re-walk measured). Byte-identical
    # by construction; CRAWL_BLOCKS_MEMO=0 restores the per-candidate C call
    "extraction.blocks_memo": ("CRAWL_BLOCKS_MEMO", bool, True),
    # challenger round 2 F1: no-copy floor - the blocks walk reproduces the
    # drop_tree scope via the _NON_TEXT_TAGS guards, so the boundary document
    # is handed to _lxml_surface unmutated and the ~1 ms deepcopy disappears.
    # CRAWL_FLOOR_COPY=1 restores the deepcopy + drop_tree path.
    "extraction.floor_copy": ("CRAWL_FLOOR_COPY", bool, False),
    # the wreq fetch sidecar: a unix-socket path; set = the sidecar is preferred
    # when the socket is alive, unset = the curl_cffi path (the default)
    "transport.wreq_sidecar_socket": ("CRAWL_WREQ_SOCKET", str, ""),
    # persistent daemon: CRAWL_DAEMON=0 disables the thin CLI's forwarding to
    # a live `crawl serve`; CRAWL_DAEMON_SOCKET overrides the unix-socket
    # path for both the client and `serve` itself
    "cli.daemon": ("CRAWL_DAEMON", str, ""),
    "cli.daemon_socket": ("CRAWL_DAEMON_SOCKET", str, ""),
    # markdown surface: "default" is the shipped renderer with links;
    # official_h2t is WebMainBench's canonical protocol ([wmb] extra).
    "extraction.md_mode": ("CRAWL_WMB_MD_MODE", str, "default"),
    # Opt-in raw source in the result: a page's source can dwarf the
    # extracted content, so it never ships by default.
    "extraction.raw_html": ("CRAWL_RAW_HTML", bool, False),
    # Skip the markdown surface entirely (empty markdown field): the
    # second trafilatura pass is 25% of large-page CPU and markdown is an
    # output-only field - consumers who read text only opt in here.
    "extraction.no_markdown": ("CRAWL_NO_MARKDOWN", bool, False),
    # C accelerator for the repeated-region collapse (collapse_core.so);
    # default on when the .so is present, the Python path otherwise.
    "extraction.collapse_c": ("CRAWL_COLLAPSE_C", bool, True),
    # disable the cyclic GC during the extraction body (the allocation
    # storm makes generation pauses pure overhead); restored + collected
    # after each call
    "extraction.disable_gc": ("CRAWL_DISABLE_GC", bool, True),
    # C accelerator for the content-region summaries walk
    # (content_region_c.so); default on when the .so is present, the
    # Python scorer otherwise.
    "extraction.content_region_c": ("CRAWL_CONTENT_REGION_C", bool, True),
    # zuvloop's loop-instrumentation idea, taken as a debug flag: slow
    # callbacks (default threshold 100 ms) get logged when this is on.
    "diagnostics.loop_debug": ("CRAWL_LOOP_DEBUG", bool, False),
    "extraction.pdf_inspector": ("CRAWL_PDF_INSPECTOR", "not_zero", True),
    # social kill switches (one per platform)
    "social.instagram": ("CRAWL_SOCIAL_INSTAGRAM", bool, True),
    "social.tiktok": ("CRAWL_SOCIAL_TIKTOK", bool, True),
    "social.x": ("CRAWL_SOCIAL_X", bool, True),
    "social.codeberg": ("CRAWL_SOCIAL_CODEBERG", bool, True),
    "social.gitlab": ("CRAWL_SOCIAL_GITLAB", bool, True),
    "social.bluesky": ("CRAWL_SOCIAL_BLUESKY", bool, True),
    "social.mastodon": ("CRAWL_SOCIAL_MASTODON", bool, True),
    "social.telegram": ("CRAWL_SOCIAL_TELEGRAM", bool, True),
})

_SECRETS = frozenset({"providers.firecrawl.api_key"})

# Every env name the registry knows; the drift gate (tests/arch/test_env_registry.py)
# fails when code reads a CRAWL_* that is not here.
ENV_KEYS = frozenset(env for env, _, _ in SCHEMA.values() if env)


def _parse_bool(name: str, raw: str) -> bool:
    v = raw.strip().lower()
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    raise ValueError(f"{name}={raw!r} is not a boolean (use 1/0/true/false)")


_ENV_TO_KEY: dict[str, str] | None = None
_MERGED_CACHE: dict[str, tuple[object, str]] | None = None


def _env_key(name: str) -> str | None:
    global _ENV_TO_KEY
    if _ENV_TO_KEY is None:
        _ENV_TO_KEY = {spec[0]: key for key, spec in SCHEMA.items() if spec[0]}
    return _ENV_TO_KEY.get(name)


def _merged() -> dict[str, tuple[object, str]]:
    """The process-wide merged config (defaults < crawl.toml < env).

    Cached: env_flag is on hot paths and the config file does not change
    under a running process. Tests that change the environment or the file
    call reset_cache().
    """
    global _MERGED_CACHE
    if _MERGED_CACHE is None:
        _MERGED_CACHE = load()
    return _MERGED_CACHE


def value(name: str, default: object = None) -> object:
    """The merged-config value for an env name, so direct readers honor crawl.toml.

    Precedence stays CLI > env > file > default: the merged dict already has
    the env applied over the file, and an absent key falls back to the
    caller's default (or the raw environment).
    """
    raw = os.environ.get(name)
    if raw is not None:
        return raw
    key = _env_key(name)
    if key is not None:
        try:
            got, source = _merged().get(key, (None, ""))
        except (ValueError, OSError):
            got, source = None, ""
        if got is not None and str(source).startswith("file:"):
            return got
    return default


def merged_value(key: str, default: object = None) -> object:
    """The parser-applied merged value for a schema key (env > file > default).

    Unlike value(), this returns the SCHEMA's parsed state, not the raw
    environment string: the not_sandbox/not_zero/no_retry special forms are
    already inverted, so callers read the state itself (challenger r3 battery:
    browser.sandbox reads broke under the raw-string view).
    """
    try:
        got, _source = _merged().get(key, (None, ""))
    except (ValueError, OSError):
        return default
    return got if got is not None else default


def reset_cache() -> None:
    global _MERGED_CACHE
    _MERGED_CACHE = None


def env_flag(name: str, default: bool = False) -> bool:
    """One boolean convention for every switch: unset/empty = default, else 1/0/true/false.

    Use this instead of ad-hoc ``in (None, "", "0")`` checks so ``=false`` and
    ``=0`` mean the same thing in every lane. The environment wins, then the
    crawl.toml value for the same key (the file is a real input, not a
    --print-config preview), then the default.
    """
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        # the config file's value for this switch, when it names one
        key = _env_key(name)
        if key is not None:
            try:
                value, source = _merged().get(key, (None, ""))
            except (ValueError, OSError):
                value, source = None, ""
            if source.startswith("file:") and value is not None:
                if isinstance(value, bool):
                    return value
                return str(value).strip().lower() not in ("", "0", "false", "no", "off")
        return default
    return _parse_bool(name, raw)


def _env_value(key: str, spec: tuple[str | None, object, object],
               env: dict[str, str]) -> object:
    env_name, parser, default = spec
    if parser == "no_retry":
        return 0 if env.get(env_name or "", "") in _TRUE else default
    if parser == "not_sandbox":
        return False if env.get(env_name or "", "") in _TRUE else default
    if parser == "not_zero":
        return False if env.get(env_name or "", "") == "0" else default
    if parser is bool:
        return _parse_bool(env_name or key, env.get(env_name or "", ""))
    return parser(env.get(env_name or "", ""))


def load(config_path: str | None = None,
         cli_overrides: dict[str, object] | None = None,
         environ: dict[str, str] | None = None) -> dict[str, tuple[object, str]]:
    """Merge defaults < crawl.toml < environment < cli overrides.

    Returns key -> (value, source-tag). Never touches the process environment
    beyond the dict handed in, so tests can inject one.
    """
    env = dict(os.environ if environ is None else environ)
    merged: dict[str, tuple[object, str]] = {
        key: (spec[2], "default") for key, spec in SCHEMA.items()
    }

    candidates = [Path(config_path)] if config_path else [
        Path("crawl.toml"),
        Path(os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config"))
        / "crawl" / "config.toml",
    ]
    for candidate in candidates:
        if config_path and not candidate.is_file():
            # An explicitly named file is a user decision: absence is an
            # error, not a silent fall-through to defaults.
            raise ValueError(f"{config_path}: configuration file not found")
        if not candidate.is_file():
            continue
        source = str(candidate)
        file_values = tomllib.loads(candidate.read_text())

        def _flatten(prefix: str, values: dict) -> dict[str, object]:
            flat: dict[str, object] = {}
            for name, value in values.items():
                key = f"{prefix}.{name}" if prefix else name
                if isinstance(value, dict):
                    flat.update(_flatten(key, value))
                else:
                    flat[key] = value
            return flat

        for key, value in _flatten("", file_values).items():
            if key not in SCHEMA:
                raise ValueError(f"{source}: unknown config key '{key}'")
            expected = SCHEMA[key][1]
            ok_type = (
                isinstance(value, bool) if expected is bool
                else isinstance(value, int) and not isinstance(value, bool) if expected in (int, "not_zero")
                else isinstance(value, (int, float)) and not isinstance(value, bool) if expected is float
                else isinstance(value, str)
            )
            if not ok_type:
                kind = {bool: "a boolean", int: "an integer", "not_zero": "an integer", float: "a number", str: "a string"}[expected]
                raise ValueError(f"{source}: '{key}' must be {kind}, got {type(value).__name__}")
            merged[key] = (value, f"file:{source}")
        break

    for key, spec in SCHEMA.items():
        env_name = spec[0]
        if env_name is None:
            continue
        if env_name in env:
            merged[key] = (_env_value(key, spec, env), f"env:{env_name}")

    for key, value in (cli_overrides or {}).items():
        if key in merged:
            merged[key] = (value, "cli")
    return merged


def validate(merged: dict[str, tuple[object, str]]) -> tuple[list[str], list[str]]:
    """Returns (errors, warnings). Both empty means the config is usable."""
    errors: list[str] = []
    warnings: list[str] = []

    def value(key: str):
        return merged[key][0]

    if float(value("crawl.deadline_s")) <= 0:
        errors.append("crawl.deadline_s must be > 0")
    if int(value("crawl.workers")) < 1:
        errors.append("crawl.workers must be >= 1")
    if int(value("recovery.forge_archive_budget")) < 0:
        errors.append("recovery.forge_archive_budget must be >= 0 (0 disables)")
    if int(value("extraction.text_cap_chars")) < 0:
        errors.append("extraction.text_cap_chars must be >= 0 (0 = unlimited)")
    if value("crawl.worker_mode") not in ("fresh", "persistent"):
        errors.append("crawl.worker_mode must be fresh or persistent")
    if value("extraction.md_mode") not in ("default", "official_h2t", "no_links"):
        errors.append("extraction.md_mode must be default, official_h2t or no_links")
    if value("recovery.archive_today") and value("recovery.fresh_only"):
        errors.append("recovery.archive_today cannot be combined with"
                      " recovery.fresh_only (fresh_only returns before the"
                      " archive lanes run)")
    if value("providers.firecrawl.api_key") and not value("recovery.firecrawl"):
        warnings.append("providers.firecrawl.api_key is set but"
                        " recovery.firecrawl is false: the key does nothing")
    if int(value("network.transport_retries")) < 0:
        errors.append("network.transport_retries must be >= 0")
    return errors, warnings


def print_config(merged: dict[str, tuple[object, str]]) -> str:
    """TOML-ish dump, one line per key, source-tagged, secrets redacted."""
    out = []
    for key in sorted(merged):
        value, source = merged[key]
        shown = "***" if key in _SECRETS and value else repr(value)
        out.append(f"{key} = {shown}  # {source}")
    return "\n".join(out)
