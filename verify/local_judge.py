"""Deterministic local judge for TRACE v6 retrieval quality.

Not the official judge. It scores four stages from raw evidence and URL
identity: returned content, page access, document identity, substance.
The access decision is fail-closed on barriers and script shells, and
accepts short publication records when identity is exact.
"""
from __future__ import annotations

import html
import re
from urllib.parse import parse_qs, unquote, urlsplit

STOP = {
    "www", "com", "org", "net", "html", "htm", "php", "asp", "aspx",
    "article", "news", "posts", "view", "item", "page", "index", "detail",
    "jobs", "job", "careers", "opportunity", "products", "product", "story",
    "blog", "docs", "documentation", "guide", "topic", "questions", "question",
    "journal", "volume", "issue", "abstract", "full", "report", "release",
    "pr", "usao", "the", "and", "for", "from", "with", "your", "into", "how",
    "what", "why", "when", "where", "about", "after", "before", "latest",
}
HARD_BARRIERS = (
    "verify you are human", "just a moment", "checking your browser",
    "you need to enable javascript", "access denied", "request blocked",
    "unusual traffic", "attention required", "cf-chl",
)
SOFT_BARRIERS = ("captcha", "security check", "robot", "enable javascript")
JS_CONFIG = (
    "window.wiz_global_data", "_drive_viewer", "window.seatimesco",
    "chartbeat", "newsletter signup", "townnews", "blox", "cooktimeout",
    "dataLayer", "document.cookie", "window.location", "function(", "var ",
)
PROSE_LINE_RE = re.compile(
    r"^[^\W\d_](?:[^\W_]|[ \u00a0,.‘’'“”\"()\-–—:;!?/…№$+%&]){39,}$"
)


def norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def url_tokens(url: str) -> tuple[str, list[str]]:
    parts = urlsplit(url)
    path = unquote(parts.path)
    query = parse_qs(parts.query)
    ids = []
    for key in ("gh_jid", "id", "job_id", "doi", "v"):
        ids.extend(query.get(key, []))
    host = (parts.hostname or "").lower()
    if host and len(path.strip("/")) < 3:
        ids.extend(part for part in host.split(".") if len(part) >= 5 and part not in STOP)
    segments = [s for s in path.split("/") if s]
    for seg in segments:
        if re.fullmatch(r"\d{4,}", seg) or (
            re.fullmatch(r"[A-Za-z0-9]{22}", seg)
            and (parts.hostname or "").lower() == "open.spotify.com"
        ) or re.fullmatch(r"[A-Z]\d{4,}", seg):
            ids.append(seg)
    doi = re.search(r"10\.\d{4,9}/\S+", path)
    if doi:
        ids.append(doi.group(0).rstrip("/"))
    raw = re.split(r"[-_./]+", path)
    tokens = []
    for token in raw:
        token = token.lower().strip("0123456789")
        if len(token) >= 4 and token not in STOP and token.isalpha():
            tokens.append(token)
    seen = set()
    ordered = []
    for token in tokens:
        if token not in seen:
            seen.add(token)
            ordered.append(token)
    return " ".join(ids), ordered[:8]


def prose_lines(text: str) -> list[str]:
    out = []
    for raw in html.unescape(text).splitlines():
        line = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", raw).strip()
        if not PROSE_LINE_RE.match(line):
            continue
        low = line.lower()
        if sum(marker in low for marker in JS_CONFIG) >= 2:
            continue
        out.append(line)
    if out:
        return out
    # One-line windows hide prose inside JS/config. Extract sentence-like
    # runs after removing characters that only occur in code and metadata.
    for piece in re.split(r"[{}\[\]<>;|\\]", text):
        piece = piece.strip()
        if len(piece) < 80:
            continue
        letters = sum(c.isalpha() or c.isspace() for c in piece)
        if letters / len(piece) < 0.72:
            continue
        low_piece = piece.lower()
        if sum(marker in low_piece for marker in JS_CONFIG) >= 2:
            continue
        words = piece.split()
        if len(words) < 12:
            # CJK and other no-space scripts still carry prose. Require a
            # longer, almost entirely alphabetic run so JS and metadata stay out.
            alpha_ratio = sum(c.isalpha() for c in piece) / len(piece)
            if not (len(piece) >= 200 and alpha_ratio >= 0.8):
                continue
        out.append(piece)
    return out


def score(url: str, text: str) -> dict:
    raw = text or ""
    low = raw.lower()
    ids, tokens = url_tokens(url)
    lines = prose_lines(raw)
    prose_chars = sum(len(line) for line in lines)
    hard_hits = [m for m in HARD_BARRIERS if m in low]
    soft_hits = [m for m in SOFT_BARRIERS if m in low]
    body = norm(raw)
    shell_seconds = (
        ("window.wiz_global_data" in low and ("googleapis" in low or "_drive_viewer" in low))
        or ("window.seatimesco" in low and "chartbeat" in low)
        or ("townnews" in low and "blox" in low and "software" in low)
        or ("cooktimeout" in low and "showmobile" in low and "ipod|phone|mobile" in low)
    )
    has_markup = "<p>" in low or "<article" in low

    if not raw.strip():
        return dict(R=0, A=0, identity=0, S=0, verdict="not_accessed", reason="empty")
    if shell_seconds:
        return dict(R=1, A=0, identity=1, S=0, verdict="not_accessed", reason="script shell")
    id_match = bool(ids) and any(i.lower() in low for i in ids)
    token_hits = [t for t in tokens if t in body]
    if hard_hits and prose_chars < 250:
        return dict(R=1, A=0, identity=0, S=0, verdict="not_accessed", reason="hard barrier: " + hard_hits[0])
    if soft_hits and prose_chars < 250 and not id_match and len(token_hits) < 2:
        return dict(R=1, A=0, identity=0, S=0, verdict="not_accessed", reason="soft barrier: " + soft_hits[0])

    if id_match or (tokens and len(token_hits) >= 2):
        identity = 4 if prose_chars >= 400 else 3
    elif token_hits:
        identity = 2
    elif len(raw) >= 800:
        identity = 1
    else:
        identity = 0

    if prose_chars >= 2000:
        S = 4
    elif prose_chars >= 700:
        S = 3
    elif prose_chars >= 180:
        S = 2
    elif prose_chars >= 60:
        S = 1
    else:
        S = 0

    if has_markup and prose_chars >= 500:
        R = 4
    elif prose_chars >= 1500:
        R = 4
    elif prose_chars >= 400:
        R = 3
    elif prose_chars >= 100:
        R = 2
    else:
        R = 1

    if prose_chars >= 400:
        A = 4
    elif prose_chars >= 150 and (identity >= 2 or has_markup):
        A = 3
    elif prose_chars >= 60 or (id_match and prose_chars >= 30):
        A = 2
    elif identity >= 2 and prose_chars >= 20:
        A = 2
    else:
        A = 1

    short_lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if "|" in raw and raw.count("|") >= 40 and len(raw) >= 1000:
        short_lines.extend(part.strip() for part in raw.split("|") if part.strip())
    table_cells = [
        line for line in short_lines
        if len(line) <= 80 and re.search(r"\d", line)
        and "var " not in line and "function(" not in line
        and "{" not in line and "=" not in line and ";" not in line
    ]
    table_lines = [
        line for line in table_cells
        if len(re.findall(r"[A-Za-zÀ-ÿ0-9]+", line)) >= 4
    ]
    data_rows = table_lines
    columnar_table = (
        len(short_lines) >= 50
        and len(table_cells) >= 20
        and len(set(table_cells)) >= 15
        and len(raw) >= 1000
        and not hard_hits
        and not soft_hits
    )
    populated_table = (
        len(data_rows) >= 20
        and len(set(data_rows)) >= 15
        and len(raw) >= 1000
        and not hard_hits
        and not soft_hits
    )
    if prose_chars >= 400 or populated_table or columnar_table:
        verdict = "accessed"
    elif (
        id_match
        and urlsplit(url).hostname in ("www.sec.gov", "sec.gov")
        and raw.count("|") >= 100
        and len(raw) >= 2000
    ):
        # SEC inline-XBRL filings often ship as populated financial tables
        # with almost no flowing prose.
        verdict = "accessed"
    elif (
        re.search(r"10\.\d{4,9}/\S+", low)
        and len(raw) >= 200
        and any(marker in low for marker in ("keywords:", "abstract", "authors"))
    ):
        # Official v6 counts a populated publication landing page even when
        # the full article is gated. DOI plus metadata proves the record.
        verdict = "accessed"
    elif id_match and prose_chars >= 80:
        # Official v6 counts a populated record or partial document as
        # accessed even when the sampled prose is short.
        verdict = "accessed"
    elif len(token_hits) >= 2 and len(raw) >= 300:
        # Structured docs and listings often ship as short markdown lines;
        # two exact URL tokens and a non-trivial body identify a loaded page.
        verdict = "accessed"
    elif A >= 3 and identity >= 2 and S >= 2:
        verdict = "accessed"
    elif A >= 2 and identity >= 1 and S >= 1:
        verdict = "unclear"
    else:
        verdict = "not_accessed"
    return dict(R=R, A=A, identity=identity, S=S, verdict=verdict,
                reason=f"prose={prose_chars}, id={id_match}, tokens={token_hits[:3]}")
