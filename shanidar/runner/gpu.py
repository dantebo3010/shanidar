"""Which GPU this PC has (any vendor), and how much memory a model may use on it.

Each OS has a pure parser (tested with fixtures) and a thin reader:
  Windows  the display adapters' registry keys: vendor id from MatchingDeviceId, VRAM from
           HardwareInformation.qwMemorySize (a 64-bit value; Win32_VideoController.AdapterRAM stops at 4 GB)
  Linux    /sys/class/drm/card*/device: vendor id, amdgpu's mem_info_vram_total
  macOS    sysctl: hw.optional.arm64, machdep.cpu.brand_string, hw.memsize (Apple Silicon memory is unified)

Vendors: 0x10de NVIDIA, 0x1002 AMD, 0x8086 Intel; "apple" for Apple Silicon.
"""
import os
import platform
import re
import subprocess
from pathlib import Path

VENDORS = {"10de": "nvidia", "1002": "amd", "8086": "intel"}
RANK = {"nvidia": 3, "amd": 2, "apple": 2, "intel": 1}   # several adapters: prefer the strongest
APPLE_SHARE = float(os.environ.get("SHANIDAR_UNIFIED_MEMORY_SHARE", "0.66"))   # of total RAM, on Apple Silicon
VIRTUAL = ("microsoft basic", "remote display", "virtual", "parsec", "meta virtual")


def _none() -> dict:
    return {"vendor": "none", "name": None, "memory_mb": None, "unified": False, "source": None}


def _best(gpus: list[dict]) -> dict:
    real = [g for g in gpus if g["vendor"] in RANK and not any(v in (g["name"] or "").lower() for v in VIRTUAL)]
    if not real:
        return _none()
    return max(real, key=lambda g: (RANK[g["vendor"]], g["memory_mb"] or 0))


# ---------- Windows ----------
def parse_windows(adapters: list[dict]) -> dict:
    """adapters: registry values of each display adapter key (DriverDesc, MatchingDeviceId,
    HardwareInformation.qwMemorySize / HardwareInformation.MemorySize)."""
    gpus = []
    for a in adapters:
        m = re.search(r"ven_([0-9a-f]{4})", str(a.get("MatchingDeviceId", "")).lower())
        vendor = VENDORS.get(m.group(1)) if m else None
        mem = a.get("HardwareInformation.qwMemorySize") or a.get("HardwareInformation.MemorySize")
        if isinstance(mem, (bytes, bytearray)):
            mem = int.from_bytes(mem[:8], "little")
        gpus.append({"vendor": vendor, "name": a.get("DriverDesc"), "unified": False, "source": "registry",
                     "memory_mb": int(mem) // 2**20 if isinstance(mem, int) and mem > 0 else None})
    return _best(gpus)


def _read_windows() -> list[dict]:
    import winreg
    out, base = [], r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
        for i in range(64):
            try:
                sub = winreg.EnumKey(root, i)
            except OSError:
                break
            if not sub.isdigit():
                continue
            try:
                with winreg.OpenKey(root, sub) as k:
                    vals = {}
                    for name in ("DriverDesc", "MatchingDeviceId", "HardwareInformation.qwMemorySize",
                                 "HardwareInformation.MemorySize"):
                        try:
                            vals[name] = winreg.QueryValueEx(k, name)[0]
                        except OSError:
                            pass
                    out.append(vals)
            except OSError:
                continue
    return out


# ---------- Linux ----------
def parse_linux(drm: Path) -> dict:
    """drm: /sys/class/drm (or a test folder shaped like it)."""
    gpus = []
    for card in sorted(drm.glob("card[0-9]*")):
        if "-" in card.name:          # connectors like card0-HDMI-A-1
            continue
        dev = card / "device"
        try:
            vid = (dev / "vendor").read_text().strip().lower().removeprefix("0x")
        except OSError:
            continue
        vendor = VENDORS.get(vid)
        mem = None
        try:
            mem = int((dev / "mem_info_vram_total").read_text().strip()) // 2**20   # amdgpu
        except (OSError, ValueError):
            pass
        name = {"amd": "AMD Radeon", "intel": "Intel graphics", "nvidia": "NVIDIA GPU"}.get(vendor)
        gpus.append({"vendor": vendor, "name": name, "memory_mb": mem, "unified": False, "source": "sysfs"})
    return _best(gpus)


# ---------- macOS ----------
def parse_macos(sysctl: dict) -> dict:
    """sysctl: {"hw.optional.arm64": "1", "machdep.cpu.brand_string": "Apple M2", "hw.memsize": "17179869184"}"""
    if str(sysctl.get("hw.optional.arm64", "0")).strip() != "1":
        return _none()   # Intel Macs: no Metal backend in our pinned builds; they run on the CPU
    total = int(sysctl.get("hw.memsize") or 0) // 2**20
    return {"vendor": "apple", "name": (sysctl.get("machdep.cpu.brand_string") or "Apple Silicon").strip(),
            "memory_mb": total or None, "unified": True, "source": "sysctl"}


def _read_macos() -> dict:
    out = {}
    for key in ("hw.optional.arm64", "machdep.cpu.brand_string", "hw.memsize"):
        r = subprocess.run(["sysctl", "-n", key], capture_output=True, text=True, timeout=5)
        out[key] = r.stdout.strip() if r.returncode == 0 else ""
    return out


# ---------- all together ----------
def detect() -> dict:
    """The strongest real GPU on this PC: {vendor, name, memory_mb, unified, source}. Never raises."""
    try:
        s = platform.system().lower()
        if s == "windows":
            return parse_windows(_read_windows())
        if s == "linux":
            return parse_linux(Path("/sys/class/drm"))
        if s == "darwin":
            return parse_macos(_read_macos())
    except Exception:
        pass
    return _none()


def usable_mb(info: dict) -> int | None:
    """Memory a model may use on this GPU. SHANIDAR_GPU_MEMORY_MB overrides. Apple Silicon shares RAM with the
    system, so only a share of it (2/3 by default). Unknown: None (the runner then picks a modest context)."""
    forced = os.environ.get("SHANIDAR_GPU_MEMORY_MB")
    if forced:
        return int(forced)
    mem = info.get("memory_mb")
    if not mem:
        return None
    return int(mem * APPLE_SHARE) if info.get("unified") else mem
