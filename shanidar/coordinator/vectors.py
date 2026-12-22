"""The arithmetic behind Knowledge search. scores() uses Shanidar's small Rust library (desktop/speed) when SHANIDAR_SPEED_LIB
points at it, as the desktop app does, and plain Python otherwise. Both give the same results; IN_USE says which one it is."""
import array
import ctypes
import math
import os
from collections.abc import Iterable, Iterator
from itertools import islice

BATCH = 2000                   # vectors handed to the library at a time: about 6 MB, however big the collection is
IN_USE, _lib = "python", None


def use(path: str | None) -> str:
    """Choose the library at `path`, or Python if there is none or it can't be loaded. Returns the one in use."""
    global IN_USE, _lib
    IN_USE, _lib = "python", None
    if path:
        try:
            lib = ctypes.CDLL(path)
            lib.shanidar_dots.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_void_p]
            lib.shanidar_dots.restype = ctypes.c_int
            IN_USE, _lib = "rust", lib
        except (OSError, AttributeError) as e:
            print(f"[knowledge] the fast search library can't be used ({e}): searching with Python, which is slower")
    return IN_USE


use(os.environ.get("SHANIDAR_SPEED_LIB"))


def unit(vec: list[float]) -> bytes:
    """A vector scaled to length 1, as float32 bytes: how it is stored."""
    n = math.hypot(*vec) or 1.0
    return array.array("f", [x / n for x in vec]).tobytes()


def scores(query: bytes, vectors: Iterable[bytes]) -> Iterator[float | None]:
    """query · vector for each stored vector, in order; None for one of another length (made by another model). `vectors` can
    be a database cursor: they are not all held in memory at once."""
    q = array.array("f", query)
    if _lib is None or not query:
        for v in vectors:
            yield math.sumprod(q, array.array("f", v)) if len(v) == len(query) else None
        return
    vectors = iter(vectors)
    while batch := list(islice(vectors, BATCH)):
        same = [v for v in batch if len(v) == len(query)]
        joined, out = array.array("f", b"".join(same)), array.array("d", bytes(8 * len(same)))
        if same and _lib.shanidar_dots(q.buffer_info()[0], joined.buffer_info()[0], len(q), len(same), out.buffer_info()[0]) != 0:
            raise RuntimeError("the fast search library refused these vectors")
        got = iter(out)
        for v in batch:
            yield next(got) if len(v) == len(query) else None
