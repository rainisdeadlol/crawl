"""One schema decides how extraction surfaces combine."""
from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from crawl.schema import ExtractRecord, PortError

# data carries content, count carries a quantity. Aliases are checked against
# these kinds so a count can never be laundered into data.
FIELD_KINDS = MappingProxyType({
    "title": "data",
    "text": "data",
    "content": "data",
    "markdown": "data",
    "tables": "data",
    "fields": "data",
    "words": "count",
    "word_count": "count",
    "table_count": "count",
    "title_chars": "count",
    "text_chars": "count",
})

# field -> (policy, source order). The first non-empty value wins.
MERGE_SCHEMA = MappingProxyType({
    "title": ("prefer", ("trafilatura", "lxml")),
    "text": ("prefer", ("trafilatura", "lxml")),
    "markdown": ("prefer", ("trafilatura", "lxml")),
    "tables": ("prefer", ("trafilatura", "lxml")),
    "fields": ("fields", ("trafilatura", "lxml")),
    "blocks": ("prefer", ("trafilatura", "lxml")),
    "metadata": ("prefer", ("trafilatura", "lxml")),
})


def check_aliases(aliases: Mapping[str, str]) -> None:
    for target, source in aliases.items():
        target_kind = FIELD_KINDS.get(target)
        source_kind = FIELD_KINDS.get(source)
        if target_kind and source_kind and target_kind != source_kind:
            raise PortError(
                f"alias {source!r} -> {target!r} changes "
                f"{source_kind} into {target_kind}"
            )


def merge_fields(
    sources: Mapping[str, dict[str, Any]],
    aliases: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    aliases = dict(aliases or {})
    check_aliases(aliases)
    # aliases are canonical -> source; incoming keys are source names.
    rename = {source: target for target, source in aliases.items()}
    merged: dict[str, Any] = {}
    for source_fields in sources.values():
        for key, value in source_fields.items():
            if value in (None, "", [], {}):
                continue
            merged.setdefault(rename.get(key, key), value)
    return merged


def merge_records(
    surfaces: Mapping[str, ExtractRecord],
    aliases: Mapping[str, str] | None = None,
) -> ExtractRecord:
    values: dict[str, Any] = {}
    for field, (policy, order) in MERGE_SCHEMA.items():
        if policy == "fields":
            values[field] = merge_fields(
                {name: surfaces[name].fields for name in order if name in surfaces},
                aliases,
            )
        else:
            values[field] = _prefer(field, order, surfaces)
    return ExtractRecord(**values)


def _prefer(
    field: str,
    order: tuple[str, ...],
    surfaces: Mapping[str, ExtractRecord],
) -> Any:
    for name in order:
        if name not in surfaces:
            continue
        value = getattr(surfaces[name], field)
        if isinstance(value, str):
            if value.strip():
                return value
        elif value:
            return value
    if field == "tables":
        return []
    return ""
