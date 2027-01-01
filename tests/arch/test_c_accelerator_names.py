"""The C accelerator build script must produce the exact .so name each loader opens.

A mismatch is silent: the loader falls back to Python and its test skips
("C ... accelerator not built"), so CI stays green while the accelerator is
never exercised. tests/unit/test_trafilatura_patches.py was skipped in every
fresh clone because bench/build_c.sh wrote `_link_density_accel_bin.so` while
crawl/_internal/link_density_accel.py opens `_link_density_bin.so`.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOADERS = (
    "crawl/_internal/collapse_c.py",
    "crawl/_internal/content_region.py",
    "crawl/_internal/link_density_accel.py",
)


def test_build_script_writes_every_loader_so_name():
    script = (ROOT / "bench/build_c.sh").read_text()
    built = set(re.findall(r'out="([^"]+\.so)"', script))
    expected = set()
    for rel in LOADERS:
        text = (ROOT / rel).read_text()
        expected.update(re.findall(r'with_name\("([^"]+\.so)"\)', text))
    assert expected, "no loader .so names found"
    assert expected <= built, f"loaders open {sorted(expected - built)}, build_c.sh writes {sorted(built)}"
