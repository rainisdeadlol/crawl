"""OpenAPI/Swagger endpoint enumeration from fetched spec documents.

When a crawl hits an OpenAPI v3 or Swagger v2 document, the GET endpoints
it declares are real URLs the engine would otherwise never discover by
following links (they are API routes, not anchors). Only GET endpoints are
considered, a template parameter is filled only from the spec's own
example, enum or default value, and an endpoint whose parameters cannot be
filled is dropped rather than guessed at. Nothing here mutates state: a
route that requires POST is not crawled.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

_MAX_SPEC = 2 * 1024 * 1024
_TEMPLATE = re.compile(r"\{([^{}]+)\}")
_FILL_SOURCES = ("example", "default", "enum")


def _fill_for(param: dict) -> str | None:
    """The spec's own example value for a parameter, if it declares one."""
    schema = param.get("schema") if isinstance(param.get("schema"), dict) else {}
    for source in _FILL_SOURCES:
        for node in (param, schema):
            value = node.get(source)
            if isinstance(value, list):
                value = value[0] if value else None
            if value is not None and not isinstance(value, (dict, list)):
                return str(value)
    return None


def _base_url(spec: dict, base_url: str) -> str:
    """The spec's declared server base: absolute server URLs win, then
    basePath, then the fetched document's origin root. Relative server
    URLs and basePath values resolve against the fetched origin."""
    parts = urlsplit(base_url)
    origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme in {"http", "https"} else ""
    declared = ""
    if isinstance(spec.get("servers"), list) and spec["servers"]:
        first = spec["servers"][0]
        if isinstance(first, dict):
            declared = str(first.get("url") or "")
    if not declared and isinstance(spec.get("basePath"), str):
        declared = spec["basePath"]
    if not declared:
        declared = "/"
    if declared.startswith("/"):
        return origin + declared
    if _TEMPLATE.search(declared):
        # a templated server URL (OpenAPI server variables): nothing to fill
        # from here, so no endpoint is reachable and none is guessed
        return ""
    return declared


def spec_endpoints(raw: str, base_url: str, limit: int = 20) -> list[str]:
    """GET endpoints an OpenAPI/Swagger document declares, params filled.

    Returns [] for anything that is not a spec, is unparseable, or declares
    no fillable GET endpoints. ``base_url`` is the URL the document was
    fetched from; relative server/path values resolve against it."""
    if not raw or len(raw) > _MAX_SPEC:
        return []
    probe = raw.lstrip()
    if not probe.startswith(("{", "[")):
        return []
    try:
        spec = json.loads(probe, strict=False)
    except (ValueError, TypeError):
        return []
    if not isinstance(spec, dict):
        return []
    if "openapi" not in spec and "swagger" not in spec:
        return []
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        return []

    base = _base_url(spec, base_url)
    out: list[str] = []
    for route, operations in paths.items():
        if not isinstance(route, str) or not isinstance(operations, dict):
            continue
        if "get" not in operations:
            continue
        filled = route
        ok = True
        for name in _TEMPLATE.findall(route):
            value = None
            for param in operations["get"].get("parameters") or []:
                if isinstance(param, dict) and param.get("name") == name:
                    value = _fill_for(param)
                    break
            if value is None:
                ok = False
                break
            filled = filled.replace("{" + name + "}", value)
        if not ok or _TEMPLATE.search(filled):
            continue
        if not base:
            continue
        # the server base is an append root: /v2 + /status is /v2/status,
        # not urljoin's last-segment replacement
        candidate = f"{base.rstrip('/')}/{filled.lstrip('/')}"
        parts = urlsplit(candidate)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            continue
        if candidate not in out:
            out.append(candidate)
        if len(out) >= limit:
            break
    return out
