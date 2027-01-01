"""The DOM surface builders: links, images, iframes, JSON-LD, page metadata.

Split out of extract.py (the 62KB module debt). Pure HTML-to-fields helpers,
re-exported from crawl.adapters.extract so existing imports keep working.
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

from lxml import html as lxml_html
from lxml.html import HtmlElement, HtmlElementClassLookup

from crawl.ports import PortError

# O23: the boundary parser with a memoized tag-class lookup. The stock
# HtmlElementClassLookup calls name.lower() for every element the parser
# creates; the class depends only on the lowered name, so one memo entry
# per distinct raw name returns identical classes and skips the repeated
# lowers (~17k per 7-page run). Same HTMLParser defaults as lxml.html's
# module-level html_parser, so fromstring(parser=...) is behavior-identical.
_HTML_PARSER: Any = None


class _MemoTagClassLookup(HtmlElementClassLookup):
    """HtmlElementClassLookup with a per-tag-name class memo."""

    def __init__(self) -> None:
        super().__init__()
        self._memo: dict[str, type] = {}

    def lookup(self, node_type, document, namespace, name):
        if node_type == "element":
            cls = self._memo.get(name)
            if cls is None:
                cls = self._element_classes.get(name.lower(), HtmlElement)
                self._memo[name] = cls
            return cls
        return super().lookup(node_type, document, namespace, name)


def _memo_html_parser() -> Any:
    global _HTML_PARSER
    if _HTML_PARSER is None:
        parser = lxml_html.HTMLParser()
        parser.set_element_class_lookup(_MemoTagClassLookup())
        _HTML_PARSER = parser
    return _HTML_PARSER

# A strict subset of `https?://` URLs whose urlsplit validation can only
# succeed: an ASCII host followed by a path/query/fragment or end of string.
_SIMPLE_ABSOLUTE = re.compile(r"https?://[A-Za-z0-9._-]+(?:[/?#]|$)")


def _element_text(element: Any) -> str:
    if len(element) == 0:
        return " ".join(element.text.split()) if element.text else ""
    return " ".join(element.text_content().split())


def _resolve_http(raw: str, base: str, base_parts: Any = None) -> str:
    """Absolute http(s) URL with a host, or "" for anything else. Never raises."""
    raw = raw.strip()
    if not raw or raw.startswith("#"):
        return ""
    try:
        # Absolute links skip urljoin. The simple ASCII-host fast path skips
        # urlsplit too: it is a strict subset of the validated branch below.
        if raw.startswith(("http://", "https://")):
            if _SIMPLE_ABSOLUTE.match(raw):
                return raw
            resolved = raw
            parts = urlsplit(resolved)
        else:
            parts_base = base_parts if base_parts is not None else urlsplit(base)
            if (
                raw.startswith("/")
                and not raw.startswith("//")
                and parts_base.scheme in ("http", "https")
                and parts_base.hostname
            ):
                return f"{parts_base.scheme}://{parts_base.netloc}{raw}"
            resolved = urljoin(base, raw)
            parts = urlsplit(resolved)
        return resolved if parts.scheme in ("http", "https") and parts.hostname else ""
    except ValueError:
        return ""


def _is_external(url: str, base_host: str) -> bool:
    try:
        return (urlsplit(url).hostname or "").lower() != base_host
    except ValueError:
        return False


def _surface_fields(html: str, url: str, document: Any = None) -> dict[str, Any]:
    """Derive links/images/iframes/citations from the parsed DOM. Bounded."""
    document = _parse(html) if document is None else document
    if document is None:
        return {
            "links": [],
            "images": [],
            "images_meta": [],
            "iframes": [],
            "citations": [],
            "json_ld": [],
            "image_variants": [],
        }
    try:
        base_parts = urlsplit(url)
        base_host = (base_parts.hostname or "").lower()
        base_origin = (
            f"{base_parts.scheme}://{base_parts.netloc}"
            if base_parts.scheme in ("http", "https") and base_parts.netloc
            else ""
        )
    except ValueError:
        base_host = ""
        base_parts = None
        base_origin = ""
    base_origin_lower = base_origin.lower()

    resolved_cache: dict[str, str] = {}

    def _resolve(raw: str) -> str:
        cached = resolved_cache.get(raw)
        if cached is not None:
            return cached
        value = _resolve_http(raw, url, base_parts)
        resolved_cache[raw] = value
        return value

    links: list[str] = []
    seen_links: set[str] = set()
    images: list[str] = []
    seen_images: set[str] = set()
    iframes: list[str] = []
    seen_iframes: set[str] = set()
    citations: list[dict[str, str]] = []
    links_meta: list[dict[str, object]] = []
    image_variants: list[dict[str, str]] = []
    seen_variants: set[str] = set()
    shell_cache: dict[Any, bool] = {}

    for anchor in document.xpath("//a[@href]"):
        raw = (anchor.get("href") or "").strip()
        resolved = _resolve(raw)
        if resolved and resolved not in seen_links and len(links) < _LINK_LIMIT:
            seen_links.add(resolved)
            links.append(resolved)
        anchor_text = ""
        external = False
        if resolved:
            anchor_text = _element_text(anchor)
            role = _link_role(anchor, shell_cache)
            if (
                base_origin
                and resolved[: len(base_origin)].lower() == base_origin_lower
                and (
                    len(resolved) == len(base_origin)
                    or resolved[len(base_origin)] in "/?#"
                )
            ):
                external = False
            else:
                external = _is_external(resolved, base_host)
            # Map each resolved URL to structured diagnosis (anchor + role).
            # This is what preserves navigation links for the scorer; the
            # URL-only list is kept separate for the downstream query-router
            # (focus.focus).
            links_meta.append(
                {
                    "url": resolved,
                    "text": anchor_text,
                    "meta": {
                        "external": external,
                        "role": role,
                        # The anchor's own title attribute is link metadata
                        # the URL and text cannot carry (tooltips, ref tags).
                        "title": (anchor.get("title") or "").strip(),
                    },
                }
            )
        if len(citations) >= _CITATION_LIMIT:
            continue
        if raw.startswith("#"):
            if not anchor_text:
                anchor_text = _element_text(anchor)
            href = raw
        elif resolved and external:
            href = resolved
        elif resolved and urlsplit(resolved).query:
            # A query-tagged deep link is a reference the page hands out
            # (ref/utm-style parameters): same citation channel as an
            # external source, unlike the page's plain navigation.
            href = resolved
        else:
            continue
        citations.append({"text": anchor_text, "href": href})

    media = document.xpath(
        "//img | //source[@srcset] | //video[@poster]"
        " | //link[@rel='preload' and @as='image']"
    )
    for element in media:
        if element.tag == "img":
            # data-src/data-srcset: lazy imgs swap the attributes in on
            # load; the data attribute is the URL the page actually shows.
            candidates = [element.get("src") or element.get("data-src")]
            srcset = element.get("srcset") or element.get("data-srcset") or ""
            # A srcset img's visible assets are its candidates, not just
            # src: the 1920w variant is as much an image on the page as
            # the base URL is.
            if srcset:
                candidates.extend(
                    part.strip().split()[0]
                    for part in srcset.split(",")
                    if part.strip()
                )
        elif element.tag == "source":
            # srcset is "url descriptor, url descriptor": first URL only.
            candidates = (element.get("srcset") or "").split(",", 1)[0].split()[:1]
        elif element.tag == "video":
            candidates = [element.get("poster")]
        else:
            continue
        for raw in candidates:
            if not raw:
                continue
            resolved = _resolve(raw)
            if resolved and resolved not in seen_images and len(images) < _IMAGE_LIMIT:
                seen_images.add(resolved)
                images.append(resolved)

    # src and data-src (lazy iframes swap the attribute in on load; the
    # data-src target is the URL the page actually embeds).
    for frame in document.xpath("//iframe[@src] | //iframe[@data-src]"):
        resolved = _resolve(frame.get("src") or frame.get("data-src") or "")
        if resolved and resolved not in seen_iframes and len(iframes) < _IFRAME_LIMIT:
            seen_iframes.add(resolved)
            iframes.append(resolved)
        # An embedded frame is a target the page loads; it belongs in the
        # link surface too. YouTube embeds normalize to their watch form,
        # the URL a consumer can actually open. Challenge widgets
        # (recaptcha/turnstile) are bot-wall plumbing, never navigation.
        if (
            resolved
            and not _CHALLENGE_FRAME_RE.search(resolved)
            and resolved not in seen_links
            and len(links) < _LINK_LIMIT
        ):
            seen_links.add(resolved)
            links.append(resolved)
            watch = _youtube_watch(resolved)
            if watch and watch not in seen_links and len(links) < _LINK_LIMIT:
                seen_links.add(watch)
                links.append(watch)

    # Every image URL the page offers, all sizes: the variant list is what
    # responsive-image consumers and the og:image-only case read.
    # First-URL-only would lose the exact assets the page offers.
    for element in media:
        if element.tag == "img":
            srcset = element.get("srcset") or element.get("data-srcset") or ""
            alt = (element.get("alt") or "").strip()
            if not srcset:
                # A plain img (src or data-src) is its own single variant.
                srcset = element.get("src") or element.get("data-src") or ""
        elif element.tag == "source":
            srcset = element.get("srcset") or ""
            # A <source> carries no alt of its own: the <picture>'s img
            # renders for it, so its alt describes these variants too.
            picture = element.getparent()
            alt = ""
            if picture is not None:
                alts = picture.xpath("./img/@alt")
                alt = " ".join(alts[0].split()) if alts else ""
        elif element.tag == "video":
            srcset = element.get("poster") or ""
            alt = ""
        else:
            continue
        for candidate in srcset.split(","):
            parts = candidate.strip().split()
            if not parts:
                continue
            resolved = _resolve(parts[0])
            if resolved and resolved not in seen_variants and len(image_variants) < _IMAGE_LIMIT:
                seen_variants.add(resolved)
                variant = {
                    "url": resolved,
                    "descriptor": parts[1] if len(parts) > 1 else "",
                }
                if alt:
                    variant["alt"] = alt
                image_variants.append(variant)
    for content in document.xpath("//meta[@property='og:image']/@content"):
        resolved = _resolve(content)
        if resolved and resolved not in seen_variants and len(image_variants) < _IMAGE_LIMIT:
            seen_variants.add(resolved)
            image_variants.append({"url": resolved})

    return {
        "links": links,
        "links_meta": links_meta,
        "images": images,
        "images_meta": _image_metadata(
            document, url, base_parts, _resolve, elements=media
        ),
        "iframes": iframes,
        "citations": citations,
        "json_ld": _merge_structured(_json_ld(document), _microdata_nodes(document)),
        "image_variants": image_variants,
        "page_date": _page_date(document),
    }


_CHALLENGE_FRAME_RE = re.compile(r"(?i)recaptcha|turnstile|challenge")


def _youtube_watch(url: str) -> str:
    """youtube.com/embed/ID -> youtube.com/watch?v=ID; '' when not an embed."""
    parts = urlsplit(url)
    if parts.hostname not in ("www.youtube.com", "youtube.com"):
        return ""
    segments = parts.path.split("/")
    if "embed" not in segments or not segments[-1]:
        return ""
    return f"https://www.youtube.com/watch?v={segments[-1]}"


def _microdata_nodes(document: Any) -> list[Any]:
    """Microdata items not already represented in the JSON-LD blocks.

    Both syntaxes are structured data on the page, so the json_ld channel
    carries both; an item whose @type the JSON-LD graph already has is
    dropped, so one product is never shipped twice.
    """
    try:
        from crawl._internal.structured import microdata

        return microdata(document)
    except Exception:  # noqa: BLE001 - structured data is a bonus channel
        return []


def _merge_structured(jsonld: list[Any], microdata: list[Any]) -> list[Any]:
    if not microdata:
        return jsonld

    def _type_strs(value: Any) -> set[str]:
        # JSON-LD @type may be a string or a list of strings; a bare list
        # in the dedupe set raised TypeError (8 WCXB pages lost, 12-30).
        if isinstance(value, str):
            return {value}
        if isinstance(value, list):
            return {v for v in value if isinstance(v, str)}
        return set()

    types: set[str] = set()
    for node in jsonld:
        if not isinstance(node, dict):
            continue
        types |= _type_strs(node.get("@type"))
        for nested in node.get("@graph", []):
            if isinstance(nested, dict):
                types |= _type_strs(nested.get("@type"))
    extra = []
    for node in microdata:
        if isinstance(node, dict) and _type_strs(node.get("@type")) & types:
            continue
        extra.append(node)
    return jsonld + extra


def _page_date(document: Any) -> str:
    """The page's own declared date: modified, else published, else ''.

    trafilatura's date heuristic scans the whole document and lands on
    body dates; the meta declaration is the page's own statement.
    """
    if document is None:
        return ""
    for prop in ("article:modified_time", "article:published_time"):
        hit = document.xpath(f"//meta[@property='{prop}']/@content")
        if hit and hit[0].strip():
            return hit[0].strip()[:10]
    return ""


def _json_ld(document: Any) -> list[Any]:
    """Parsed JSON-LD blocks (script[type=application/ld+json]).

    Invalid blocks are skipped, never fatal: structured data is a bonus
    channel, and a malformed block on an otherwise fine page must not
    cost the page its extraction. Capped like every other surface list.
    """
    out: list[Any] = []
    for node in document.xpath(
        '//script[@type="application/ld+json"]/text()'
    ):
        try:
            parsed = json.loads(node)
        except (ValueError, TypeError):
            continue
        out.append(parsed)
        if len(out) >= _CITATION_LIMIT:
            break
    return out


def surface_fields(body: bytes, url: str) -> dict[str, Any]:
    """Lane-independent DOM surface for extraction lanes that skip
    _surface_fields (render, SPA, social, PDF). Bounded lists, same
    contract as the in-port version: links/images_meta/iframes/citations/
    json_ld/image_variants plus the page metadata. Returns {} for a body
    with no markup."""
    html = _decode(body)
    if not html.strip():
        return {}
    document = _parse(html)
    surface = _surface_fields(html, url, document=document)
    # Metadata rides along: late lanes are exactly the ones that skip the
    # meta pass, and their pages carry the same head tags.
    surface.update(_page_metadata(html, document=document))
    return surface


def _image_metadata(
    document: Any,
    url: str,
    base_parts: Any = None,
    resolve: Any = None,
    elements: Any = None,
) -> list[dict[str, str]]:
    """Image names downstream can read: authored alt text, then URL slugs.

    Alt text wins because it is authored; slugs fill in what the author
    omitted. Names are deduped case-insensitively and capped; generic
    filenames (``logo``, ``icon``) and pure hashes never become names.
    """
    if resolve is None:
        def resolve(raw: str) -> str:
            return _resolve_http(raw, url, base_parts)
    if elements is None:
        elements = document.xpath(
            "//img | //source[@srcset] | //link[@rel='preload' and @as='image']"
        )

    entries: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add(name: str, src: str, source: str) -> None:
        key = name.casefold()
        if not name or key in seen or len(entries) >= _IMAGE_META_LIMIT:
            return
        seen.add(key)
        entries.append({"name": name, "src": src, "source": source})

    for img in elements:
        if img.tag != "img":
            continue
        if len(entries) >= _IMAGE_META_ALT_LIMIT:
            break
        alt = " ".join((img.get("alt") or "").split())[:_IMAGE_ALT_MAX]
        if alt:
            raw = (img.get("src") or "").strip()
            _add(alt, resolve(raw) or raw[:500], "alt")

    for element in elements:
        raw = _image_raw_url(element)
        if not raw:
            continue
        resolved = resolve(raw)
        name = _image_slug(raw, url, base_parts, resolved=resolved)
        if name:
            _add(name, resolved, "url_slug")
    return entries


def _image_raw_url(element: Any) -> str:
    """First image URL an img, source or preload link points at."""
    tag = (element.tag or "").lower()
    if tag == "img":
        return (element.get("src") or "").strip()
    if tag == "source":
        candidates = (element.get("srcset") or "").split(",", 1)[0].split()
        return candidates[0] if candidates else ""
    href = (element.get("href") or "").strip()
    if href:
        return href
    # lxml's HTML parser lowercases attribute names: imageSrcSet -> imagesrcset.
    srcset = element.get("imagesrcset") or element.get("imageSrcSet") or ""
    candidates = srcset.split(",", 1)[0].split()
    return candidates[0] if candidates else ""


def _image_slug(
    raw: str, base: str, base_parts: Any = None, resolved: str | None = None
) -> str:
    """Readable name from an image URL's last path segment, or "".

    Percent-decodes, strips the extension and dash/underscore separators, and
    drops hash-only or generic names. Never invents a name when the URL
    carries none.
    """
    if resolved is None:
        resolved = _resolve_http(raw, base, base_parts)
    if not resolved:
        return ""
    stem = unquote(urlsplit(resolved).path.rsplit("/", 1)[-1])
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]
    stem = _RETINA_SUFFIX_RE.sub("", stem)
    name = " ".join(re.sub(r"[-_]+", " ", stem).split())
    name = " ".join(_NON_NAME_CHARS_RE.sub(" ", name).split())[:_IMAGE_NAME_MAX]
    if len(name) < 2 or not re.search(r"[A-Za-z]", name):
        return ""
    if _HASH_NAME_RE.fullmatch(name) or name.casefold() in _IMAGE_NAME_NOISE:
        return ""
    return name


_SHELL_ANCESTOR_TAGS = frozenset({"nav", "footer", "address", "header"})


def _link_role(anchor: lxml_html.HtmlElement, shell_cache: dict[Any, bool] | None = None) -> str:
    """Classify a link anchor into a shell role. Returns 'skip', 'nav',
    'footer', 'header', or 'content'."""
    tag = (anchor.tag or "").lower()
    classes = anchor.get("class")
    ids = anchor.get("id")
    tokens_lower = ((classes or "") + " " + (ids or "")).lower() if (classes or ids) else ""
    aria_label = anchor.get("aria-label")
    if tag == "button" or (aria_label and "skip" in aria_label.lower()):
        return "skip"
    if "skip" in tokens_lower or (anchor.get("href") or "").strip() == "#":
        return "skip"
    if shell_cache is not None:
        parent = anchor.getparent()
        if parent is None:
            shell_parent = False
        else:
            cached = shell_cache.get(parent)
            if cached is None:
                cached = (
                    parent.tag in _SHELL_ANCESTOR_TAGS
                    or next(parent.iterancestors(*_SHELL_ANCESTOR_TAGS), None) is not None
                )
                shell_cache[parent] = cached
            shell_parent = cached
    else:
        shell_parent = next(anchor.iterancestors(*_SHELL_ANCESTOR_TAGS), None) is not None
    if not shell_parent:
        return "content"
    if any(s in tokens_lower for s in ("nav", "menu", "header", "top-nav", "site-nav")):
        return "nav"
    if any(s in tokens_lower for s in ("footer", "copyright")):
        return "footer"
    return "nav"


def _page_metadata(html: str, document: Any = None) -> dict[str, Any]:
    """Page-level metadata: what the page's own meta tags declare.

    The standard slots keep their canonical names; every other named or
    property meta is carried under its own key, because a metadata field
    that silently drops citation_*, dc.* or vendor tags is not the page's
    metadata. Rendering directives (viewport, theme-color, robots and
    friends) are browser/crawler instructions, not page metadata, and
    stay out. Duplicated keys collapse to arrays; description and
    keywords are prose lists and join instead.
    """
    document = _parse(html) if document is None else document
    if document is None:
        return {}
    values: dict[str, list[str]] = {}
    for element in document.xpath(
        ".//meta[@content][@name or @property] | .//link[@rel='canonical'][@href]"
    ):
        if element.tag == "link":
            values.setdefault("canonical", [])
            if not values["canonical"]:
                values["canonical"].append((element.get("href") or "").strip())
            continue
        for attr in ("name", "property"):
            key = element.get(attr)
            if key is None:
                continue
            slot = f"{attr}:{key}"
            values.setdefault(slot, []).append(
                (element.get("content") or "").strip()
            )
    meta: dict[str, Any] = {}
    # Prose slots join even under their prefixed names (og:description,
    # article:keywords): a duplicated OG tag otherwise ships a list where
    # every consumer expects a string (0195 crashed on .casefold()).
    joined = {"description", "keywords", "og:description", "og:keywords",
              "article:description", "article:keywords"}
    denylist = {"viewport", "theme-color", "robots", "generator",
                "format-detection"}
    deny_prefixes = ("msapplication-", "apple-mobile-")
    for slot, entries in values.items():
        attr, _, key = slot.partition(":")
        if attr == "canonical":
            continue
        if key.lower() in denylist or key.lower().startswith(deny_prefixes):
            continue
        clean = [e for e in entries if e]
        if not clean:
            continue
        if key in joined:
            meta[key] = " ".join(clean)[:400]
        elif len(clean) == 1:
            meta[key] = clean[0][:400]
        else:
            meta[key] = [e[:400] for e in clean]
        if len(meta) >= 60:
            break
    canonical = (values.get("canonical") or [""])[0]
    if canonical:
        meta.setdefault("canonical", canonical)
    # The canonical slots keep their OG-era names.
    renamed = {}
    for key, value in meta.items():
        renamed[key.replace(":", "_") if key.startswith("og:")
                 or key.startswith("article:") else key] = value
    return renamed


def _raw_script_text(html: str) -> str:
    """Script bodies from the raw document, for script-only SPAs.

    shortcut: regex scan + whitespace fold costs ~340ms on a 5MB script body;
    only the script-only-floor branch pays, so it stays off every prose page.
    """
    return " ".join(
        " ".join(match.group(1).split()) for match in _SCRIPT_BLOCK_RE.finditer(html)
    )


_LINK_LIMIT = 500


_IMAGE_LIMIT = 200


_IFRAME_LIMIT = 20


_CITATION_LIMIT = 100


_IMAGE_META_ALT_LIMIT = 40


_IMAGE_META_LIMIT = 80


_IMAGE_NAME_TEXT_LIMIT = 100


_IMAGE_NAME_MAX = 80


_IMAGE_ALT_MAX = 200


_IMAGE_NAME_NOISE = frozenset({"logo", "icon", "image", "img"})


_HASH_NAME_RE = re.compile(r"^[0-9a-f]{8,}$", re.I)


_RETINA_SUFFIX_RE = re.compile(r"@\d+(?:\.\d+)?x$")


_NON_NAME_CHARS_RE = re.compile(r"[^\w&'.()]")


def _decode(body: bytes) -> str:
    if not body:
        return ""
    if body[:4] == b"PK\x03\x04" or body[:5] == b"%PDF-":
        raise PortError("binary document body is not HTML")
    return body.decode("utf-8", errors="replace")


def _parse(html: str) -> Any | None:
    # Boundary parse: any malformed body yields no lxml surface, never a raise.
    try:
        return lxml_html.fromstring(html, parser=_memo_html_parser())
    except Exception:
        return None


_SCRIPT_BLOCK_RE = re.compile(r"<script\b[^>]*>(.*?)</script\s*>", re.I | re.S)
