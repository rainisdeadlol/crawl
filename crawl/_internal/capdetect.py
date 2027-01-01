"""Capability-signal lane ranking.

The caller observes capabilities on the response and hands them in as booleans.
Ranking stays pure: it makes no network calls and probes no processes.

Scoring is fixed: the default HTTP+extract pair (http, trafilatura) scores 2,
every other lane 0, and each true signal adds its bonus. Lanes at 0 never
enter the returned list, ties break in ``LANES`` order, and at most four
lanes are returned.

``docx`` sits in the lane vocabulary but this signal contract has no response
observation that promotes it, so it never outranks the default pair.
"""
from __future__ import annotations

LANES: tuple[str, ...] = ("http", "patchright", "trafilatura", "pdf", "docx", "flate")
MAX_LANES = 4
_DEFAULT_PAIR = ("http", "trafilatura")
_FLOOR = 2

# (signal, lane, bonus). Flat and immutable. The no-state scanner bans
# module-level dicts, and this table is the whole routing policy.
_BONUSES: tuple[tuple[str, str, int], ...] = (
    ("http2", "http", 3),
    ("safari_impersonation", "http", 4),
    ("cloudflare", "patchright", 5),
    ("cloudflare", "trafilatura", 1),
    ("js_shell", "patchright", 5),
    ("js_shell", "trafilatura", 1),
    ("pdf", "pdf", 5),
    ("json", "flate", 3),
    ("image", "flate", 3),
)


def select_lanes(signal: dict[str, bool]) -> tuple[str, ...]:
    """Rank lanes for one response, highest score first, at most four.

    Unknown signal keys are ignored, and a false value contributes nothing.
    Pure. Same signal gives the same order, with no globals and no probing.
    """
    scores = {lane: 0 for lane in LANES}
    for lane in _DEFAULT_PAIR:
        scores[lane] = _FLOOR
    for name, lane, bonus in _BONUSES:
        if signal.get(name):
            scores[lane] += bonus
    ranked = sorted(LANES, key=lambda lane: (-scores[lane], LANES.index(lane)))
    return tuple(lane for lane in ranked if scores[lane] > 0)[:MAX_LANES]
