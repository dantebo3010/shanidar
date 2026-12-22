"""Reads the few facts we need from a GGUF model file's header: its architecture, size of context, chat template.

This runs OUTSIDE the sandbox, on files anyone may have made, so every length in the file is checked against what is
really there before it is used. (llama.cpp's own reader has had memory-corruption bugs in exactly this place, which is
why models from outside our catalogue only ever run inside the OS sandbox.)
"""
import io
import struct
from pathlib import Path

SCALAR = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
MAX_KEYS, MAX_KEY, MAX_TEXT = 20_000, 1 << 16, 1 << 24
MAX_KEPT = 64 << 20         # everything kept from one header together: a big crafted file must not fill this PC's memory


class GgufError(Exception):
    pass


class _End(Exception):
    """The bytes we have end here. Normal for the first part of a download, an error for a whole file."""


def read(source: Path | bytes, want: tuple[str, ...] = (), partial: bool = False) -> dict:
    """{key: value} from the header. Arrays (the vocabulary) are skipped: their value is None.
    partial: `source` is only the beginning of the file, so stop quietly where it ends."""
    if isinstance(source, bytes):
        return _read(io.BytesIO(source), len(source), "this file", want, partial)
    with open(source, "rb") as f:
        return _read(f, source.stat().st_size, source.name, want, partial)


def _read(f, size: int, name: str, want, partial: bool) -> dict:
    out: dict = {}

    def take(n: int) -> bytes:
        if n > size - f.tell():
            raise _End()
        return f.read(n)

    def skip(n: int) -> None:
        if n > size - f.tell():
            raise _End()
        f.seek(n, 1)

    def num(fmt: str):
        return struct.unpack(fmt, take(struct.calcsize(fmt)))[0]

    def text(limit: int) -> str:
        n = num("<Q")
        if n > limit:
            raise GgufError(f"{name} is damaged or not a real model: a {n}-byte text in its header")
        return take(n).decode("utf-8", errors="replace")

    def value(t: int):
        if t == 8:
            return text(MAX_TEXT)
        if t == 9:
            item, n = num("<I"), num("<Q")
            if item == 8:
                for _ in range(n):              # ends at the file's end at the latest: each item takes 8 bytes or more
                    skip(num("<Q"))
            elif item in SCALAR:
                skip(struct.calcsize(SCALAR[item]) * n)
            else:
                raise GgufError(f"{name}: unsupported list type {item} in its header")
            return None
        if t not in SCALAR:
            raise GgufError(f"{name}: unknown value type {t} in its header")
        return num(SCALAR[t])

    try:
        if take(4) != b"GGUF":
            raise GgufError(f"{name} is not a GGUF model file")
        version = num("<I")
        if not 2 <= version <= 3:
            raise GgufError(f"{name}: GGUF version {version} is not supported")
        num("<Q")                               # how many tensors: not needed
        keys = num("<Q")
        if keys > MAX_KEYS:
            raise GgufError(f"{name} is damaged or not a real model: {keys} header entries")
        kept = 0
        for _ in range(keys):
            key = text(MAX_KEY)
            v = value(num("<I"))
            if not want or key in want or key == "general.architecture":
                kept += len(key) + (len(v) if isinstance(v, str) else 0) + 200
                if kept > MAX_KEPT:
                    raise GgufError(f"{name} is damaged or not a real model: its header holds far more text than a model needs")
                out[key] = v
    except _End:
        if not partial:
            raise GgufError(f"{name} is cut short or damaged (its header ends too early)") from None
    return out


def plain(s: str, limit: int = 300) -> str:
    """Text that came from a model file or its page, safe to print: no control characters (they can rewrite a terminal)."""
    return "".join(c if c.isprintable() else " " for c in s)[:limit]


def count(meta: dict, key: str, default: int = 0, limit: int = 1 << 24) -> int:
    """A whole number from the header, or the default if it is missing or absurd."""
    v = meta.get(key)
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= limit else default
