"""The packaged program (packaging/) and the one-command installers. The real builds run in CI (the "cli" job)."""
import subprocess
import sys
from pathlib import Path

import pytest

from shanidar import frozen

ROOT = Path(__file__).resolve().parents[1]


def play(*args, before=""):
    """Run frozen.start() in a process that says it is a packaged program."""
    code = f"import sys; sys.frozen = True; sys.argv = ['shanidar', *{list(args)!r}]; {before}\nfrom shanidar import frozen\nfrozen.start()\n" \
           "import os; print('went on', sys.stdout.encoding, os.environ.get('LD_LIBRARY_PATH'))"
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT, timeout=60)


def test_the_program_plays_python_inside_the_sandbox(tmp_path):
    script = tmp_path / "s.py"
    script.write_text("import sys\nif __name__ == '__main__':\n    print('script', sys.argv[1:])\n")
    assert play("-I", "-S", str(script), "a", "b").stdout == "script ['a', 'b']\n"
    assert play("-I", "-S", "-c", "print('child-ok')").stdout == "child-ok\n"
    assert play("pull", "-I").stdout.startswith("went on utf-8")


def test_programs_it_starts_get_the_systems_own_libraries():
    env = "import os; os.environ.update(LD_LIBRARY_PATH='/package', {})"
    assert play("list", before=env.format("LD_LIBRARY_PATH_ORIG='/mine'")).stdout.split()[-1] == "/mine"
    assert play("list", before=env.format("")).stdout.split()[-1] == "None"


def test_an_ordinary_python_is_left_alone(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["shanidar", "-I", "-S", "nothing.py"])
    assert not frozen.packaged() and frozen.start() is None


@pytest.mark.parametrize("name", ["install.ps1", "install.sh"])
def test_installers_need_no_git_and_no_admin(name):
    text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
    text.encode("ascii")
    assert "git+" not in text and "git clone" not in text and "archive/refs/heads/master.zip" in text
    assert "no git" in text and "sudo" not in text.replace("no sudo", "") and "uv tool uninstall shanidar" in text
