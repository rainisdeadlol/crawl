"""Byte-budget pin for datamine.extract_route_data (speed-datamine lane).

The profile measured extract_route_data at 8.2% of battery wall, tail-driven:
one 5.3 MB page was 78% of the route-data stage. Its cost is linear in payload
bytes with a ~1 ms/KB constant (decode + _walk), so a multi-MB script is paid
in full to append <= 100 chars. The pin: a 5 MB single-script page must cost a
fixed small bound, must equal its budget prefix, and must still ship the route
data that sits inside the budget.
"""

import json
import time

from crawl._internal import datamine

# Measured minimum that keeps extract_route_data byte-identical on the 6
# script-minable benchmark rows plus all 500 corpus pages.
_BUDGET = 1_546_287
_PROSE = "A readable prose sentence with several real words"


def _synthetic_5mb() -> str:
    # One <script>, the tail page's shape: a small window.__HEAD__ route-data
    # value first, then a ~5 MB window.__NOISE__ JSON payload.
    head = json.dumps({"content": f"{_PROSE} that must survive the budget."})
    items = [{"k": i, "t": f"{_PROSE} noise number {i}"} for i in range(62_000)]
    noise = json.dumps({"items": items}, separators=(",", ":"))
    page = (
        "<html><body><script>window.__HEAD__ = "
        + head
        + "; window.__NOISE__ = "
        + noise
        + ";</script></body></html>"
    )
    assert len(page) > 5_000_000, len(page)
    return page


def test_budget_result_equals_prefix():
    page = _synthetic_5mb()
    got = datamine.extract_route_data(page)
    assert got, "route data inside the budget must still ship"
    assert got == datamine.extract_route_data(page[:_BUDGET])


def test_budget_is_measured_minimum():
    assert datamine._MAX_MINE_BYTES == _BUDGET


def test_budget_bounds_wall_on_5mb_single_script():
    page = _synthetic_5mb()
    start = time.perf_counter()
    datamine.extract_route_data(page)
    elapsed = time.perf_counter() - start
    # Unbounded is ~5 s on this payload; the budget path is ~70 ms. The bar
    # sits 7x above measured so a slow CI box cannot flake it.
    assert elapsed < 0.5, f"5 MB single-script page took {elapsed:.2f}s"
