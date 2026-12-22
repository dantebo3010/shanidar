"""Package the helper: python desktop/helper/build.py <output folder>   (needs Shanidar's dependencies and requirements.txt)

Gives <output folder>/shanidar-helper/: one program and its files, no Python needed on the PC.
SHANIDAR_SRC can point at another copy of the repo."""
import os
import sys
from pathlib import Path

import PyInstaller.__main__

HERE = Path(__file__).resolve().parent
SRC = Path(os.environ.get("SHANIDAR_SRC") or HERE.parents[1]).resolve()
out = Path(sys.argv[1]).resolve()
data = os.pathsep
PyInstaller.__main__.run([
    str(HERE / "helper.py"), "--name", "shanidar-helper", "--onedir", "--console", "--noconfirm", "--noupx",
    "--distpath", str(out), "--workpath", str(out / "work"), "--specpath", str(out / "work"),
    "--paths", str(SRC), "--collect-submodules", "shanidar", "--collect-submodules", "uvicorn",
    "--add-data", f"{SRC / 'shanidar/coordinator/static'}{data}shanidar/coordinator/static",
    # Run as plain files inside the OS sandbox, which has only the standard library
    "--add-data", f"{SRC / 'shanidar/runner/ossandbox'}/*.py{data}shanidar/runner/ossandbox",
    "--exclude-module", "tkinter", "--exclude-module", "pytest", "--exclude-module", "webview",
])
