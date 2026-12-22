"""Shanidar as a packaged program (PyInstaller): no Python on the PC, so where Shanidar needs one inside the OS sandbox, this
program plays that part itself. Shared by the command line and the desktop app's helper."""
import os
import runpy
import sys


def packaged() -> bool:
    return bool(getattr(sys, "frozen", False))


def start() -> None:
    """Call this first in a packaged program. If it was started as `<program> -I -S script.py ...` or `... -c code`, which is how
    Shanidar starts Python in the sandbox, it runs that with the standard library and exits."""
    if not packaged():
        return
    # On Linux the packager points programs we start at its own copies of system libraries. They must get the system's.
    for name in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        before = os.environ.pop(f"{name}_ORIG", None)
        if before:
            os.environ[name] = before
        elif name in os.environ:
            del os.environ[name]
    if sys.argv[1:3] != ["-I", "-S"]:
        for stream in (sys.stdin, sys.stdout, sys.stderr):       # a packaged program ignores PYTHONIOENCODING
            if stream is not None and not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace")
        return
    sys.argv = sys.argv[3:]
    if sys.argv[0] == "-c":
        exec(sys.argv[1], {"__name__": "__main__"})
    else:
        runpy.run_path(sys.argv[0], run_name="__main__")
    sys.stdout.flush()
    os._exit(0)
