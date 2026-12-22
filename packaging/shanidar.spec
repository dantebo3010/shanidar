# One folder with one or two programs that share their files (see build.py):
#   shanidar         the command line
#   shanidar-helper  the desktop app's helper, if SHANIDAR_BUILD_HELPER points to its helper.py
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

REPO = Path(SPECPATH).parent
box = REPO / "shanidar/runner/ossandbox"
common = dict(
    pathex=[str(REPO)],
    hiddenimports=collect_submodules("shanidar") + collect_submodules("uvicorn"),
    datas=[(str(REPO / "shanidar/coordinator/static"), "shanidar/coordinator/static"),
           # run as plain files inside the OS sandbox, where only the standard library exists
           *((str(p), "shanidar/runner/ossandbox") for p in box.glob("*.py"))],
    excludes=["tkinter", "pytest", "_pytest", "webview", "PyInstaller"],
)
scripts = [("shanidar", str(REPO / "packaging/shanidar_cli.py"))]
if os.environ.get("SHANIDAR_BUILD_HELPER"):
    scripts.append(("shanidar-helper", os.environ["SHANIDAR_BUILD_HELPER"]))
parts = []
for name, script in scripts:
    a = Analysis([script], **common)
    parts += [EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name=name, console=True, upx=False), a.binaries, a.datas]
COLLECT(*parts, name="shanidar", upx=False)
