"""Everything the desktop app carries besides itself, in <output>/shanidar/ (needs Rust and Shanidar's dependencies):

    uv run --with-requirements packaging/requirements.txt python desktop/build.py desktop/dist

That is the packaged Shanidar (packaging/build.py: the command line and this app's helper, sharing their files) plus the small
Rust library that makes Knowledge search faster. Tauri then puts the folder inside the app (app/tauri.conf.json)."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIBRARY = {"win32": "shanidar_speed.dll", "darwin": "libshanidar_speed.dylib"}.get(sys.platform, "libshanidar_speed.so")

out = Path(sys.argv[1]).resolve()
subprocess.run(["cargo", "build", "--release", "--locked"], cwd=HERE / "speed", check=True)
subprocess.run([sys.executable, str(HERE.parent / "packaging/build.py"), str(out), "--helper", str(HERE / "helper/helper.py")], check=True)
target = Path(os.environ.get("CARGO_TARGET_DIR") or HERE / "speed/target")
shutil.copy2(target / "release" / LIBRARY, out / "shanidar/_internal" / LIBRARY)
print(f"added {LIBRARY}")
