"""python -m pytest desktop/speed   Both versions pass the same tests. Build first: cargo build --release in this folder,
or set SHANIDAR_SPEED_LIB to the built library."""
import array
import math
import os
import random
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import speed  # noqa: E402

NAME = {"win32": "shanidar_speed.dll", "darwin": "libshanidar_speed.dylib"}.get(sys.platform, "libshanidar_speed.so")
LIB = Path(os.environ.get("SHANIDAR_SPEED_LIB") or HERE / "target/release" / NAME)


@pytest.fixture(params=["python", "rust"])
def version(request):
    if request.param == "rust" and not speed.load(LIB):
        pytest.skip("the Rust library isn't built")
    yield request.param
    speed.load(None)


def vec(r, n):
    return array.array("f", (r.gauss(0, 1) for _ in range(n))).tobytes()


@pytest.mark.parametrize("dim", [1, 7, 8, 9, 384, 768, 1023])
def test_same_scores_as_plain_arithmetic(version, dim):
    r = random.Random(dim)
    q, vs = vec(r, dim), [vec(r, dim) for _ in range(50)]
    want = [sum(a * b for a, b in zip(array.array("f", q), array.array("f", v))) for v in vs]
    assert speed.scores(q, vs) == pytest.approx(want, abs=1e-3, rel=1e-4)


def test_other_lengths_are_skipped_in_place(version):
    r = random.Random(1)
    q = speed.unit([1.0, 2.0, 2.0])
    out = speed.scores(q, [q, vec(r, 4), b"", q])
    assert out == [pytest.approx(1), None, None, pytest.approx(1)]
    assert speed.scores(q, []) == [] and speed.scores(b"", [q]) == [None]


def test_same_order(version):
    r = random.Random(2)
    q, vs = speed.unit([r.gauss(0, 1) for _ in range(768)]), [speed.unit([r.gauss(0, 1) for _ in range(768)]) for _ in range(300)]
    want = sorted(range(300), key=lambda i: -math.fsum(a * b for a, b in zip(array.array("f", q), array.array("f", vs[i]))))[:12]
    got = speed.scores(q, vs)
    assert sorted(range(300), key=lambda i: -got[i])[:12] == want


def test_unit():
    assert math.hypot(*array.array("f", speed.unit([3.0, 4.0]))) == pytest.approx(1)
    assert speed.unit([0.0, 0.0]) == bytes(8)


def test_a_missing_library_is_not_an_error():
    assert speed.load("nope.dll") is False
