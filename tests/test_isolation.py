"""Isolation levels: what each worker's Docker setup really gives (from `docker info` evidence only), and the rule
that agent code may only reach a volunteer's PC through a VM-level sandbox."""
import json
import subprocess
from pathlib import Path

import pytest

from shanidar.worker import probe

RUNC = {"io.containerd.runc.v2": {}, "runc": {}}


@pytest.mark.parametrize("host,info,level,detail", [
    # Windows: Docker Desktop's Linux engine always lives in a VM, but we still want the evidence
    ("windows", {"OSType": "linux", "OperatingSystem": "Docker Desktop", "Runtimes": RUNC,
                 "KernelVersion": "6.6.87.2-microsoft-standard-WSL2"}, "vm", "WSL2"),
    ("windows", {"OSType": "linux", "OperatingSystem": "Docker Desktop", "Runtimes": RUNC,
                 "KernelVersion": "6.10.14-linuxkit"}, "vm", "Hyper-V"),
    ("windows", {"OSType": "windows", "Isolation": "hyperv", "Runtimes": {}}, "vm", "Hyper-V isolation"),
    ("windows", {"OSType": "windows", "Isolation": "process", "Runtimes": {}}, "container", "process isolation"),
    ("windows", {"OSType": "linux", "OperatingSystem": "Some engine", "KernelVersion": "6.1.0"}, "container", "unrecognised"),
    # Linux: plain Docker shares the host kernel, also inside WSL2 (that VM is the owner's own Linux)
    ("linux", {"OSType": "linux", "OperatingSystem": "Ubuntu 24.04", "Runtimes": RUNC, "KernelVersion": "6.8.0"},
     "container", "host kernel"),
    ("linux", {"OSType": "linux", "OperatingSystem": "Kali GNU/Linux", "Runtimes": RUNC,
               "KernelVersion": "6.6.87.2-microsoft-standard-WSL2"}, "container", "host kernel"),
    ("linux", {"OSType": "linux", "Runtimes": {**RUNC, "runsc": {"path": "/usr/local/bin/runsc"}}}, "vm", "gVisor"),
    ("linux", {"OSType": "linux", "Runtimes": {**RUNC, "kata": {"path": "/opt/kata/bin/kata-runtime"}}}, "vm", "Kata"),
    ("linux", {"OSType": "linux", "Runtimes": {**RUNC, "io.containerd.kata.v2": {}}}, "vm", "Kata"),
    # macOS: Linux containers can only run in a VM there
    ("darwin", {"OSType": "linux", "OperatingSystem": "Docker Desktop", "Runtimes": RUNC}, "vm", "macOS"),
    ("darwin", {"OSType": "linux", "OperatingSystem": "OrbStack", "Runtimes": RUNC}, "vm", "OrbStack"),
    # no evidence at all: never assume
    ("linux", {}, "container", ""),
    ("freebsd", {"OSType": "linux"}, "container", "unrecognised"),
])
def test_isolation_is_read_from_evidence(host, info, level, detail):
    out = probe.classify_isolation(host, info)
    assert out["isolation"] == level and detail in out["isolation_detail"]
    assert ("vm_runtime" in out) == (host == "linux" and level == "vm")


def test_vm_runtime_named_for_linux_sandboxes():
    assert probe.classify_isolation("linux", {"Runtimes": {"runsc": {}}})["vm_runtime"] == "runsc"
    assert probe.classify_isolation("linux", {"Runtimes": {"kata-runtime": {}}})["vm_runtime"] == "kata-runtime"
    both = probe.classify_isolation("linux", {"Runtimes": {"runsc": {}, "kata": {}}})
    assert both["vm_runtime"] == "runsc"                                      # gVisor preferred: lighter


def test_docker_info_parses_the_real_command_output(monkeypatch):
    info = {"OSType": "linux", "OperatingSystem": "Docker Desktop", "KernelVersion": "6.6.87.2-microsoft-standard-WSL2",
            "Runtimes": {"nvidia": {}, "runc": {}}}
    monkeypatch.setattr(probe, "os_name", lambda: "windows")
    monkeypatch.setattr(probe.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 0, json.dumps(info), ""))
    d = probe.docker_info()
    assert d["isolation"] == "vm" and d["docker_gpu"] is True and d["docker_os"] == "linux"
    monkeypatch.setattr(probe.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 1, "", "daemon down"))
    assert probe.docker_info() is None


# ---- agent code on volunteers needs a VM sandbox ------------------------------------------------------------------

from fastapi.testclient import TestClient  # noqa: E402

from shanidar.coordinator import agents, scheduler  # noqa: E402
from shanidar.coordinator.app import create_app  # noqa: E402
from shanidar.worker import runners  # noqa: E402

BATCH = {"job_types": ["batch"], "images": ["shanidar/py-numpy:1"], "runtimes": ["docker"], "cpu_cores": 8, "ram_gb": 16}
VM_JOB = {"type": "batch", "user_id": 10, "requirements": {"image": "shanidar/py-numpy:1", "isolation": "vm"}}


def pc(isolation, trusted=False, owner=20):
    return {"id": 1, "state": "online", "trusted": trusted, "owner_user_id": owner,
            "caps": {**BATCH, **({"isolation": isolation} if isolation else {})}}


def test_scheduler_sends_agent_code_to_volunteers_only_with_a_vm():
    assert not scheduler.feasible(VM_JOB, pc("container"))[0]
    assert "VM sandbox" in scheduler.feasible(VM_JOB, pc("container"))[1]
    assert not scheduler.feasible(VM_JOB, pc(None))[0]                       # unknown isolation: no
    assert scheduler.feasible(VM_JOB, pc("vm"))[0]
    assert scheduler.feasible(VM_JOB, pc("container", trusted=True))[0]     # trusted PCs: today's rules
    assert scheduler.feasible(VM_JOB, pc("container", owner=10))[0]         # the user's own PC: today's rules
    plain = {**VM_JOB, "requirements": {"image": "shanidar/py-numpy:1"}}
    assert scheduler.feasible(plain, pc("container"))[0]                    # other batch jobs unchanged


def test_agent_code_placement_depends_on_files():
    spec = {"image": "shanidar/py-numpy:1", "cpus": 1, "memory_mb": 512}
    cls, req = agents.sandbox_placement({"tools": ["run_python", "workspace:3"]}, dict(spec))
    assert cls == "private" and "isolation" not in req                     # Files: trusted or own PCs only
    s = dict(spec)
    cls, req = agents.sandbox_placement({"tools": ["run_python"]}, s)
    assert cls == "public" and req["isolation"] == "vm" and s["isolation"] == "vm" and req["min_cpus"] == 1


def test_end_to_end_volunteer_without_vm_never_gets_agent_code(tmp_path):
    with TestClient(create_app(tmp_path, sweep=False)) as c:
        admin = {"Authorization": f"Bearer {(tmp_path / 'admin.key').read_text()}"}
        code = c.post("/admin/join-codes", json={"uses": 2}, headers=admin).json()["code"]
        vols = {}
        for name, iso in (("plain", "container"), ("vm", "vm")):
            w = c.post("/workers/join", json={"code": code, "name": name, "caps": {**BATCH, "isolation": iso}}).json()
            vols[name] = {"Authorization": f"Bearer {w['token']}"}
        jid = c.post("/jobs", headers=admin, json={"type": "batch", "classification": "public", "requirements": {"isolation": "vm"},
                                                   "spec": {"image": "shanidar/py-numpy:1", "command": ["python", "-c", "1"],
                                                            "cpus": 1, "memory_mb": 512}}).json()["id"]
        assert c.post("/worker/lease", params={"wait": 0}, headers=vols["plain"]).status_code == 204
        assert c.post("/worker/lease", params={"wait": 0}, headers=vols["vm"]).json()["id"] == jid


class Ctx:
    def __init__(self, isolation=None, vm_runtime=None, needs_vm_here=True):
        self.isolation, self.vm_runtime, self.needs_vm_here = isolation, vm_runtime, needs_vm_here


def test_worker_uses_its_vm_runtime_and_refuses_without_one():
    vm = {"isolation": "vm"}
    assert runners.vm_runtime_args(vm, Ctx("vm", "runsc")) == ["--runtime", "runsc"]
    assert runners.vm_runtime_args(vm, Ctx("vm")) == []                       # Docker Desktop: already a VM
    with pytest.raises(RuntimeError, match="needs a VM sandbox"):
        runners.vm_runtime_args(vm, Ctx("container"))                         # a volunteer without one
    assert runners.vm_runtime_args(vm, Ctx("container", needs_vm_here=False)) == []   # trusted / own PC
    assert runners.vm_runtime_args({}, Ctx("container")) == []                # ordinary jobs: unchanged
    from_req = Ctx("vm", "runsc")
    from_req.requirements = {"isolation": "vm"}                               # submitted via POST /jobs
    assert runners.vm_runtime_args({}, from_req) == ["--runtime", "runsc"]
    args = runners.sandbox_args("n", {"image": "img", "command": ["x"]}, Path("/c"), Path("/o"), ["--runtime", "runsc"])
    assert args.index("--runtime") < args.index("img")                      # a docker flag, before the image
