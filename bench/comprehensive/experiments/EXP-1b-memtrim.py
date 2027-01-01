"""EXP-B: same UNIQUE-500 run with malloc_trim(0) every 50 pages.

If slope collapses vs EXP-A's 90KB/page, growth is glibc arena retention
(fragmentation), not retained objects. If it persists, something in the
process retains content-derived allocations (content-keyed cache).
"""
import ctypes
import sys

sys.path.insert(0, "~/crawl/bench/comprehensive")
import harness

from crawl.adapters.extract import TrafilaturaExtractPort


def vm_kb(field):
    for line in open("/proc/self/status"):
        if line.startswith(field + ":"):
            return int(line.split()[1]) * 1024
    return None


def slope(series):
    n = len(series)
    mx = sum(p for p, _ in series) / n
    my = sum(b for _, b in series) / n
    den = sum((p - mx) ** 2 for p, _ in series)
    return sum((p - mx) * (b - my) for p, b in series) / den if den else 0.0


libc = ctypes.CDLL("libc.so.6")
port = TrafilaturaExtractPort()
wcxb = harness.wcxb_pages(500)
series = []
for i, p in enumerate(wcxb, 1):
    port.extract(harness.read_page_bytes(p), f"https://expb.test/{p.stem}")
    if i % 50 == 0:
        libc.malloc_trim(0)
        series.append((i, vm_kb("VmRSS")))
print(f"UNIQUE-500-TRIMMED: slope={slope(series):.0f} bytes/page, "
      f"start={series[0][1]//1024}kB end={series[-1][1]//1024}kB")
