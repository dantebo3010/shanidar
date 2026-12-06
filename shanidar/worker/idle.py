"""Owner-first detection. Runs entirely on the contributor's PC; only the resulting yes/no "paused"
flag is ever sent to the coordinator — never what the owner is doing.

Signals (opt-in with --auto-pause):
  * keyboard/mouse used within the last N seconds (Windows only; other OSes skip this check)
  * the GPU is busy while this worker is NOT running a job (e.g. the owner started a game)
"""
import ctypes
import sys


def seconds_since_input() -> float | None:
    if sys.platform != "win32":
        return None

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return None
    return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0


def gpu_utilization() -> int | None:
    try:
        import pynvml
        pynvml.nvmlInit()
        u = pynvml.nvmlDeviceGetUtilizationRates(pynvml.nvmlDeviceGetHandleByIndex(0)).gpu
        pynvml.nvmlShutdown()
        return int(u)
    except Exception:
        return None


def owner_busy(running_job: bool, input_grace_s: float = 120, gpu_busy_pct: int = 40) -> str | None:
    """Reason the owner needs the PC right now, or None."""
    idle = seconds_since_input()
    if idle is not None and idle < input_grace_s:
        return f"owner active ({idle:.0f}s since last input)"
    if not running_job:
        u = gpu_utilization()
        if u is not None and u >= gpu_busy_pct:
            return f"GPU in use by another program ({u}%)"
    return None
