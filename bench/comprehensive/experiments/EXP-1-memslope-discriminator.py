"""EXP-A discriminator: RSS growth over 500 repeats of ONE page vs 500 unique pages.

Flat slope on repeats = growth tracks content diversity (cache/fragmentation),
rising slope on repeats = live leak in the extraction path.
Run: delete the scratch verifier after green per house rule.
"""
import gc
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


def run(pages, label, every=50):
    port = TrafilaturaExtractPort()
    series = []
    for i, (name, body) in enumerate(pages, 1):
        port.extract(body, f"https://exp.test/{name}")
        if i % every == 0:
            series.append((i, vm_kb("VmRSS")))
    s = slope(series)
    print(f"{label}: slope={s:.0f} bytes/page over {len(pages)} pages, "
          f"start_rss={series[0][1]//1024}kB end_rss={series[-1][1]//1024}kB")
    return s


wcxb = harness.wcxb_pages(500)
bodies = [(p.stem, harness.read_page_bytes(p)) for p in wcxb]
run(bodies, "UNIQUE-500")
one = bodies[0]
run([(one[0], one[1])] * 500, "REPEAT-500")
