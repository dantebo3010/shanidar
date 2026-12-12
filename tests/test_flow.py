"""End-to-end through the HTTP API with a controlled clock for lease expiry."""
import sqlite3

import pytest
from fastapi.testclient import TestClient

from shanidar import config
from shanidar.coordinator import leases
from shanidar.coordinator.app import create_app
from shanidar.coordinator.db import now

CAPS = {"job_types": ["echo", "chat"], "models": ["gemma3:4b"], "vram_gb": 8, "ram_gb": 16, "gpu_name": "RTX", "isolation": "vm", "sandbox_engine": {"backend": "cpu", "models": ["gemma3:4b"]}}  # volunteers answer others' AI jobs only in a sandboxed engine


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PREFER_WINDOW_S", 0)
    with TestClient(create_app(tmp_path, sweep=False)) as c:
        admin = {"Authorization": f"Bearer {(tmp_path / 'admin.key').read_text()}"}
        yield c, admin


def register(c, auth, name, caps=CAPS):
    r = c.post("/workers/register", json={"name": name, "caps": caps}, headers=auth).json()
    return r["worker_id"], {"Authorization": f"Bearer {r['token']}"}


def customer(c, admin, name="customer"):
    """A different user submits jobs: work on your own machines for yourself earns no credits."""
    return {"Authorization": f"Bearer {c.post('/users', json={'name': name}, headers=admin).json()['api_key']}"}


def chat_job(c, auth, **kw):
    return c.post("/chat", json={"messages": [{"role": "user", "content": "hi"}], **kw}, headers=auth).json()


def test_chat_job_runs_and_credits_owner_exactly_once(env):
    c, admin = env
    _, w = register(c, admin, "laptop")
    job = chat_job(c, customer(c, admin))
    leased = c.post("/worker/lease", params={"wait": 0}, headers=w).json()
    assert leased["id"] == job["id"]
    result = {"message": {"role": "assistant", "content": "hello"}, "eval_count": 100}
    assert c.post(f"/worker/jobs/{job['id']}/complete", json={"result": result}, headers=w).status_code == 200
    # duplicate completion is rejected and not paid twice
    assert c.post(f"/worker/jobs/{job['id']}/complete", json={"result": result}, headers=w).status_code == 409
    led = c.get("/ledger", headers=admin).json()
    assert len(led["entries"]) == 1 and led["entries"][0]["kind"] == "earn"
    assert led["balance"]["available"] == pytest.approx(100 * config.RATES[config.RATE_VERSION]["chat_token"])
    assert c.get(f"/jobs/{job['id']}", headers=admin).json()["result"]["message"]["content"] == "hello"


def test_dead_worker_lease_expires_and_job_moves_to_another_worker(env):
    c, admin = env
    w1_id, w1 = register(c, admin, "dies")
    w2_id, w2 = register(c, admin, "survives")
    job = chat_job(c, customer(c, admin))
    assert c.post("/worker/lease", params={"wait": 0}, headers=w1).json()["id"] == job["id"]

    # worker 1 goes silent; sweep after the TTL
    conn = c.app.state.db.conn
    assert leases.expire(conn, now() + config.LEASE_TTL_S + 1) == [job["id"]]
    j = c.get(f"/jobs/{job['id']}", headers=admin).json()
    assert j["state"] == "queued" and j["attempts"] == 1
    assert [e["kind"] for e in j["events"]][-2:] == ["lease_expired", "requeued"]

    got = c.post("/worker/lease", params={"wait": 0}, headers=w2).json()
    assert got["id"] == job["id"] and got["attempts"] == 2
    # the dead worker comes back late with a result: rejected, no credit
    late = c.post(f"/worker/jobs/{job['id']}/complete", json={"result": {"eval_count": 5}}, headers=w1)
    assert late.status_code == 409
    c.post(f"/worker/jobs/{job['id']}/complete", json={"result": {"eval_count": 7}}, headers=w2)
    entries = c.get("/ledger", headers=admin).json()["entries"]
    assert [(e["worker_id"], e["work_units"]) for e in entries] == [(w2_id, 7)]
    workers = {w["id"]: w for w in c.get("/workers", headers=admin).json()}
    assert workers[w1_id]["reliability"] < workers[w2_id]["reliability"]


def test_job_fails_after_max_attempts(env):
    c, admin = env
    flaky = [register(c, admin, f"flaky-{i}")[1] for i in range(config.MAX_ATTEMPTS)]
    job = chat_job(c, admin)
    for w in flaky:  # each retry goes to a different PC
        assert c.post("/worker/lease", params={"wait": 0}, headers=w).json()["id"] == job["id"]
        c.post(f"/worker/jobs/{job['id']}/fail", json={"error": "boom"}, headers=w)
    assert c.get(f"/jobs/{job['id']}", headers=admin).json()["state"] == "failed"


def test_only_capable_pc_may_retry_after_a_hiccup(env):
    """Regression: the failed PC used to be excluded forever — with no other capable PC the job sat in the
    queue indefinitely. One trusted worker + a private job + one retryable failure -> it gets it again."""
    c, admin = env
    _, only = register(c, admin, "only-trusted")
    job = chat_job(c, customer(c, admin), classification="private")
    assert c.post("/worker/lease", params={"wait": 0}, headers=only).json()["id"] == job["id"]
    c.post(f"/worker/jobs/{job['id']}/fail", json={"error": "ollama hiccup"}, headers=only)
    again = c.post("/worker/lease", params={"wait": 0}, headers=only)
    assert again.status_code == 200 and again.json()["id"] == job["id"] and again.json()["attempts"] == 2
    c.post(f"/worker/jobs/{job['id']}/complete", json={"result": {"eval_count": 3}}, headers=only)
    assert c.get(f"/jobs/{job['id']}", headers=admin).json()["state"] == "succeeded"


def test_pc_that_failed_a_job_does_not_get_it_back(env):
    c, admin = env
    _, broken = register(c, admin, "broken")
    _, good = register(c, admin, "good")
    job = chat_job(c, admin)
    assert c.post("/worker/lease", params={"wait": 0}, headers=broken).json()["id"] == job["id"]
    c.post(f"/worker/jobs/{job['id']}/fail", json={"error": "boom"}, headers=broken)
    assert c.post("/worker/lease", params={"wait": 0}, headers=broken).status_code == 204
    assert c.post("/worker/lease", params={"wait": 0}, headers=good).json()["id"] == job["id"]


def test_untrusted_volunteer_gets_held_credit_and_no_private_jobs(env):
    c, admin = env
    alice = c.post("/users", json={"name": "alice"}, headers=admin).json()
    alice_auth = {"Authorization": f"Bearer {alice['api_key']}"}
    _, vol = register(c, alice_auth, "alice-pc")
    private = chat_job(c, admin, classification="private")
    assert c.post("/worker/lease", params={"wait": 0}, headers=vol).status_code == 204
    public = chat_job(c, admin)
    assert c.post("/worker/lease", params={"wait": 0}, headers=vol).json()["id"] == public["id"]
    c.post(f"/worker/jobs/{public['id']}/complete", json={"result": {"eval_count": 50}}, headers=vol)
    bal = c.get("/ledger", headers=alice_auth).json()["balance"]
    assert bal["available"] == 0 and bal["held"] > 0
    assert c.get(f"/jobs/{private['id']}", headers=admin).json()["state"] == "queued"


def test_paused_worker_gets_no_jobs(env):
    c, admin = env
    _, w = register(c, admin, "owner-busy")
    chat_job(c, admin)
    c.post("/worker/heartbeat", json={"paused": True}, headers=w)
    assert c.post("/worker/lease", params={"wait": 0}, headers=w).status_code == 204


def test_ledger_is_append_only(env):
    c, admin = env
    conn = c.app.state.db.conn
    conn.execute("INSERT INTO ledger(user_id, delta, kind, created_at) VALUES (1, 1, 'adjust', 0)")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE ledger SET delta = 999")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM ledger")


BATCH = {"image": "shanidar/py-numpy:1", "command": ["python", "/app/train.py"], "cpus": 2, "memory_mb": 512}
BATCH_CAPS = {**CAPS, "job_types": ["batch"], "images": ["shanidar/py-numpy:1"], "cpu_cores": 8}


def test_batch_checkpoint_survives_handover_and_release_is_not_penalised(env):
    c, admin = env
    w1_id, w1 = register(c, admin, "gpu-laptop", BATCH_CAPS)
    _, w2 = register(c, admin, "cpu-box", {**BATCH_CAPS, "gpu_name": None, "vram_gb": 0})
    job = c.post("/jobs", json={"type": "batch", "spec": BATCH}, headers=customer(c, admin)).json()
    assert job["requirements"]["image"] == "shanidar/py-numpy:1" and job["requirements"]["needs_gpu"] is False

    assert c.post("/worker/lease", params={"wait": 0}, headers=w1).json()["id"] == job["id"]
    assert c.get(f"/worker/jobs/{job['id']}/checkpoint", headers=w1).status_code == 404
    c.put(f"/worker/jobs/{job['id']}/checkpoint", content=b"epoch-3-state", headers=w1)
    # only the lease holder may read or write the checkpoint
    assert c.put(f"/worker/jobs/{job['id']}/checkpoint", content=b"x", headers=w2).status_code == 409

    # owner of worker 1 needs the PC: job goes back without using up an attempt
    assert c.post(f"/worker/jobs/{job['id']}/release", json={"error": "owner busy"}, headers=w1).status_code == 200
    j = c.get(f"/jobs/{job['id']}", headers=admin).json()
    assert j["state"] == "queued" and j["attempts"] == 0
    workers = {w["id"]: w for w in c.get("/workers", headers=admin).json()}
    assert workers[w1_id]["reliability"] == 1.0

    assert c.post("/worker/lease", params={"wait": 0}, headers=w2).json()["id"] == job["id"]
    assert c.get(f"/worker/jobs/{job['id']}/checkpoint", headers=w2).content == b"epoch-3-state"
    c.post(f"/worker/jobs/{job['id']}/complete", json={"result": {"normalized_seconds": 10}}, headers=w2)
    assert c.get("/ledger", headers=admin).json()["entries"][0]["work_units"] == 10


def test_batch_spec_is_validated(env):
    c, admin = env
    bad = c.post("/jobs", json={"type": "batch", "spec": {"image": "x", "cpus": -1}}, headers=admin)
    assert bad.status_code == 422


def test_own_machine_serving_own_job_earns_nothing(env):
    c, admin = env
    _, w = register(c, admin, "mine")
    job = chat_job(c, admin)
    c.post("/worker/lease", params={"wait": 0}, headers=w)
    c.post(f"/worker/jobs/{job['id']}/complete", json={"result": {"eval_count": 100}}, headers=w)
    assert c.get("/ledger", headers=admin).json()["entries"] == []
