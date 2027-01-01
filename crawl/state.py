from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class CrawlContext:
    request_id: str
    host_leases: dict[str, int] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)
    events_log_path: Path | None = None

    def persist_events(self) -> None:
        """Write the event trail to the run log before any in-memory clear."""
        if self.events_log_path is None:
            return
        # The trail carries fetched URLs: private dir, private file, and
        # O_NOFOLLOW so a planted symlink cannot redirect the append.
        # Telemetry must never break the result it describes.
        try:
            self.events_log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(
                self.events_log_path,
                os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW,
                0o600,
            )
        except OSError:
            return
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            for event in self.events:
                handle.write(json.dumps(event, sort_keys=True) + "\n")

    def release_all(self) -> None:
        self.host_leases.clear()
        self.events.clear()
