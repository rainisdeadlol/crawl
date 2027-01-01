from __future__ import annotations

from datetime import UTC, datetime

# Required keys per event, beyond the always-present request_id and timestamp.
REQUIRED_KEYS: dict[str, tuple[str, ...]] = {
    "crawl.start": ("url",),
    "crawl.done": ("status",),
    "row.start": ("url",),
    "row.done": ("status",),
    "fetch.start": ("url",),
    "fetch.done": ("url", "status"),
    "cache.hit": ("url",),
    "cache.miss": ("url",),
    "worker.start": ("worker_id",),
    "worker.died": ("worker_id", "exit_code"),
    "browser.start": ("context_id",),
    "browser.killed": ("pid",),
    "retry.scheduled": ("url", "attempt"),
    "state.init": (),
    "state.mutate": ("key",),
    "state.destroy": (),
    "watchdog.stop": ("reason",),
}

ALLOWED_EVENTS = frozenset(REQUIRED_KEYS)


def emit(name: str, **fields: object) -> dict:
    if name not in ALLOWED_EVENTS:
        raise ValueError(f"unknown event: {name}")
    event = {
        "event": name,
        "timestamp": datetime.now(UTC).isoformat(),
        **fields,
    }
    for key in ("request_id", "timestamp", *REQUIRED_KEYS[name]):
        if key not in event:
            raise ValueError(f"missing {key}")
    return event
