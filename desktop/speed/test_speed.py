"""python -m pytest desktop/speed   Knowledge's arithmetic with the Rust library and with Python: the same tests for both.
Build it first (cargo build --release in this folder), or set SHANIDAR_SPEED_LIB to the built library."""
import array
import math
import os
import random
import sys
from pathlib import Path

import pytest

from shanidar.coordinator import vectors

NAME = {"win32": "shanidar_speed.dll", "darwin": "libshanidar_speed.dylib"}.get(sys.platform, "libshanidar_speed.so")
LIB = os.environ.get("SHANIDAR_SPEED_LIB") or str(Path(__file__).parent / "target/release" / NAME)
pytestmark = pytest.mark.skipif(not hasattr(vectors, "use"), reason="this vectors.py has no choice of library yet")


@pytest.fixture(params=["python", "rust"])
def version(request):
    if request.param == "rust" and not Path(LIB).exists():
        pytest.skip("the Rust library isn't built")
    assert vectors.use(LIB if request.param == "rust" else None) == request.param
    yield request.param
    vectors.use(None)


def vec(r, n):
    return array.array("f", (r.gauss(0, 1) for _ in range(n))).tobytes()


@pytest.mark.parametrize("dim", [1, 7, 8, 9, 384, 768, 1023])
def test_same_scores_as_the_exact_sum(version, dim):
    r = random.Random(dim)
    q, vs = vec(r, dim), [vec(r, dim) for _ in range(50)]
    want = [math.fsum(a * b for a, b in zip(array.array("f", q), array.array("f", v))) for v in vs]
    assert list(vectors.scores(q, vs)) == pytest.approx(want, abs=1e-9, rel=1e-12)


def test_other_lengths_are_skipped_in_place(version):
    q = vectors.unit([1.0, 2.0, 2.0])
    out = list(vectors.scores(q, [q, vec(random.Random(1), 4), b"", q]))
    assert out == [pytest.approx(1), None, None, pytest.approx(1)]
    assert list(vectors.scores(q, [])) == [] and list(vectors.scores(q, [b"", b"1234"])) == [None, None]


def test_a_big_collection_is_not_held_in_memory(version, monkeypatch):
    monkeypatch.setattr(vectors, "BATCH", 10)
    read = []

    def cursor():
        for i in range(35):
            read.append(i)
            yield vectors.unit([1.0, float(i)])
    out = vectors.scores(vectors.unit([1.0, 0.0]), cursor())
    next(out)
    assert len(read) <= 10
    assert len(list(out)) == 34 and len(read) == 35


@pytest.mark.parametrize("bad", ["nope.dll", __file__])
def test_a_missing_or_broken_library_means_python(bad):
    assert vectors.use(bad) == "python"
    q = vectors.unit([3.0, 4.0])
    assert list(vectors.scores(q, [q])) == [pytest.approx(1)]
