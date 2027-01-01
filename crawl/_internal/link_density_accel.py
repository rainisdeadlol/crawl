"""ctypes loader for _link_density_bin.so (the trafilatura port)."""
import ctypes
from pathlib import Path

_LIB = None


def _c_node_ptr(el):
    """the libxml2 node pointer behind an lxml element (the layout is
    validated per call by the caller)"""
    return ctypes.c_void_p.from_address(id(el) + 24).value

def _init() -> None:
    global _LIB
    if _LIB is not None:
        return
    so = Path(__file__).with_name("_link_density_bin.so")
    if not so.exists():
        return
    try:
        lib = ctypes.CDLL(str(so))
        lib.link_density.restype = ctypes.c_int
        lib.link_density.argtypes = [
            ctypes.c_void_p, ctypes.c_int,
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
        ]
        _LIB = lib
    except OSError:
        _LIB = None


def available() -> bool:
    return _LIB is not None


def link_density_c(el, favor_precision: bool) -> tuple[bool, bool]:
    """The C decision for an lxml element (the caller guarantees the
    element came from the same lxml build the .so was validated on)."""
    r = ctypes.c_int()
    s = ctypes.c_int()
    ptr = ctypes.c_void_p.from_address(id(el) + 24).value
    _LIB.link_density(
        ctypes.c_void_p(ptr), 1 if favor_precision else 0,
        ctypes.byref(r), ctypes.byref(s),
    )
    return bool(r.value), bool(s.value)

