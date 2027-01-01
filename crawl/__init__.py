import re

from crawl._internal import quiet_warnings  # noqa: F401 - must run before the imports below

# The extraction pipeline builds dynamic regex patterns from the per-page
# tag sets (prune_unwanted_sections); the stdlib 512-entry re cache thrashes
# on them: 2,449 cache-miss compiles per 3 crawls measured, 4.7 ms/crawl of
# pure compile CPU. 4096 entries absorb every distinct pattern in practice;
# measured 0 compiles on the same workload. Pure cache sizing: no behavior
# change.
re._MAXCACHE = 4096

# crawl.api is the heavy import chain (asyncio + curl_cffi). The thin daemon
# client (`python -m crawl <url>` with a live daemon) must not pay it on
# every invocation, so the API re-exports resolve on first attribute access,
# like __version__ below. `from crawl import crawl` keeps working.
_API_NAMES = ("crawl", "crawl_frontier", "crawl_many")


def __getattr__(name: str):
    """Resolve heavy names lazily (see the comment above _API_NAMES)."""
    if name == "__version__":
        from importlib.metadata import PackageNotFoundError, version

        try:
            # Single source of truth is the installed distribution (pyproject version).
            return version("slash-crawl")
        except PackageNotFoundError:  # source tree without installation
            return "0.2.2"
    if name in _API_NAMES:
        import importlib

        value = getattr(importlib.import_module("crawl.api"), name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_API_NAMES))


__all__ = ["crawl", "crawl_many", "crawl_frontier"]
