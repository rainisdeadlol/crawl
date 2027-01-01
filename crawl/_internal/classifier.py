"""URL rule table for page_type, js_required and anti_bot_risk."""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import cast
from urllib.parse import urlparse

_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff", ".tif")

_RX_GITHUB = re.compile(r"^(github\.com|gitlab\.com|bitbucket\.org)$")
_RX_REDDIT = re.compile(r"reddit\.com")
_RX_YOUTUBE = re.compile(r"(youtube\.com|youtu\.be)")
_RX_GOOGLE = re.compile(r"(^|\.)(google\.[a-z.]+|maps\.google\.[a-z.]+)$")
_RX_MAPS_PATH = re.compile(r"^/maps/(search|place)\b")
_RX_GOV = re.compile(r"\.(gov|mil|edu)$")
_RX_WIKI = re.compile(r"wikipedia\.org")

_RX_PRICING = re.compile(r"/pricing|/plans?|/cost")
_RX_API_INV = re.compile(r"/(?:api|rest)/v?\d(?:/|$)")
_RX_API_VERB = re.compile(r"/(?:api|rest)/(?:search|query|graphql|data|json|list|items)")
_RX_DOCS_SHELF = re.compile(r"/(?:docs?|documentation|reference|swagger|redoc|manual|guides?)/?")
_RX_DOCS = re.compile(r"/docs?/|/documentation|/guides?|/manual|/api")
_RX_BLOG = re.compile(r"/blog/|/news/|/article/|/post/")
_RX_SHOP = re.compile(r"/product/|/shop/|/buy/|/store/")
_RX_SEARCH = re.compile(r"/search\?|/results")

_RX_PDF = re.compile(r"\.pdf($|\?)")
_RX_DOC = re.compile(r"\.(doc|docx|xlsx?|pptx?)($|\?)")
_RX_STRUCT_EXT = re.compile(r"\.(json|xml|rss|atom)(/|$|\?)")
_RX_STRUCT_SEG = re.compile(r"/(json|xml|rss|atom|feed)(/|$|\?)", re.I)
_RX_HAS_EXT = re.compile(r"\.[a-z]+$")


def _github_flags(path: str) -> tuple[bool, bool]:
    return (not path.startswith("/raw/") and not path.endswith(".md"), False)


def _api_invocation(hostname: str, lc_path: str) -> bool:
    api_hit = (
        _RX_API_INV.search(lc_path)
        or _RX_API_VERB.search(lc_path)
        or (
            hostname.lower().startswith("api.")
            and not hostname.lower().endswith(".readthedocs.io")
        )
    )
    return bool(api_hit) and not _RX_DOCS_SHELF.search(lc_path)


_DOMAIN_RULES = (
    (lambda d, h, loc, p: _RX_GITHUB.search(d), "github", _github_flags, "git platform"),
    (lambda d, h, loc, p: _RX_REDDIT.search(d), "forum", (True, True), "reddit"),
    (lambda d, h, loc, p: _RX_YOUTUBE.search(d), "youtube", (True, False), "youtube"),
    (
        lambda d, h, loc, p: _RX_GOOGLE.search(d) and _RX_MAPS_PATH.search(loc),
        "maps",
        (True, True),
        "google maps",
    ),
    (lambda d, h, loc, p: _RX_GOV.search(d), "documentation", (False, False), "gov/edu"),
    (lambda d, h, loc, p: _RX_WIKI.search(d), "article", (False, False), "wikipedia"),
)

_PATH_RULES = (
    (lambda d, h, loc, p: _RX_PRICING.search(loc), "pricing", (True, True), "pricing"),
    (lambda d, h, loc, p: _api_invocation(h, loc), "structured", (False, False), "api"),
    (lambda d, h, loc, p: _RX_DOCS.search(loc), "documentation", None, "documentation"),
    (lambda d, h, loc, p: _RX_BLOG.search(loc), "article", None, "blog"),
    (lambda d, h, loc, p: _RX_SHOP.search(loc), "ecommerce", (True, False), "shop"),
    (lambda d, h, loc, p: p.endswith(".pdf"), "pdf", None, "pdf"),
    (lambda d, h, loc, p: _RX_SEARCH.search(loc), "search", None, "search"),
)

_EXT_RULES = (
    (lambda d, h, loc, p: _RX_PDF.search(p) or p.endswith(".pdf"), "pdf", None, "pdf"),
    (lambda d, h, loc, p: _RX_DOC.search(p), "document", None, "document"),
    (lambda d, h, loc, p: _RX_STRUCT_EXT.search(p), "structured", (False, False), "structured"),
    (
        lambda d, h, loc, p: _RX_STRUCT_SEG.search(p) and not _RX_HAS_EXT.search(p),
        "structured",
        (False, False),
        "structured",
    ),
)


def _apply_rules(rules, domain, hostname, lc_path, path, state):
    page_type, js_required, anti_bot, reasons = state
    for predicate, candidate, flags, reason in rules:
        if predicate(domain, hostname, lc_path, path):
            page_type = candidate
            if callable(flags):
                calculator = cast(Callable[[str], tuple[bool, bool]], flags)
                js_required, anti_bot = calculator(path)
            elif flags is not None:
                js_required, anti_bot = cast(tuple[bool, bool], flags)
            reasons.append(reason)
            break
    return page_type, js_required, anti_bot, reasons


def recommend_first(page_type: str, js_required: bool, anti_bot: bool) -> list[str]:
    if page_type == "image":
        return ["tesseract_ocr"]
    if page_type == "pdf":
        return ["pdfplumber", "pdftotext", "pdfminer"]
    if page_type == "youtube":
        return ["youtube_transcript"]
    if page_type == "github":
        return ["trafilatura", "httpx", "firecrawl_scrape"]
    if js_required or anti_bot:
        return ["firecrawl_scrape", "pinchtab", "scrapling", "httpx", "chrome_cdp"]
    return ["trafilatura", "firecrawl_scrape", "scrapling", "httpx", "newspaper3k"]


def classify(url: str) -> dict:
    parsed = urlparse(url)
    hostname = parsed.hostname or ""
    path = parsed.path or ""
    domain = hostname.lower().removeprefix("www.")
    lc_path = path.lower()

    if lc_path.endswith(_IMAGE_EXT):
        return {
            "url": url,
            "domain": domain,
            "path": path,
            "page_type": "image",
            "js_required": False,
            "anti_bot_risk": False,
            "reasoning": "image url",
            "recommended_first": ["tesseract_ocr"],
        }

    state = ("static", False, False, [])
    state = _apply_rules(_DOMAIN_RULES, domain, hostname, lc_path, path, state)
    state = _apply_rules(_PATH_RULES, domain, hostname, lc_path, path, state)
    state = _apply_rules(_EXT_RULES, domain, hostname, lc_path, path, state)
    page_type, js_required, anti_bot, reasons = state
    if not reasons:
        reasons.append("generic page")
    return {
        "url": url,
        "domain": domain,
        "path": path,
        "page_type": page_type,
        "js_required": js_required,
        "anti_bot_risk": anti_bot,
        "reasoning": "; ".join(reasons),
        "recommended_first": recommend_first(page_type, js_required, anti_bot),
    }
