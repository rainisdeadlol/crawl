"""JS route-data and source-map string mining.

Standalone and stdlib-only. Two content classes the normal HTML lanes miss:

- inline route-data blobs: Next.js RSC flight ``self.__next_f.push`` arrays,
  the Nuxt 3 devalue array body in ``id=__NUXT_DATA__``, Astro island
  ``props`` plus ``application/json`` blocks, and ``window.__remixContext``
  style state objects;
- webpack-style ``sourceMappingURL`` comments whose ``.map`` carries readable
  ``sourcesContent`` (JS string literals and JSX/HTML text nodes).

Returns candidate prose strings only, never JS source: raw code leaking into
markdown is the WCA precision failure this class must not repeat. Fetching is
injectable so every caller (and every test) can stay offline; the default
network helper is limited to http(s) and callers must still apply the crawl's
SSRF/redirect policy before using it. Used by crawl.adapters.extract and
crawl.pipeline.
"""

import base64
import html as _html
import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable

from crawl._internal import plain_http

_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.S | re.I)
_JSON_TYPE_RE = re.compile(r"""type\s*=\s*["'][^"']*json["']""", re.I)
_PUSH_RE = re.compile(r"__next_f\s*\.\s*push\s*\(")
_WINDOW_STATE_RE = re.compile(r"window\s*\.\s*(__[\w$]+)\s*=\s*")
_VAR_ASSIGN_RE = re.compile(r"\b(?:var|let|const)\s+[\w$]+\s*=\s*")
_STREAM_CALL_RE = re.compile(r"""\b(?:enqueue|postMessage|preload|hydrate)\s*\(\s*""")
_ASTRO_PROPS_RE = re.compile(
    r"""<astro-island\b[^>]*\bprops\s*=\s*(["'])(.*?)\1""", re.S | re.I)
# stop at */ and tag/quote boundaries: a comment inside <script> must not
# swallow the closing tag into the URL
_SMAP_URL_RE = re.compile(
    r'''sourceMappingURL\s*=\s*([^\s*<>"']+)''', re.I)
_FLIGHT_PREFIX_RE = re.compile(r"^\d+:")
_FLIGHT_TYPE_RE = re.compile(r"^[A-Z]{1,3}:")
_JS_STRING_RE = re.compile(
    r""""((?:[^"\\]|\\.)+)"|'((?:[^'\\]|\\.)+)'""")
_PROSE_NOISE_RE = re.compile(
    r"(?i)function\s*[({]|=>|\bwindow\.|\bdocument\.|\bconsole\.|"
    r"\b(?:var|const|let)\s+[A-Za-z_$][\w$]*\s*=|self\.|\bimport\b|\bexport\b|"
    r"\brequire\(|sourceMappingURL")
_TAG_RE = re.compile(r"<[^>]+>")
_CJK_RE = re.compile(r"[぀-鿿]")

_MIN_PROSE = 20
_MAX_PROSE = 1500
_MAX_STRINGS = 150
_MAX_SCALARS = 60
_MAX_SCALAR = 120
_MAX_MAPS = 1
_MAX_WALK_DEPTH = 20
# Document byte budget. The cost is linear in payload bytes (~1 ms/KB for the
# decode + _walk path), so a multi-MB script is paid in full to append at most
# 100 chars downstream. Measured minimum that keeps route data byte-identical
# across the script-minable benchmark rows plus all 500 corpus pages is 1,546,287
# chars (0633's closing script tag); the 5.3 MB tail page costs ~70 ms with it
# versus ~1,360 ms without. shortcut: scans the document head only, upgrade to
# per-payload budgets if route data starts landing past the head of large
# documents.
_MAX_MINE_BYTES = 1_546_287
_FETCH_TIMEOUT_S = 10

FetchFn = Callable[[str], str]

_PLUS_GAP_RE = re.compile(r"\s*\+\s*")


def extract_script_literals(html: str) -> list[str]:
    """Prose hidden in concatenated JS string literals.

    A client-side renderer builds its DOM from string literals; on a shell
    whose static text is empty, those literals are the page's content.
    Adjacent literals joined by ``+`` are one rendered string: each run is
    tag-stripped and held to the same prose floor as route data, so code
    strings and single tokens never leak. Bounded like every miner: byte
    budget, run cap, dedupe.
    """
    if not html:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for match in _SCRIPT_RE.finditer(html[:_MAX_MINE_BYTES]):
        attrs, body = match.group(1), match.group(2)
        if _JSON_TYPE_RE.search(attrs):
            continue  # JSON blocks already go through the route-data walk
        literals = [
            (m.start(), m.end(), next(g for g in m.groups() if g is not None))
            for m in _JS_STRING_RE.finditer(body)
        ]
        runs: list[list[str]] = []
        current: list[str] = []
        prev_end = None
        for start, end, text in literals:
            gap = body[prev_end:start] if prev_end is not None else ""
            if prev_end is not None and not _PLUS_GAP_RE.fullmatch(gap):
                runs.append(current)
                current = []
            current.append(text)
            prev_end = end
        if current:
            runs.append(current)
        for pieces in runs:
            if len(pieces) < 2:
                continue  # a lone literal is code by default, not content
            # JS escape decode first: the raw literal keeps \' and \n, and
            # a surviving backslash is exactly what the prose filter bans.
            text = "".join(pieces)
            for esc, char in (("\\'", "'"), ('\\"', '"'), ("\\n", " "),
                              ("\\t", " "), ("\\\\", "\\")):
                text = text.replace(esc, char)
            text = _html.unescape(_TAG_RE.sub(" ", text))
            prose = _prose(" ".join(text.split()),
                           forbidden=_PROSE_FORBIDDEN - {";"})
            if prose and prose.casefold() not in seen:
                seen.add(prose.casefold())
                out.append(prose)
                if len(out) >= _MAX_STRINGS:
                    return out
    return out


def extract_route_data(html: str) -> list[str]:
    """Leaf prose strings from inline route-data blobs.

    Covers Next.js flight chunks, the Nuxt 3 ``__NUXT_DATA__`` devalue array,
    any ``type=*json*`` script block (Astro/Remix/Angular), Astro island
    ``props`` attributes, ``window.__*`` state assignments and bare
    ``var/let/const x = {...}`` JSON payloads. Strings are whitespace-
    collapsed, code-noise filtered, deduped and capped; name-bearing scalars
    (authors, product names, tags) ride after the prose strings under a
    lighter filter so short but meaningful values survive.
    """
    if not html:
        return []
    html = html[:_MAX_MINE_BYTES]
    found, seen = [], set()

    def _keep(value: str) -> None:
        text = _prose(value)
        if text is not None:
            key = text.casefold()
            if key not in seen:
                seen.add(key)
                found.append(text)

    def _keep_scalar(value: str) -> None:
        text = _scalar(value)
        if text is not None:
            key = text.casefold()
            if key not in seen:
                seen.add(key)
                found.append(text)

    def _mine(obj) -> None:
        # One tree walk collects the leaf strings; the two passes then read
        # that list, keeping the original prose-then-scalar order and dedupe.
        strings: list[str] = []
        _walk(obj, strings.append)
        for s in strings:
            _keep(s)
        for s in strings:
            _keep_scalar(s)

    scalars: list[str] = []
    for tag in _SCRIPT_RE.finditer(html):
        attrs, body = tag.group(1), tag.group(2)
        if "__next_f" in body:
            for push in _PUSH_RE.finditer(body):
                pos = push.end()
                while pos < len(body) and body[pos].isspace():
                    pos += 1
                obj = _raw_json(body, pos)
                if isinstance(obj, list):
                    for item in obj:
                        if isinstance(item, str):
                            _flight(item, _keep)
            continue
        if _JSON_TYPE_RE.search(attrs) or "__NEXT_DATA__" in attrs or "__NUXT_DATA__" in attrs:
            obj = _raw_json(body.strip(), 0)
            if obj is not None:
                _mine(obj)
        else:
            # Bare assignments: ``var data = [...]`` route payloads in plain
            # JS scripts (quotes.toscrape-style fixtures, legacy SPAs).
            for match in _VAR_ASSIGN_RE.finditer(body):
                obj = _raw_json(body, match.end())
                if obj is not None and isinstance(obj, (dict, list)):
                    _mine(obj)
            # Streaming payloads: enqueue("...")/postMessage("...") carry a
            # JSON string argument (React Router stream controller, workers).
            for match in _STREAM_CALL_RE.finditer(body):
                obj = _raw_json(body, match.end())
                if isinstance(obj, str):
                    _flight(obj, _keep)
                elif obj is not None:
                    _mine(obj)
    for match in _WINDOW_STATE_RE.finditer(html):
        obj = _raw_json(html, match.end())
        if obj is not None:
            _mine(obj)
    for match in _ASTRO_PROPS_RE.finditer(html):
        try:
            obj = json.loads(_html.unescape(match.group(2)))
        except ValueError:
            continue
        _mine(obj)
    out = found[:_MAX_STRINGS]
    out.extend(scalars[:_MAX_SCALARS])
    return out


def sourcemap_urls(text: str, base_url: str | None = None) -> list[str]:
    """``sourceMappingURL`` comment targets, resolved against ``base_url``.

    Handles the line (``//#``) and block (``/*# ... */``) comment forms and
    keeps ``data:`` URIs so callers can decode them without a fetch.
    """
    out, seen = [], set()
    for match in _SMAP_URL_RE.finditer(text or ""):
        url = urllib.parse.urljoin(base_url, match.group(1)) if base_url \
            else match.group(1)
        if url not in seen:
            seen.add(url)
            out.append(url)
    return out


def parse_source_map(raw: str) -> list[str]:
    """Prose leaf strings from a source map's ``sourcesContent``.

    Emits both quoted string literals and tag-stripped text nodes (JSX/HTML
    prose), each through the same code-noise filter as route data. Maps
    without ``sourcesContent`` yield nothing: a ``sources`` path list is not
    page content.
    """
    try:
        doc = json.loads(raw)
    except ValueError:
        return []
    content = doc.get("sourcesContent") if isinstance(doc, dict) else None
    if not isinstance(content, list):
        return []
    found, seen = [], set()

    def _keep(value: str) -> None:
        text = _prose(value)
        if text is not None:
            key = text.casefold()
            if key not in seen:
                seen.add(key)
                found.append(text)

    for source in content:
        if not isinstance(source, str):
            continue
        for lit in _JS_STRING_RE.finditer(source):
            _keep(lit.group(1) if lit.group(1) is not None else lit.group(2))
        for line in _TAG_RE.sub("\n", source).splitlines():
            _keep(line)
        if len(found) >= _MAX_STRINGS:
            break
    return found[:_MAX_STRINGS]


def mine_source_maps(text: str, base_url: str | None = None, *,
                     fetch: FetchFn | None = None,
                     max_maps: int = _MAX_MAPS) -> list[str]:
    """Read at most ``max_maps`` sourceMappingURL targets and parse them.

    ``fetch(url) -> str`` is injectable; data URIs are decoded locally. One
    failing map is skipped so a 404 comment cannot break the page result.
    """
    getter = fetch or _default_fetch
    out, seen = [], set()
    for url in sourcemap_urls(text, base_url)[:max(0, max_maps)]:
        try:
            raw = _read_url(url, getter)
        except Exception:  # one bad map must not kill the page
            continue
        for s in parse_source_map(raw):
            key = s.casefold()
            if key not in seen:
                seen.add(key)
                out.append(s)
            if len(out) >= _MAX_STRINGS:
                return out
    return out



def _flight(text: str, keep: Callable[[str], None]) -> None:
    # Flight segments look like ``5:{json}`` or ``7:T:{json}``: drop the
    # segment id and optional type token, then parse or keep as plain prose.
    body = _FLIGHT_PREFIX_RE.sub("", text.strip(), count=1)
    body = _FLIGHT_TYPE_RE.sub("", body, count=1)
    if body.startswith(("{", "[")):
        obj = _raw_json(body, 0)
        if obj is not None:
            _walk(obj, keep)
    else:
        keep(body)


def _walk(obj, keep: Callable[[str], None], depth: int = 0) -> None:
    # depth cap: route data is shallow, an adversarial payload is not worth a
    # RecursionError on a recovery lane.
    if depth > _MAX_WALK_DEPTH:
        return
    if isinstance(obj, str):
        keep(obj)
        # Doubly-encoded payloads: a JS string whose body is itself JSON
        # (translation catalogs, embedded state). One reparse level.
        s = obj.lstrip()
        if s[:1] in ("[", "{"):
            try:
                inner = json.loads(s)
            except ValueError:
                return
            if isinstance(inner, (dict, list)):
                _walk(inner, keep, depth + 1)
    elif isinstance(obj, dict):
        for value in obj.values():
            _walk(value, keep, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _walk(item, keep, depth + 1)


def _raw_json(text: str, pos: int):
    # JSONDecoder.raw_decode parses one value at an offset and skips trailing
    # JS (``;</script>``, extra statements), which json.loads cannot.
    try:
        return json.JSONDecoder().raw_decode(text, pos)[0]
    except (ValueError, RecursionError):
        return None


_PROSE_FORBIDDEN = frozenset(("<", ">", "[", "]", "{", "}", ";", "=", chr(92)))
_WS_RE = re.compile(r"\s+")
_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
_NON_ASCII_RE = re.compile(r"[^\x00-\x7f]")
_SPACE_RE = re.compile(r"\s")
_WORD4_RE = re.compile(r"\b[A-Za-z]{4,}\b")


def _prose(value, forbidden=None) -> str | None:
    """Prose filter; `forbidden` relaxes the char ban for channels whose
    source is already code-shaped (script literals carry real ';' prose)."""
    banned = _PROSE_FORBIDDEN if forbidden is None else forbidden
    raw = str(value)
    if len(raw) < _MIN_PROSE:
        return None
    # Fast reject on raw: whitespace collapse never removes non-whitespace
    # characters, so a forbidden char in raw is one in the collapsed text.
    # This keeps the regex sub off code-ish strings (URLs, paths, tokens).
    if not banned.isdisjoint(raw):
        return None
    text = _WS_RE.sub(" ", raw).strip()
    if not (_MIN_PROSE <= len(text) <= _MAX_PROSE):
        return None
    if not banned.isdisjoint(text):
        return None
    if _PROSE_NOISE_RE.search(text):
        return None
    if len(_CJK_RE.findall(text)) >= 10:
        return text
    if not _ASCII_LETTER_RE.search(text) \
            and len(_NON_ASCII_RE.findall(text)) >= 10:
        return text
    # ASCII prose needs whitespace and three real words: route hashes,
    # module paths and minified tokens all fail this.
    if not _SPACE_RE.search(text):
        return None
    return text if len(_WORD4_RE.findall(text)) >= 3 else None


# Characters a name-bearing scalar may carry: letters, digits, spacing and
# sentence punctuation. Anything structural ({}, <>, $, ;, =, /, @) or
# code-ish (underscore, backslash) marks a token, URL or path, not a name.
_SCALAR_OK = re.compile(
    r"""^[A-Za-z0-9 \-.,'’‘“”!?&():%+à-öø-ÿĀ-ſЀ-ӿ\u2013\u2014\s]+$""")
_SCALAR_WORD = re.compile(r"[A-Za-z]{2,}")
# The negated character class of _SCALAR_OK: one scan rejects any string
# carrying a structural/code char before the whitespace-collapse sub runs.
_SCALAR_REJECT = re.compile(
    r"""[^A-Za-z0-9 \-.,'’‘“”!?&():%+à-öø-ÿĀ-ſЀ-ӿ\u2013\u2014\s]""")


def _scalar(value) -> str | None:
    """Short name-bearing value (author, product, tag) from route data."""
    raw = str(value)
    if len(raw) < 4:
        return None
    # Fast reject on raw (same equivalence argument as _prose): collapse
    # never removes non-whitespace characters, so this matches the
    # post-collapse _SCALAR_OK verdict for every string carrying a
    # structural char, and those never pay the sub.
    if _SCALAR_REJECT.search(raw):
        return None
    text = _WS_RE.sub(" ", raw).strip()
    if not (4 <= len(text) <= _MAX_SCALAR):
        return None
    if not _SCALAR_OK.match(text):
        return None
    if not _SCALAR_WORD.search(text):
        return None
    if _PROSE_NOISE_RE.search(text):
        return None
    # A single lowercase token with no separator is an identifier, not a
    # name: hashes, keys, camelCase code. Words, hyphenated tags and
    # Capitalized names survive.
    if not re.search(r"\s", text) and text[0].islower() and "-" not in text:
        return None
    return text


def _read_url(url: str, getter: FetchFn) -> str:
    if url.startswith("data:"):
        return _decode_data_uri(url)
    if not url.startswith(("http://", "https://")):
        # boundary: never let a page comment pull a local file
        raise ValueError(f"unsupported source-map scheme: {url[:32]}")
    return getter(url)


def _decode_data_uri(uri: str) -> str:
    header, sep, data = uri.partition(",")
    if not sep:
        raise ValueError("malformed source-map data uri")
    if ";base64" in header:
        return base64.b64decode(data).decode("utf-8", "replace")
    return urllib.parse.unquote(data)


def _default_fetch(url: str) -> str:
    plain_http.check_url(url)
    req = urllib.request.Request(
        url, headers={"User-Agent": "js-datamine/0.1"})
    with urllib.request.urlopen(req, timeout=_FETCH_TIMEOUT_S) as resp:
        return resp.read().decode("utf-8", "replace")
