"""Configuration boundary for crawl.

Only immutable ceilings live at module level; no mutable container is shared
across requests.
"""

from __future__ import annotations

MAX_WORKERS = 4
MAX_TASKS_PER_WORKER = 25
DEADLINE_S = 45.0
MAX_RESPONSE_BYTES = 8_388_608
MAX_PDF_BYTES = 32_000_000
MAX_DECOMPRESSED_BYTES = 67_108_864
