"""Scores for Knowledge search: the Rust library when it's there, the same arithmetic in Python when it isn't."""
import array
import ctypes
import math
from pathlib import Path

_lib = None


def load(path: Path | str | None) -> bool:
    """Use the Rust library at `path` (None: go back to Python). False if it can't be loaded."""
    global _lib
    _lib = None
    if path is None:
        return False
    try:
        lib = ctypes.CDLL(str(path))
        lib.shanidar_dots.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_void_p]
        lib.shanidar_dots.restype = ctypes.c_int
    except (OSError, AttributeError):
        return False
    _lib = lib
    return True


def scores(query: bytes, vectors: list[bytes]) -> list[float | None]:
    """query · vector for each stored float32 vector. None for one of another length (another model made it)."""
    same = [v for v in vectors if len(v) == len(query)]
    if not query or not same:
        return [None] * len(vectors)
    if _lib is not None:
        q, vs = array.array("f", query), array.array("f")
        vs.frombytes(b"".join(same))
        out = array.array("f", bytes(4 * len(same)))
        if _lib.shanidar_dots(q.buffer_info()[0], vs.buffer_info()[0], len(q), len(same), out.buffer_info()[0]) != 0:
            raise RuntimeError("shanidar-speed refused the vectors")
        got = iter(out)
    else:
        q = array.array("f", query)
        got = (math.sumprod(q, array.array("f", v)) for v in same)
    return [next(got) if len(v) == len(query) else None for v in vectors]


def unit(vec: list[float]) -> bytes:
    """A vector scaled to length 1, as float32 bytes. (Python is fast enough here with the right functions.)"""
    n = math.hypot(*vec) or 1.0
    return array.array("f", [x / n for x in vec]).tobytes()
