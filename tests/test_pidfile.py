"""scripts/stop.ps1 must only stop processes start.ps1 really started: same PID AND same start time.
Runs the real scripts under Windows PowerShell 5.1 (how the user runs them). Only dummy processes this test
starts are ever at risk."""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
PS = shutil.which("powershell.exe")
pytestmark = pytest.mark.skipif(sys.platform != "win32" or not PS, reason="Windows PowerShell scripts")


def ps(code: str) -> str:
    r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", code],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout


def dummy():
    """A process this test owns."""
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])


def alive(p) -> bool:
    return p.poll() is None


def record(pid_file: Path, procs: dict) -> None:
    """Write pids.json exactly as start.ps1 does (same helper functions)."""
    adds = "; ".join(f"$e['{name}'] = New-PidEntry (Get-Process -Id {p.pid})" for name, p in procs.items())
    ps(f". '{SCRIPTS / 'pidfile.ps1'}'; $e = [ordered]@{{}}; {adds}; Save-PidFile '{pid_file}' $e")


def stop(pid_file: Path) -> str:
    return ps(f"& '{SCRIPTS / 'stop.ps1'}' -PidFile '{pid_file}' -KeepContainers")


@pytest.fixture
def procs():
    started = []
    yield started
    for p in started:
        if alive(p):
            p.kill()


def test_recorded_process_is_stopped(tmp_path, procs):
    p = dummy()
    procs.append(p)
    f = tmp_path / "pids.json"
    record(f, {"coordinator": p})
    doc = json.loads(f.read_text(encoding="utf-8-sig"))
    assert doc["format"] == 2 and doc["procs"]["coordinator"]["pid"] == p.pid and doc["procs"]["coordinator"]["started"]
    out = stop(f)
    p.wait(10)
    assert f"stopped coordinator (pid {p.pid})" in out and not f.exists()


def test_reused_pid_is_never_stopped(tmp_path, procs):
    """After a reboot the same PID belongs to another program: its start time gives it away."""
    p = dummy()
    procs.append(p)
    f = tmp_path / "pids.json"
    record(f, {"gpu_worker": p})
    doc = json.loads(f.read_text(encoding="utf-8-sig"))
    doc["procs"]["gpu_worker"]["started"] = "2026-12-01T08:00:00.0000000Z"   # when "our" process had started
    f.write_text(json.dumps(doc))
    out = stop(f)
    time.sleep(0.5)
    assert alive(p) and "stale" in out and f"gpu_worker (pid {p.pid})" in out and not f.exists()


def test_gone_process_is_cleared_with_one_notice(tmp_path, procs):
    p = dummy()
    f = tmp_path / "pids.json"
    record(f, {"coordinator": p})
    p.kill()
    p.wait(10)
    out = stop(f)
    assert [l for l in out.splitlines() if l.strip()] == [
        f"pids.json was stale (left from before a restart?): ignored and cleared: coordinator (pid {p.pid})"]
    assert not f.exists()


def test_old_format_is_read_but_never_trusted(tmp_path, procs):
    p = dummy()
    procs.append(p)
    f = tmp_path / "pids.json"
    f.write_text(json.dumps({"coordinator": p.pid, "cpu_worker": 999999}))
    out = stop(f)
    time.sleep(0.5)
    assert alive(p) and "older format" in out and "not stopped" in out and not f.exists()


def test_damaged_file_stops_nothing_and_does_not_crash(tmp_path, procs):
    f = tmp_path / "pids.json"
    f.write_text("{not json")
    assert "could not be read" in stop(f) and not f.exists()
    assert "Nothing to stop" in stop(tmp_path / "missing.json")


def test_mixed_file_stops_only_what_is_ours(tmp_path, procs):
    ours, other = dummy(), dummy()
    procs += [ours, other]
    f = tmp_path / "pids.json"
    record(f, {"coordinator": ours, "gpu_worker": other})
    doc = json.loads(f.read_text(encoding="utf-8-sig"))
    doc["procs"]["gpu_worker"]["started"] = "2026-12-01T08:00:00.0000000Z"
    f.write_text(json.dumps(doc))
    out = stop(f)
    ours.wait(10)
    time.sleep(0.5)
    assert alive(other) and "stopped coordinator" in out and "gpu_worker" in out
