"""The PC owner's limits, from <worker home>/limits.json. Re-read every few seconds, so edits apply without
a restart. Everything is optional; a missing or broken file means "no extra limits" (and says so).

{
  "max_cpus": 2,             // CPU cores a job may use (batch jobs needing more are not offered here)
  "max_ram_gb": 4,           // memory a job may use
  "use_gpu": true,           // false: this PC never runs work on its graphics card
  "hours": "22:00-07:00",    // only take new work in this local-time window (may wrap past midnight); null = any time
  "min_free_ram_mb": 1500,   // don't start other people's AI jobs when less RAM than this is free
  "share_while_in_use": false,       // true: keep helping others even while you use the keyboard or mouse
  "only_my_jobs": false,             // true: this PC works for you alone, nobody else in the group
  "manage_models_from_group": false  // true: the group's web page may look up, download, share and remove models on this PC
}
"""
import json
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

FILE_NAME = "limits.json"
_HOURS = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")


@dataclass
class Limits:
    max_cpus: float | None = None
    max_ram_gb: float | None = None
    use_gpu: bool = True
    hours: str | None = None
    min_free_ram_mb: int | None = None
    share_while_in_use: bool = False
    only_my_jobs: bool = False
    manage_models_from_group: bool = False

    def problems(self) -> list[str]:
        out = []
        if self.max_cpus is not None and not (isinstance(self.max_cpus, (int, float)) and self.max_cpus > 0):
            out.append("max_cpus must be a positive number")
        if self.max_ram_gb is not None and not (isinstance(self.max_ram_gb, (int, float)) and self.max_ram_gb > 0):
            out.append("max_ram_gb must be a positive number")
        if not isinstance(self.use_gpu, bool):
            out.append("use_gpu must be true or false")
        for name in ("share_while_in_use", "only_my_jobs", "manage_models_from_group"):
            if not isinstance(getattr(self, name), bool):
                out.append(f"{name} must be true or false")
        if self.hours is not None and parse_hours(self.hours) is None:
            out.append('hours must look like "22:00-07:00" (or null for any time)')
        if self.min_free_ram_mb is not None and not (isinstance(self.min_free_ram_mb, int) and self.min_free_ram_mb >= 0):
            out.append("min_free_ram_mb must be a whole number >= 0")
        return out


def parse_hours(text: str) -> tuple[int, int] | None:
    """'22:00-07:00' -> (start, end) in minutes after midnight; None if malformed."""
    m = _HOURS.match(text or "")
    if not m:
        return None
    h1, m1, h2, m2 = map(int, m.groups())
    if h1 > 24 or h2 > 24 or m1 > 59 or m2 > 59:
        return None
    return h1 * 60 + m1, h2 * 60 + m2


def within_hours(hours: str | None, at: datetime | None = None) -> bool:
    if not hours:
        return True
    span = parse_hours(hours)
    if span is None:
        return True  # a typo must not silently stop the PC from ever working; problems() reports it
    start, end = span
    at = at or datetime.now()
    m = at.hour * 60 + at.minute
    if start == end:
        return True
    return start <= m < end if start < end else (m >= start or m < end)  # window wrapping past midnight


def load(home: Path) -> tuple[Limits, list[str]]:
    """(limits, problems). Unknown keys and bad values are reported, never fatal."""
    p = Path(home) / FILE_NAME
    if not p.exists():
        return Limits(), []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("the file must contain a JSON object")
    except (OSError, ValueError) as e:
        return Limits(), [f"{p} could not be read ({e}); no extra limits are applied"]
    known = Limits.__dataclass_fields__
    probs = [f"unknown setting '{k}' (ignored)" for k in data if k not in known]
    lim = Limits(**{k: v for k, v in data.items() if k in known})
    bad = lim.problems()
    if bad:  # drop only the bad settings, keep the good ones
        defaults = Limits()
        for f in known:
            single = Limits(**{f: getattr(lim, f)})
            if single.problems():
                setattr(lim, f, getattr(defaults, f))
        probs += [b + " (ignored)" for b in bad]
    return lim, probs


def write_default(home: Path, cpu_cores: int, ram_gb: float) -> Path:
    """First install: a sensible starting point the owner can edit (half the cores, a quarter of the RAM)."""
    p = Path(home) / FILE_NAME
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        lim = Limits(max_cpus=max(1, cpu_cores // 2), max_ram_gb=max(1.0, round(ram_gb / 4, 1)), use_gpu=True,
                     hours=None, min_free_ram_mb=1500)
        p.write_text(json.dumps(asdict(lim), indent=2) + "\n", encoding="utf-8")
    return p


def apply_to_caps(caps: dict, lim: Limits) -> dict:
    """What this PC offers, after the owner's limits (the scheduler only places jobs that fit)."""
    caps = dict(caps)
    if lim.max_cpus is not None:
        caps["cpu_cores"] = min(caps.get("cpu_cores", 1), lim.max_cpus)
    if lim.max_ram_gb is not None:
        caps["ram_gb"] = min(caps.get("ram_gb", 0), lim.max_ram_gb)
    if not lim.use_gpu:
        caps.update(gpu_name=None, vram_gb=0, accelerator="none", docker_gpu=False)
    caps["owner_limits"] = {k: v for k, v in asdict(lim).items()
                            if v is not None and not (k in ("share_while_in_use", "only_my_jobs", "manage_models_from_group") and v is False)}
    caps["only_my_jobs"] = lim.only_my_jobs
    return caps


class LiveLimits:
    """Cached view of limits.json, re-read at most every `every` seconds."""

    def __init__(self, home: Path, every: float = 5.0):
        self.home, self.every, self._at, self._mtime = Path(home), every, 0.0, None
        self.limits, self.problems = Limits(), []

    def get(self) -> Limits:
        if time.monotonic() - self._at >= self.every:
            self._at = time.monotonic()
            p = self.home / FILE_NAME
            mtime = p.stat().st_mtime if p.exists() else None
            if mtime != self._mtime:
                self._mtime = mtime
                self.limits, self.problems = load(self.home)
                for msg in self.problems:
                    print(f"[limits] {msg}")
        return self.limits
