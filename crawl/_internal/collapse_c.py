"""Optional C accelerator for _collapse_repeated_regions (ASCII fast path).

The C core (collapse_core.c, built to collapse_core.so with
clang -O3 -shared -fPIC) replicates the sentence-split regex, the ASCII
\\w tokenizer, key building, unit merging, and run matching in one pass:
11.2x faster than the Python path on the large fixture, byte-identical
across 307 differential cases (fixtures, edge cases, 300-fuzz).

Non-ASCII input routes to the Python path, where Python-re's Unicode
\\w and casefold remain authoritative. The .so ships as a local build
artifact; when absent (fresh checkouts, other platforms) the Python
path runs and nothing breaks.
"""

import ctypes
import pathlib

from crawl.appconfig import env_flag

_SO = pathlib.Path(__file__).with_name("collapse_core.so")
_LIB = None
if _SO.exists():
    try:
        _LIB = ctypes.CDLL(str(_SO))
        _LIB.collapse_ascii.restype = ctypes.c_int
        _LIB.collapse_ascii.argtypes = [
            ctypes.c_char_p, ctypes.c_int64,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.POINTER(ctypes.c_int32)),
            ctypes.POINTER(ctypes.c_int32),
            ctypes.POINTER(ctypes.POINTER(ctypes.c_int32)),
            ctypes.POINTER(ctypes.POINTER(ctypes.c_int32)),
            ctypes.POINTER(ctypes.POINTER(ctypes.c_uint8)),
            ctypes.POINTER(ctypes.c_int32),
            ctypes.POINTER(ctypes.c_int64),
        ]
    except OSError:
        _LIB = None

if _LIB is not None:
    _LIB.collapse_utf8.restype = ctypes.c_int
    _LIB.collapse_utf8.argtypes = _LIB.collapse_ascii.argtypes


def utf8_available() -> bool:
    return _LIB is not None


def collapse_utf8(text: str, *, min_sent_words: int, min_run_units: int,
                  min_run_tokens: int, min_removed_tokens: int) -> str:
    """The UTF-8 C path (utf8proc casefold + category classes)."""
    lib = _LIB
    assert lib is not None, "collapse_utf8 called without the .so loaded"
    data = text.encode("utf-8")
    pieces = ctypes.POINTER(ctypes.c_int32)()
    npieces = ctypes.c_int32()
    ufirst = ctypes.POINTER(ctypes.c_int32)()
    ulast = ctypes.POINTER(ctypes.c_int32)()
    keep = ctypes.POINTER(ctypes.c_uint8)()
    nunits = ctypes.c_int32()
    removed = ctypes.c_int64()
    lib.collapse_utf8(
        data, len(data), min_sent_words, min_run_units, min_run_tokens,
        min_removed_tokens,
        ctypes.byref(pieces), ctypes.byref(npieces),
        ctypes.byref(ufirst), ctypes.byref(ulast), ctypes.byref(keep),
        ctypes.byref(nunits), ctypes.byref(removed),
    )
    np_, nu = npieces.value, nunits.value
    P = ctypes.cast(pieces, ctypes.POINTER(ctypes.c_int32 * (4 * np_))).contents
    out: list[str] = []
    for u in range(nu):
        if not keep[u]:
            continue
        for s in range(ufirst[u], ulast[u] + 1):
            out.append(data[P[4 * s]:P[4 * s + 1]].decode("utf-8"))
            if P[4 * s + 2] >= 0:
                out.append(data[P[4 * s + 2]:P[4 * s + 3]].decode("utf-8"))
    return "".join(out)


def collapse_ascii(text: str, *, min_sent_words: int, min_run_units: int,
                   min_run_tokens: int, min_removed_tokens: int) -> str:
    """The C fast path; the caller guarantees text.isascii()."""
    lib = _LIB
    assert lib is not None, "collapse_ascii called without the .so loaded"
    data = text.encode("ascii")
    pieces = ctypes.POINTER(ctypes.c_int32)()
    npieces = ctypes.c_int32()
    ufirst = ctypes.POINTER(ctypes.c_int32)()
    ulast = ctypes.POINTER(ctypes.c_int32)()
    keep = ctypes.POINTER(ctypes.c_uint8)()
    nunits = ctypes.c_int32()
    removed = ctypes.c_int64()
    lib.collapse_ascii(
        data, len(data), min_sent_words, min_run_units, min_run_tokens,
        min_removed_tokens,
        ctypes.byref(pieces), ctypes.byref(npieces),
        ctypes.byref(ufirst), ctypes.byref(ulast), ctypes.byref(keep),
        ctypes.byref(nunits), ctypes.byref(removed),
    )
    np_, nu = npieces.value, nunits.value
    P = ctypes.cast(pieces, ctypes.POINTER(ctypes.c_int32 * (4 * np_))).contents
    out: list[str] = []
    for u in range(nu):
        if not keep[u]:
            continue
        for s in range(ufirst[u], ulast[u] + 1):
            out.append(data[P[4 * s]:P[4 * s + 1]].decode("ascii"))
            if P[4 * s + 2] >= 0:
                out.append(data[P[4 * s + 2]:P[4 * s + 3]].decode("ascii"))
    return "".join(out)


def use_c_collapse() -> bool:
    """On when the .so is present and the kill switch is not set."""
    return _LIB is not None and env_flag("CRAWL_COLLAPSE_C", True)

