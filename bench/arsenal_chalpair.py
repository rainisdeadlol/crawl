"""is_challenge: the byte-scan fast path for ASCII bodies.

The current implementation decodes + lowercases the whole body per call
(1.13 ms on the 141 KB fixture, 3 calls/crawl in pipeline.py). The
markers are ASCII, so for a pure-ASCII body the scan can run on the
lowered BYTES: bytes.translate with the ASCII lowercase table is
C-speed and byte-identical to decode('utf-8','ignore').lower() for
ASCII content (str.lower on ASCII == the A-Z byte map; isascii() is a
C-speed check). Non-ASCII bodies keep the original path exactly, so
the Unicode case-folding edges (Kelvin sign, U+0130) stay correct.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from crawl.adapters import flaresolverr as fs  # noqa: E402

_LOWER = bytes.maketrans(bytes(range(65, 91)), bytes(range(97, 123)))


def is_challenge_fast(body: bytes) -> bool:
    if len(body) > fs._CHALLENGE_MAX_BYTES:
        return False
    if body.isascii():
        lowered = body.translate(_LOWER)
        _MB = [m.encode() for m in fs._CHALLENGE_MARKERS]
        return sum(m in lowered for m in _MB) >= 2
    return fs.is_challenge(body)


def main():
    import random

    rng = random.Random(9)
    # the identity cases: pure-ASCII bodies (the fast path) must match
    # the original exactly; non-ASCII bodies go through the original
    cases = [
        b"<html><body>Just a moment...</body></html>",
        b"<html><body>JUST A MOMENT</body></html>",
        b"<html><body>please verify you are human</body></html>",
        b"<html><body>verify you are human. Just a moment.</body></html>",
        b"<html><body>a perfectly normal article page with words</body></html>",
        b"", b"x",
        b"<html><body>one marker only: just a moment</body></html>",
        b"Got 200 OK fine content " * 3000,
    ]
    bad = 0
    for c in cases:
        if is_challenge_fast(c) != fs.is_challenge(c):
            bad += 1
            print("MISMATCH:", c[:60])
    # the non-ASCII bodies: the original path must be taken (identity trivial)
    uni = "<html><body>veri\u0130fy \u212a just a moment</body></html>".encode()
    assert is_challenge_fast(uni) == fs.is_challenge(uni), "non-ascii path"
    # the fuzz: ASCII bodies with random marker fragments
    markers = list(fs._CHALLENGE_MARKERS)[:3]
    for _ in range(500):
        parts = []
        for _ in range(rng.randint(0, 6)):
            if rng.random() < 0.5 and markers:
                m = rng.choice(markers)
                # random case mangling
                m = "".join(ch.upper() if rng.random() < 0.4 else ch for ch in m)
                parts.append(m)
            else:
                parts.append("".join(rng.choice("abcdefgh ") for _ in range(rng.randint(1, 20))))
        body = ("<html><body>" + " ".join(parts) + "</body></html>").encode()
        if is_challenge_fast(body) != fs.is_challenge(body):
            bad += 1
            print("FUZZ MISMATCH:", body[:80])
    print(f"### is_challenge fast-path differential: {bad} mismatches")
    return bad


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
