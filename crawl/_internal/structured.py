"""Bounded JSON-LD and microdata mining: structured data that survives thin page text.

The JSON-LD forward scan is bounded so hostile HTML with many unclosed script
opens cannot turn extraction into an O(opens x body) scan. The microdata walk
runs over an already-parsed lxml tree and is capped by item count and nesting
depth for the same reason.
"""
from __future__ import annotations

import html as html_lib
import json
import re

_MAX_BLOCK = 256 * 1024
_OPEN = re.compile(r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>", re.I)
_KEYS = (
    "name", "headline", "description", "price", "priceCurrency",
    "ratingValue", "reviewCount", "availability", "sku", "author",
    "publisher", "datePublished",
)
_NESTED = ("offers", "aggregateRating")
_MD_HREF_TAGS = ("a", "area", "link")
_MD_SRC_TAGS = ("audio", "embed", "iframe", "img", "source", "track", "video")
_MD_VALUE_TAGS = ("data", "meter")
_MD_MAX_DEPTH = 32


def _repair(raw: str) -> list:
    candidates = [raw]
    if "<![CDATA[" in raw:
        candidates.append(raw.replace("<![CDATA[", "").replace("]]>", ""))
    unescaped = html_lib.unescape(candidates[-1]).strip().rstrip(",")
    candidates.append(unescaped)
    candidates.append(re.sub(r",\s*([}\]])", r"\1", unescaped))
    for candidate in candidates:
        if not candidate:
            continue
        try:
            return [json.loads(candidate, strict=False)]
        except (ValueError, TypeError):
            continue
    return _jsonld_cascade(raw)


# --- last-resort repair chain ----------------------------------------------
# Stages adapted from extruct's extruct/jsonld.py (BSD-3-Clause,
# Copyright Scrapinghub) and its comment stripper from jstyleson (MIT).
# Each stage runs only when the previous one still fails to parse, and
# well-formed JSON passes through every stage untouched.

_ESCAPE_SEQUENCE = re.compile(r"\\(u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)", re.S)
_VALID_ESCAPE_CHARS = set('"\\bfnrt')


def _repair_escape(match):
    escape = match.group(1)
    if len(escape) == 5 and escape[0] == "u":
        return match.group(0)  # \uXXXX, the only multi-character JSON escape
    if len(escape) == 3 and escape[0] == "x":
        # JavaScript hex escape; JSON only understands the \uXXXX form
        return "\\u00" + escape[1:]
    if escape in _VALID_ESCAPE_CHARS:
        return match.group(0)
    if escape == "'":
        # a JavaScript habit; a single quote needs no escaping in JSON
        return escape
    # most likely a literal backslash that was never escaped, as in a Windows
    # path or a regular expression, so keep it rather than lose a character
    return "\\\\" + escape


def _repair_escapes(script):
    """Rewrite JavaScript escape sequences JSON does not allow (\\', \\x27).

    Other stray backslashes are doubled rather than dropped, so this is a
    no-op on well-formed JSON."""
    return _ESCAPE_SEQUENCE.sub(_repair_escape, script)


# Framing pages use to hide JSON-LD from HTML/XML parsers: HTML comments,
# CDATA sections, and the JavaScript line comments that often accompany
# them. HTML allows a comment to end with either "-->" or "--!>".
_FRAMING_TOKENS = re.compile(r"//|/\*|\*/|<!--|--!?>|<!\[CDATA\[|\]\]>|\s+")


def _is_framing_line(line):
    """Whether a line consists only of wrapper framing and whitespace."""
    return not _FRAMING_TOKENS.sub("", line)


def _strip_framing(script):
    """Drop wrapper framing lines from both ends of a script.

    Only whole lines, and only from the ends, so ``//`` sequences inside
    JSON string values are left alone."""
    lines = script.split("\n")
    start, end = 0, len(lines)
    while start < end and _is_framing_line(lines[start]):
        start += 1
    while end > start and _is_framing_line(lines[end - 1]):
        end -= 1
    return "\n".join(lines[start:end])


_JSON_SPACE = " \t\r\n"
_STRUCTURAL_CHARS = set(",}]:")


def _skip_space(script, index):
    while index < len(script) and script[index] in _JSON_SPACE:
        index += 1
    return index


def _repair_quotes(script):
    """Escape double quotes that appear inside a JSON string.

    A quote closes the string only when the next non-space character is
    structural; anywhere else it is content the page failed to escape. A
    quote sitting right before a structural character is still read as the
    end of the string, so this can truncate a value, but it cannot alter
    well-formed JSON, where every closing quote is followed by a structural
    character."""
    out = []
    index = 0
    length = len(script)
    in_string = False
    while index < length:
        char = script[index]
        if not in_string:
            out.append(char)
            in_string = char == '"'
            index += 1
        elif char == "\\" and index + 1 < length:
            # an escape sequence, consumed whole
            out.append(script[index : index + 2])
            index += 2
        elif char == '"':
            lookahead = _skip_space(script, index + 1)
            if lookahead >= length or script[lookahead] in _STRUCTURAL_CHARS:
                out.append(char)
                in_string = False
            else:
                out.append('\\"')
            index += 1
        else:
            out.append(char)
            index += 1
    return "".join(out)


def _decode_leading_values(script):
    """Decode as many complete JSON values as ``script`` starts with.

    Pages sometimes append junk to an otherwise valid value (a stray closing
    brace, a stray semicolon), or concatenate several values in one script.
    Anything left over once no further value can be decoded is dropped."""
    decoder = json.JSONDecoder(strict=False)
    values = []
    index = _skip_space(script, 0)
    while index < len(script):
        try:
            value, index = decoder.raw_decode(script, index)
        except ValueError:
            break
        values.append(value)
        index = _skip_space(script, index)
    return values


def _dispose_js_comments(text):
    """Clear // and /**/ comments, string-aware, and strip trailing commas.

    Adapted from jstyleson (MIT). The character walk tracks string state so
    a ``https://`` inside a value is never mistaken for a comment."""
    result_str = list(text)
    escaped = False
    normal = True
    sl_comment = False
    ml_comment = False
    quoted = False
    a_step_from_comment = False
    a_step_from_comment_away = False
    former_index: int | None = None

    for index, char in enumerate(text):
        if escaped:
            escaped = False
            continue
        if a_step_from_comment:
            if char != "/" and char != "*":
                a_step_from_comment = False
                normal = True
                continue
        if char == '"':
            if normal and not escaped:
                quoted = True
                normal = False
            elif quoted and not escaped:
                quoted = False
                normal = True
        elif char == "\\":
            if normal or quoted:
                escaped = True
        elif char == "/":
            if a_step_from_comment:
                a_step_from_comment = False
                sl_comment = True
                normal = False
                former_index = index - 1
            elif a_step_from_comment_away:
                a_step_from_comment_away = False
                normal = True
                ml_comment = False
                if former_index is not None:
                    for i in range(former_index, index + 1):
                        result_str[i] = ""
            elif normal:
                a_step_from_comment = True
                normal = False
        elif char == "*":
            if a_step_from_comment:
                a_step_from_comment = False
                ml_comment = True
                normal = False
                former_index = index - 1
            elif ml_comment:
                a_step_from_comment_away = True
        elif char == "\n":
            if sl_comment:
                sl_comment = False
                normal = True
                for i in range(former_index, index + 1):
                    result_str[i] = ""

    # Trailing commas: a ',' right before a closing bracket, whitespace
    # skipped, is dropped the same way jstyleson drops it.
    cleaned = "".join(result_str)
    return re.sub(r",\s*([}\]])", r"\1", cleaned)


def _js_loads(script):
    return json.loads(_dispose_js_comments(script), strict=False)


def _jsonld_cascade(raw: str) -> list:
    """Five-stage repair for blocks the simple candidates cannot parse.

    Stage order follows extruct: plain, framing strip + JS-comment strip,
    escape repair, unescaped-quote repair, leading-values decode. Each
    stage runs only when the previous one still fails."""
    stripped = _strip_framing(raw)
    scripts = [
        raw,
        stripped,
        _repair_escapes(stripped),
        _repair_quotes(_repair_escapes(stripped)),
    ]
    for script in scripts:
        try:
            value = _js_loads(script)
        except (ValueError, TypeError):
            continue
        return value if isinstance(value, list) else [value]
    # A trailing // comment with no newline after it survives every _js_loads
    # stage (the stripper clears comments on newline), so the values decoder
    # gets comment-free input and just drops the leftover line as junk.
    return _decode_leading_values(_dispose_js_comments(scripts[-1]))


def jsonld(html: str, limit: int = 5) -> list[dict]:
    """Parse ld+json nodes, unwrapping @graph. Malformed blocks are skipped."""
    if not html:
        return []
    out: list[dict] = []
    cursor = 0
    while True:
        match = _OPEN.search(html, cursor)
        if match is None:
            break
        start = match.end()
        close = html.find("</script>", start, start + _MAX_BLOCK)
        if close < 0:
            cursor = start + _MAX_BLOCK
            continue
        cursor = close + len("</script>")
        raw = html[start:close].strip()
        if not raw or len(raw) > _MAX_BLOCK:
            continue
        for parsed in _repair(raw):
            context = None
            if isinstance(parsed, dict):
                if isinstance(parsed.get("@graph"), list):
                    context = parsed.get("@context")
                    parsed = parsed["@graph"]
                else:
                    parsed = [parsed]
            if not isinstance(parsed, list):
                continue
            for item in parsed:
                if not isinstance(item, dict) or not any(
                    key in item for key in ("@type", "name", "headline")
                ):
                    continue
                node = {
                    key: value for key, value in item.items()
                    if key != "@context" and not key.startswith("$$")
                }
                if context is not None:
                    node = {"@context": context, **node}
                out.append(node)
                if len(out) >= limit:
                    return out
    return out


def _md_text(el) -> str:
    return " ".join("".join(el.itertext()).split())


def _md_value(el, seen: set, depth: int):
    """Property value per the microdata spec: nested item, URL attr, or text."""
    if "itemscope" in el.attrib:
        return _md_item(el, seen, depth + 1)
    tag = el.tag if isinstance(el.tag, str) else ""
    if tag in _MD_HREF_TAGS:
        return el.get("href") or ""
    if tag in _MD_SRC_TAGS:
        return el.get("src") or ""
    if tag == "object":
        return el.get("data") or ""
    if tag == "meta":
        return el.get("content") or ""
    if tag in _MD_VALUE_TAGS:
        return el.get("value") or ""
    if tag == "time":
        return el.get("datetime") or ""
    if tag == "input" and "value" in el.attrib:
        return el.get("value") or ""
    if el.get("content") is not None:
        return el.get("content") or ""
    return _md_text(el)


def _md_collect(scope, props: dict, seen: set, depth: int, include_self: bool = False) -> None:
    """Append (property name, value) pairs found under scope to props.

    A nested itemscope owns its subtree: its own properties are extracted when
    the scope element itself is a property, and the subtree is not walked here.
    """
    names = (scope.get("itemprop") or "").split() if "itemprop" in scope.attrib else []
    if include_self and names:
        value = _md_value(scope, seen, depth)
        if value is not None:
            for name in names:
                props.setdefault(name, []).append(value)
        if "itemscope" in scope.attrib:
            return
    stack = [child for child in reversed(list(scope)) if isinstance(child.tag, str)]
    while stack:
        child = stack.pop()
        names = (child.get("itemprop") or "").split() if "itemprop" in child.attrib else []
        if "itemscope" in child.attrib:
            if names:
                value = _md_value(child, seen, depth)
                if value is not None:
                    for name in names:
                        props.setdefault(name, []).append(value)
            continue
        if names:
            value = _md_value(child, seen, depth)
            for name in names:
                props.setdefault(name, []).append(value)
        stack.extend(c for c in reversed(list(child)) if isinstance(c.tag, str))


def _md_item(el, seen: set, depth: int):
    """One itemscope as a JSON-LD-shaped node: @type, @id, flat properties."""
    if depth >= _MD_MAX_DEPTH:
        return _md_text(el)
    seen.add(el)
    node: dict = {}
    types = (el.get("itemtype") or "").split()
    if types:
        node["@type"] = types[0] if len(types) == 1 else types
    itemid = (el.get("itemid") or "").strip()
    if itemid:
        node["@id"] = itemid
    props: dict[str, list] = {}
    _md_collect(el, props, seen, depth)
    for refid in (el.get("itemref") or "").split():
        ref = el.xpath("id($rid)[1]", rid=refid)
        if ref and ref[0] is not el:
            _md_collect(ref[0], props, seen, depth, include_self=True)
    if not props and not types and not itemid:
        return None
    for name, values in props.items():
        node[name] = values[0] if len(values) == 1 else values
    if not props:
        # extruct's fallback for a typed item with no properties
        node["value"] = _md_text(el)
    return node


def microdata(root, limit: int = 5) -> list[dict]:
    """Walk itemscope elements of an lxml tree into JSON-LD-shaped nodes.

    itemtype -> @type and itemid -> @id keep the source's own identifiers;
    properties flatten to the top level so summary() and JSON-LD consumers
    read them without a second shape. Items reached as nested properties are
    not repeated at the top level.
    """
    if root is None:
        return []
    out: list[dict] = []
    seen: set = set()
    for el in root.xpath("descendant-or-self::*[@itemscope]"):
        if el in seen:
            continue
        node = _md_item(el, seen, 0)
        if isinstance(node, dict):
            out.append(node)
            if len(out) >= limit:
                break
    return out


def summary(nodes: list[dict], text: str, min_chars: int = 200) -> str:
    """Fill a short text surface from structured fields, including nested offers."""
    if not nodes or len(text.strip()) >= min_chars * 3:
        return ""
    lines: list[str] = []
    for item in nodes[:5]:
        for key in _KEYS:
            value = item.get(key)
            if isinstance(value, dict):
                value = value.get("name") or value.get("value")
            if value is None:
                for nested in _NESTED:
                    child = item.get(nested)
                    if isinstance(child, dict) and key in child:
                        value = child[key]
                        break
            if isinstance(value, str) and value.strip() and value not in lines:
                lines.append(f"{key}: {value.strip()[:160]}")
    return "\n".join(lines)
