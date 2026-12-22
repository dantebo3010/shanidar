"""Package Shanidar for this system, so it runs without Python:

    uv run --with-requirements packaging/requirements.txt python packaging/build.py dist [--helper desktop/helper/helper.py]

Gives <output>/shanidar/ (the folder to ship) and <output>/shanidar-<system>-<machine>.zip or .tar.gz. Build on the system you
build for. A folder, not one big file: a single file unpacks itself into a temporary folder at every start, which is slow, looks
suspicious to virus scanners, and would have the sandbox read from that folder."""
import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--helper", type=Path, help="also build the desktop app's helper from this helper.py")
    a = p.parse_args()
    out = a.out.resolve()
    env = {**os.environ, **({"SHANIDAR_BUILD_HELPER": str(a.helper.resolve())} if a.helper else {})}
    subprocess.run([sys.executable, "-m", "PyInstaller", str(HERE / "shanidar.spec"), "--noconfirm", "--log-level", "WARN",
                    "--distpath", str(out), "--workpath", str(out / "work")], check=True, env=env)
    shutil.rmtree(out / "work", ignore_errors=True)
    folder = out / "shanidar"
    machine = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(platform.machine().lower(), platform.machine().lower())
    system = {"darwin": "macos"}.get(platform.system().lower(), platform.system().lower())
    archive = shutil.make_archive(str(out / f"shanidar-{system}-{machine}"), "zip" if os.name == "nt" else "gztar", out, "shanidar")
    size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
    print(f"{folder}: {size / 2**20:.0f} MB in {sum(1 for f in folder.rglob('*') if f.is_file())} files; "
          f"{Path(archive).name}: {Path(archive).stat().st_size / 2**20:.0f} MB")


if __name__ == "__main__":
    main()
