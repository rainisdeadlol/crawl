"""Change digest: report what moved by reading the cache's stored rows.

The digest never re-diffs. `changed` and `changes` are the fields the
pipeline wrote next to each body hash, so the report shows exactly what a
monitor crawl shipped. No network, no crawl: index row -> result row -> text.
"""

from __future__ import annotations

from crawl import config
from crawl.adapters.cache import default_cache_port


def render(urls: list[str]) -> str:
    """Human-readable digest: one block per URL, changed ones carry from/to."""
    cache = default_cache_port()
    try:
        lines = [f"crawl digest: {len(urls)} urls"]
        for url in urls:
            index = cache.index_get(url)
            if index is None:
                lines.append(f"not seen    {url}")
                continue
            row = cache.get_result(_result_key(cache, index, url))
            if row is None:
                lines.append(f"changed=?   {url}")
                continue
            fields = row["fields"]
            if fields.get("changed") is not True:
                lines.append(f"changed=false  {url}")
                continue
            lines.append(f"changed=true   {url}")
            changes = fields.get("changes")
            if not isinstance(changes, dict):
                continue
            for name in sorted(changes):
                delta = changes[name]
                if not isinstance(delta, dict):
                    continue
                if "from" in delta and "to" in delta:
                    lines.append(
                        f"  {name}: from {_show(delta['from'])} to {_show(delta['to'])}"
                    )
                elif "from" in delta:
                    lines.append(f"  {name}: removed {_show(delta['from'])}")
                elif "to" in delta:
                    lines.append(f"  {name}: added {_show(delta['to'])}")
        return "\n".join(lines) + "\n"
    finally:
        cache.close()


def _show(value) -> str:
    """Short repr: a list-valued diff stays one digest line, not a dump."""
    shown = repr(value)
    return shown if len(shown) <= 160 else shown[:157] + "..."


def _result_key(cache, index: dict, url: str) -> str:
    """Key of the result row for a URL's current body hash.

    shortcut: the key embeds deadline, query and final URL; digest rebuilds it
    with the CLI defaults (config deadline, no query). A URL crawled with a
    non-default deadline or query reports ``changed=?`` until the index row
    also stores the result key.
    """
    body_hash = index["body_hash"]
    fetch = cache.get(url)
    replay_url = (fetch.final_url or fetch.url) if fetch is not None else url
    return f"result:{body_hash}:{config.DEADLINE_S!r}::{replay_url}"
