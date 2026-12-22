"""The arithmetic behind Knowledge search, kept apart so a faster library can take its place later: anything that offers
these two functions with the same results will do."""
import array
import math
from collections.abc import Iterable, Iterator


def unit(vec: list[float]) -> bytes:
    """A vector scaled to length 1, as float32 bytes: how it is stored."""
    n = math.hypot(*vec) or 1.0
    return array.array("f", [x / n for x in vec]).tobytes()


def scores(query: bytes, vectors: Iterable[bytes]) -> Iterator[float | None]:
    """query · vector for each stored vector, in order; None for one of another length (made by another model). `vectors` can
    be a database cursor: they are not all held in memory at once."""
    q = array.array("f", query)
    for v in vectors:
        yield math.sumprod(q, array.array("f", v)) if len(v) == len(query) else None
