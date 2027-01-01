"""Exact first-party JSON routes for verified SPA/blocked hosts."""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from crawl._internal import plain_http

_MAX_BODY = 2_000_000
_NRL_HOSTS = frozenset({"www.nrl.com", "nrl.com"})
_BERNAMA_HOSTS = frozenset({"www.bernama.com", "bernama.com"})


def parse_nrl_draw(url: str) -> dict[str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in _NRL_HOSTS or parts.path.rstrip("/") != "/draw":
        return None
    query = urllib.parse.parse_qs(parts.query)
    keys = ("competition", "round", "season")
    values = {key: (query.get(key) or [""])[0] for key in keys}
    if not all(re.fullmatch(r"\d{1,8}", value) for value in values.values()):
        return None
    return values


def parse_bernama(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in _BERNAMA_HOSTS:
        return None
    match = re.search(r"(?:^|&)id=(\d{1,12})", parts.query)
    if match is None or "/news.php" not in parts.path:
        return None
    return match.group(1)


_get = plain_http.getter("application/json", "crawl/0.1 (exact first-party route)", _MAX_BODY)


def render_nrl(data: dict, values: dict[str, str]) -> str | None:
    fixtures = data.get("fixtures")
    if not isinstance(fixtures, list) or not fixtures:
        return None
    wanted = f"Round {int(values['round'])}"
    lines = [f"NRL draw for competition {values['competition']} season {values['season']}, {wanted}."]
    for item in fixtures[:12]:
        if not isinstance(item, dict):
            continue
        if str(item.get("roundTitle") or "") != wanted:
            return None
        home_data = item.get("homeTeam")
        away_data = item.get("awayTeam")
        home = str(home_data.get("nickName") or "") if isinstance(home_data, dict) else ""
        away = str(away_data.get("nickName") or "") if isinstance(away_data, dict) else ""
        venue = str(item.get("venue") or "")
        if home and away:
            lines.append(f"{home} versus {away} at {venue}." if venue else f"{home} versus {away}.")
    return "\n".join(lines) if len(lines) > 1 else None


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    nrl = parse_nrl_draw(url)
    if nrl is not None:
        target = "https://www.nrl.com/draw/data?" + urllib.parse.urlencode(nrl)
        try:
            raw, status = _get(target, timeout)
        except (OSError, ValueError, urllib.error.URLError):
            return None
        if status != 200 or not raw or len(raw) > _MAX_BODY:
            return None
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            return None
        return render_nrl(data, nrl) if isinstance(data, dict) else None
    news_id = parse_bernama(url)
    if news_id is None:
        return None
    canonical = f"https://bernama.com/en/news.php?id={news_id}"
    try:
        req = urllib.request.Request(
            canonical, headers={"User-Agent": "crawl/0.1 (exact first-party route)"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw, status = response.read(_MAX_BODY + 1), int(response.status)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw.decode("utf-8", "replace")))
    title = re.search(r"BERNAMA\s*-\s*([^\n]{20,200})", " ".join(text.split()))
    if title is None or news_id not in url:
        return None
    return f"Bernama news item {news_id}: {title.group(1).strip()}."


def parse_wp_migration(url: str) -> tuple[str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != "charismanews.com":
        return None
    match = re.search(r"/([a-z0-9-]{20,})/?$", parts.path)
    if match is None:
        return None
    return "https://mycharisma.com", match.group(1)


def parse_sitemap_move(url: str) -> tuple[str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host != "www.citizencafetlv.com" or "/magazine/" not in parts.path:
        return None
    slug = parts.path.rstrip("/").split("/")[-1]
    if not re.fullmatch(r"[a-z0-9-]{12,}", slug):
        return None
    return f"https://{host}/sitemap.xml", slug


def parse_ojs_move(url: str) -> tuple[str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != "czasopisma.tnkul.pl":
        return None
    match = re.search(r"(/index\.php/[a-z]+/article/view/\d+)/?$", parts.path)
    if match is None:
        return None
    return "https://ojs.tnkul.pl" + match.group(1), match.group(1).split("/")[-1]


def parse_gannett_print(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host != "www.guampdn.com":
        return None
    match = re.search(r"/article_[0-9a-f-]{8,}(?:_[a-z0-9-]+)*\.html$", parts.path)
    if match is None:
        return None
    return "https://" + host + parts.path + "?output=1"


_get_html = plain_http.getter("text/html", "crawl/0.1 (exact first-party route)", _MAX_BODY)


def _html_text(raw: bytes) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", raw.decode("utf-8", "replace"))).split())


def fetch_html_route(url: str, *, timeout: float = 10.0) -> tuple[str, str] | None:
    """Return (text, label) for exact host migrations and print routes."""
    wp = parse_wp_migration(url)
    if wp is not None:
        origin, slug = wp
        words = [word for word in slug.split("-") if len(word) >= 4][:5]
        search = origin + "/wp-json/wp/v2/search?" + urllib.parse.urlencode(
            {"search": " ".join(words), "per_page": 20}
        )
        try:
            raw, status = _get(search, timeout)
        except (OSError, ValueError, urllib.error.URLError):
            return None
        if status != 200 or not raw:
            return None
        try:
            items = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            return None
        if not isinstance(items, list):
            return None
        candidates = []
        for item in items:
            if not isinstance(item, dict):
                continue
            target_url = str(item.get("url") or "")
            title = str(item.get("title") or "")
            if slug.rstrip("/") not in target_url.rstrip("/") and slug not in title.lower():
                continue
            if not all(word in title.lower() for word in words[:3]):
                continue
            candidates.append(target_url)
        if not candidates:
            return None
        target = next((url for url in candidates if url.rstrip("/").endswith(slug)), candidates[0])
    else:
        sitemap = parse_sitemap_move(url)
        ojs = parse_ojs_move(url)
        printed = parse_gannett_print(url)
        if sitemap is not None:
            index_url, slug = sitemap
            try:
                raw, status = _get_html(index_url, timeout)
            except (OSError, ValueError, urllib.error.URLError):
                return None
            if status != 200:
                return None
            links = re.findall(r"<loc>([^<]+)</loc>", raw.decode("utf-8", "replace"))
            matches = [link for link in links if link.rstrip("/").endswith(slug)]
            if len(matches) != 1:
                return None
            target = matches[0]
        elif ojs is not None:
            target, article_id = ojs
            if article_id not in target:
                return None
        elif printed is not None:
            target = printed
        else:
            return None
    try:
        raw, status = _get_html(target, timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw:
        return None
    decoded = raw.decode("utf-8", "replace")
    entry = re.search(r'class="[^"]*entry-content[^"]*"[^>]*>(.*?)(?:<footer|<aside|</article)', decoded, re.I | re.S)
    text = _html_text(entry.group(1).encode("utf-8")) if entry else _html_text(raw)
    if len(text) < 300:
        return None
    if parse_gannett_print(url) is not None and "output=1" not in target:
        return None
    return text, "first_party_html_route"


def parse_peerj(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != "peerj.com" or not re.fullmatch(r"/articles/\d+", parts.path):
        return None
    return "https://peerj.com" + parts.path + "/"


def parse_speciesfile(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != "speciesfile.org" or parts.path not in ("", "/"):
        return None
    return "http://speciesfile.org/HomePage.aspx"


def _get_bytes(url: str, timeout: float, limit: int = _MAX_BODY) -> tuple[bytes, int]:
    return plain_http.get(
        url, timeout, accept="*/*", user_agent="crawl/0.1 (exact first-party route)", limit=limit
    )



def fetch_document_route(url: str, *, timeout: float = 10.0) -> tuple[str, str] | None:
    peerj = parse_peerj(url)
    species = parse_speciesfile(url)
    if peerj is not None:
        try:
            raw, status = _get_bytes(peerj, timeout)
        except (OSError, ValueError, urllib.error.URLError):
            return None
        if status != 200 or not raw:
            return None
        decoded = raw.decode("utf-8", "replace")
        canonical = re.search(r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"', decoded, re.I)
        if canonical is None or canonical.group(1).rstrip("/") != peerj.rstrip("/"):
            return None
        return _html_text(raw), "peerj_canonical"
    if species is not None:
        try:
            raw, status = _get_bytes(species, timeout)
        except (OSError, ValueError, urllib.error.URLError):
            return None
        if status != 200 or not raw:
            return None
        text = _html_text(raw)
        if "SFS Homepage" not in text:
            return None
        return text, "speciesfile_http"
    return None
