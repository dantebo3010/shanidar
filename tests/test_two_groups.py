"""One PC in two groups: worker ids are given out by each coordinator, so both can have a worker 1 and a job 5. Neither may
touch the other's containers. (A fake docker: it knows names, labels, filters and `rm`.)"""
import re
import subprocess as sp
import sys
from pathlib import Path

import pytest

from shanidar.worker import agent, runners
from tests.test_no_trace import make_worker

ROOT = Path(__file__).resolve().parents[1]


class Docker:
    def __init__(self):
        self.running: dict[str, dict] = {}          # name -> labels

    def run(self, args, **kw):
        out = ""
        if args[:2] == ["docker", "ps"]:
            hits = dict(self.running)
            for f in [args[i + 1] for i, a in enumerate(args) if a == "--filter"]:
                kind, _, want = f.partition("=")
                key, _, value = want.partition("=")
                hits = {n: lab for n, lab in hits.items() if (re.search(want, n) if kind == "name" else lab.get(key) == value)}
            out = "\n".join(hits)
        elif args[:3] == ["docker", "rm", "-f"]:
            for n in args[3:]:
                self.running.pop(n, None)
        return sp.CompletedProcess(args, 0, out, "")

    def start(self, args):
        name = args[args.index("--name") + 1]
        assert name not in self.running, f"docker: the name {name} is already in use"
        self.running[name] = dict(args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "--label")
        return name


@pytest.fixture
def docker(monkeypatch):
    d = Docker()
    monkeypatch.setattr(sp, "run", d.run)
    return d


def two_workers(tmp_path):
    """Worker 1 of group A and worker 1 of group B, on the same PC."""
    out = []
    for g in ("a", "b"):
        home = tmp_path / g
        home.mkdir()
        w = make_worker(home)
        w.id = 1
        out.append(w)
    return out


def start_job(d, w, job_id):
    ctx = agent.JobContext(w, {"id": job_id, "attempts": 1, "owner_job": True})
    name = runners.container_name(ctx)
    sp.run(["docker", "rm", "-f", name], capture_output=True)                   # what run_batch does first
    return d.start(runners.sandbox_args(name, {"image": "img"}, Path("c"), Path("o"), runners.container_labels(ctx)))


def test_starting_one_worker_leaves_the_others_containers_alone(docker, tmp_path):
    a, b = two_workers(tmp_path)
    of_a, of_b = start_job(docker, a, 5), start_job(docker, b, 5)               # the same job number, too
    assert of_a != of_b and set(docker.running) == {of_a, of_b}
    b.cleanup_orphans()                                                       # B restarts after a crash
    assert set(docker.running) == {of_a}
    a.cleanup_orphans()
    assert not docker.running


def test_a_new_id_in_the_same_folder_still_cleans_up_its_own(docker, tmp_path):
    a, _ = two_workers(tmp_path)
    start_job(docker, a, 5)
    a.id = 9                                                                  # it left and joined again
    a.cleanup_orphans()
    assert not docker.running


def test_other_programs_containers_are_never_touched(docker, tmp_path):
    a, _ = two_workers(tmp_path)
    docker.running.update({"shanidar-job-7-w1": {}, "my-database": {}})         # an older version's, and something else
    a.cleanup_orphans()
    assert set(docker.running) == {"shanidar-job-7-w1", "my-database"}


def test_stop_script_removes_only_its_own_workers_containers():
    text = (ROOT / "scripts/stop.ps1").read_text(encoding="utf-8")
    assert "name=shanidar-job-" not in text and "label=shanidar.worker=" in text
    home = ROOT / "data" / "cpu-worker"
    out = sp.run([sys.executable, "-m", "shanidar.worker.agent", "--home", str(home), "--print-tag"], capture_output=True, text=True,
                 cwd=ROOT, timeout=60)
    assert out.stdout.strip() == agent.home_tag(home) and not out.stderr       # what stop.ps1 asks for
