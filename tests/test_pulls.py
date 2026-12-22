"""Model pull: owners download models onto their own PCs; progress is visible; caps refresh afterwards."""
import json

import pytest
from fastapi.testclient import TestClient

from shanidar.coordinator.app import create_app
from shanidar.worker import runners

CAPS = {"job_types": ["chat", "pull"], "models": ["gemma3:4b"], "vram_gb": 8, "ram_gb": 16, "gpu_name": "RTX"}


@pytest.fixture
def env(tmp_path):
    with TestClient(create_app(tmp_path, sweep=False)) as c:
        admin = {"Authorization": f"Bearer {(tmp_path / 'admin.key').read_text()}"}
        bob = {"Authorization": f"Bearer {c.post('/users', json={'name': 'bob'}, headers=admin).json()['api_key']}"}
        yield c, admin, bob


def register(c, who, name, caps=CAPS):
    r = c.post("/workers/register", json={"name": name, "caps": caps}, headers=who).json()
    return r["worker_id"], {"Authorization": f"Bearer {r['token']}"}


def test_pull_runs_only_on_the_owners_pc_and_reports_progress(env):
    c, admin, bob = env
    a_id, a = register(c, admin, "admin-pc")
    b_id, b = register(c, bob, "bob-pc")
    res = c.post("/models/pull", json={"model": "qwen2.5:0.5b"}, headers=bob).json()
    assert [p["worker_id"] for p in res["pulls"]] == [b_id]               # default: all MY online PCs
    job_id = res["pulls"][0]["job_id"]
    assert c.post("/worker/lease", params={"wait": 0}, headers=a).status_code == 204   # not admin's PC
    assert c.post("/worker/lease", params={"wait": 0}, headers=b).json()["id"] == job_id
    c.post(f"/worker/jobs/{job_id}/progress", json={"status": "pulling", "completed": 250, "total": 1000}, headers=b)
    assert c.post(f"/worker/jobs/{job_id}/progress", json={"status": "x"}, headers=a).status_code == 409
    j = c.get(f"/jobs/{job_id}", headers=bob).json()
    assert j["progress"]["percent"] == 25.0 and j["classification"] == "private"
    assert c.get("/models/pulls", headers=bob).json()[0]["progress"]["percent"] == 25.0
    c.post(f"/worker/jobs/{job_id}/complete", json={"result": {"model": "qwen2.5:0.5b", "status": "success"}}, headers=b)
    assert c.get("/ledger", headers=bob).json()["entries"] == []          # your own download earns nothing


def test_cannot_pull_onto_someone_elses_pc(env):
    c, admin, bob = env
    a_id, _ = register(c, admin, "admin-pc")
    r = c.post("/models/pull", json={"model": "qwen2.5:0.5b", "worker_ids": [a_id]}, headers=bob)
    assert r.status_code == 403


def test_bad_names_cloud_models_and_already_installed(env):
    c, _, bob = env
    register(c, bob, "bob-pc")
    assert c.post("/models/pull", json={"model": "rm -rf /"}, headers=bob).status_code == 422
    assert c.post("/models/pull", json={"model": "kimi-k2.6:cloud"}, headers=bob).status_code == 422
    r = c.post("/models/pull", json={"model": "gemma3:4b"}, headers=bob).json()
    assert r["pulls"][0] == {"worker_id": r["pulls"][0]["worker_id"], "worker": "bob-pc", "job_id": None,
                             "status": "already installed"}


def test_no_capable_pc(env):
    c, _, bob = env
    register(c, bob, "no-ollama", {**CAPS, "job_types": ["batch"]})
    assert c.post("/models/pull", json={"model": "qwen2.5:0.5b"}, headers=bob).status_code == 409


class FakeStream:
    def __init__(self, status, lines):
        self.status_code, self._lines, self.text = status, lines, lines[0] if lines else ""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        pass

    def iter_lines(self):
        return iter(self._lines)


class Ctx:
    may_manage_models = True
    def __init__(self):
        self.progressed, self.changed = [], False

    def log(self, *_): pass

    def progress(self, p): self.progressed.append(p)

    def should_stop(self): return False

    def models_changed(self): self.changed = True


def test_worker_pull_sums_layer_progress_and_refreshes_models(monkeypatch):
    lines = [json.dumps(x) for x in (
        {"status": "pulling manifest"},
        {"status": "pulling a", "digest": "sha256:a", "total": 300, "completed": 300},
        {"status": "pulling b", "digest": "sha256:b", "total": 700, "completed": 350},
        {"status": "pulling b", "digest": "sha256:b", "total": 700, "completed": 700},
        {"status": "success"})]
    monkeypatch.setattr(runners.httpx, "stream", lambda *a, **kw: FakeStream(200, lines))
    ctx = Ctx()
    res = runners.run_pull({"model": "tiny:1b"}, ctx)
    assert res == {"model": "tiny:1b", "status": "success", "bytes": 1000}
    assert ctx.progressed[-1] == {"status": "success", "completed": 1000, "total": 1000} and ctx.changed


def test_worker_pull_unknown_model_is_not_retryable(monkeypatch):
    monkeypatch.setattr(runners.httpx, "stream",
                        lambda *a, **kw: FakeStream(200, ['{"error": "pull model manifest: file does not exist"}']))
    with pytest.raises(runners.JobError):
        runners.run_pull({"model": "nope:1b"}, Ctx())
