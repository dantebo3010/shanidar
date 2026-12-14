"""Owner first: a PC short of free RAM takes no new model jobs, shows as 'low_memory', and keeps running
whatever it already started."""
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from shanidar.coordinator import scheduler
from shanidar.coordinator.app import create_app
from shanidar.worker import agent, idle

CAPS = {"job_types": ["echo", "chat", "embed"], "models": ["llama3.1:8b", "all-minilm"], "ram_gb": 16}


# ---- measuring ----------------------------------------------------------------------------------------------------

def test_low_memory_threshold(monkeypatch):
    monkeypatch.setattr(idle, "free_ram_mb", lambda: 900)
    assert idle.low_memory(min_ram_mb=1500) == "low memory: 900 MB RAM free (needs 1500 MB)"
    assert idle.low_memory(min_ram_mb=800) is None
    monkeypatch.setattr(idle, "free_vram_mb", lambda: 300)
    assert idle.low_memory(min_ram_mb=800, min_vram_mb=0) is None             # VRAM check off by default
    assert "VRAM" in idle.low_memory(min_ram_mb=800, min_vram_mb=1000)
    monkeypatch.setattr(idle, "free_vram_mb", lambda: None)                    # no NVIDIA GPU: skip
    assert idle.low_memory(min_ram_mb=800, min_vram_mb=1000) is None
    assert idle.MIN_FREE_RAM_MB == 1500 or "SHANIDAR_MIN_FREE_RAM_MB" in __import__("os").environ


def test_free_ram_is_measured():
    assert idle.free_ram_mb() > 0


# ---- placement ----------------------------------------------------------------------------------------------------

def test_low_memory_worker_refuses_strangers_model_jobs_but_serves_its_owner():
    w = {"id": 1, "owner_user_id": 10, "state": "low_memory", "caps": {"job_types": ["echo", "chat", "embed", "pull"]}}
    for t in ("chat", "embed"):
        ok, why = scheduler.feasible({"type": t, "user_id": 99}, w)           # someone else's model job
        assert not ok and "low on memory" in why
        assert scheduler.feasible({"type": t, "user_id": 10}, w)[0]           # the owner's own
        assert not scheduler.feasible({"type": t, "user_id": None}, w)[0]     # unknown submitter: not the owner
    for t in ("echo", "pull"):
        assert scheduler.feasible({"type": t, "user_id": 99}, w)[0]           # light work from anyone
    for state in ("paused", "offline"):
        assert not scheduler.feasible({"type": "echo", "user_id": 10}, {**w, "state": state})[0]


@pytest.fixture
def env(tmp_path):
    app = create_app(tmp_path, sweep=False)
    with TestClient(app) as c:
        admin = {"Authorization": f"Bearer {(tmp_path / 'admin.key').read_text()}"}   # owns the PC
        bob = {"Authorization": f"Bearer {c.post('/users', json={'name': 'bob'}, headers=admin).json()['api_key']}"}
        w = c.post("/workers/register", json={"name": "pc", "caps": CAPS}, headers=admin).json()
        yield c, app, admin, bob, {"Authorization": f"Bearer {w['token']}"}, w["worker_id"]


def state_of(app, wid):
    return app.state.db.conn.execute("SELECT state FROM workers WHERE id = ?", (wid,)).fetchone()["state"]


def chat_job(c, who):
    return c.post("/chat", headers=who, json={"messages": [{"role": "user", "content": "x"}],
                                             "model": "llama3.1:8b"}).json()["id"]


def test_low_memory_pc_refuses_a_stranger_and_still_serves_its_owner(env):
    c, app, admin, bob, wh, wid = env
    r = c.post("/worker/heartbeat", json={"low_memory": True, "memory_note": "low memory: 900 MB RAM free"}, headers=wh)
    assert r.json()["state"] == "low_memory" and state_of(app, wid) == "low_memory"
    assert any(x["state"] == "low_memory" for x in c.get("/workers", headers=admin).json() if x["id"] == wid)
    strangers = chat_job(c, bob)
    echo = c.post("/jobs", json={"type": "echo", "spec": {"message": "x"}}, headers=bob).json()["id"]
    got = c.post("/worker/lease", params={"wait": 0, "low_memory": True}, headers=wh).json()
    assert got["id"] == echo                                   # a stranger's light job: yes
    c.post(f"/worker/jobs/{echo}/complete", json={"result": {"echo": "x"}}, headers=wh)
    assert c.post("/worker/lease", params={"wait": 0, "low_memory": True}, headers=wh).status_code == 204  # chat: no
    mine = chat_job(c, admin)
    got = c.post("/worker/lease", params={"wait": 0, "low_memory": True}, headers=wh).json()
    assert got["id"] == mine and got["owner_job"] is True      # the owner's own model job: yes
    c.post(f"/worker/jobs/{mine}/complete", headers=wh, json={"result": {
        "message": {"role": "assistant", "content": "ok"}, "eval_count": 1}})
    # memory back: the stranger's chat job is handed out
    assert c.post("/worker/heartbeat", json={}, headers=wh).json()["state"] == "online"
    got = c.post("/worker/lease", params={"wait": 0}, headers=wh).json()
    assert got["id"] == strangers and got["owner_job"] is False
    events = [e["kind"] for e in app.state.db.conn.execute("SELECT kind FROM events WHERE worker_id = ?", (wid,))]
    assert "low_memory" in events and "memory_ok" in events


def test_lease_request_flag_takes_effect_immediately(env):
    """No waiting for the next heartbeat: the worker measures right before asking."""
    c, app, admin, bob, wh, wid = env
    chat_job(c, bob)
    assert state_of(app, wid) == "online"
    assert c.post("/worker/lease", params={"wait": 0, "low_memory": True}, headers=wh).status_code == 204
    assert state_of(app, wid) == "low_memory"


def test_running_job_is_not_stopped_when_memory_runs_low(env):
    c, app, admin, bob, wh, wid = env
    jid = chat_job(c, bob)
    assert c.post("/worker/lease", params={"wait": 0}, headers=wh).json()["id"] == jid
    r = c.post("/worker/heartbeat", json={"low_memory": True}, headers=wh).json()
    assert r["state"] == "low_memory" and jid in r["jobs"]          # lease still renewed
    assert c.post(f"/worker/jobs/{jid}/complete", headers=wh, json={"result": {
        "message": {"role": "assistant", "content": "done"}, "eval_count": 1}}).status_code == 200
    assert c.get(f"/jobs/{jid}", headers=admin).json()["state"] == "succeeded"


def test_low_memory_pc_goes_offline_when_silent(env):
    from shanidar import config
    from shanidar.coordinator import leases
    from shanidar.coordinator.db import now
    c, app, admin, bob, wh, wid = env
    c.post("/worker/heartbeat", json={"low_memory": True}, headers=wh)
    leases.expire(app.state.db.conn, now() + 4 * config.LEASE_TTL_S)
    assert state_of(app, wid) == "offline"


def run_gateway_with_worker(c, wh, method_path, who, body, result):
    """Gateway request while this (low-memory) PC leases whatever it is offered and returns `result`."""
    seen = {}

    def worker():
        for _ in range(300):
            r = c.post("/worker/lease", params={"wait": 0, "low_memory": True}, headers=wh)
            if r.status_code == 200:
                seen["job"] = r.json()
                c.post(f"/worker/jobs/{r.json()['id']}/complete", json={"result": result}, headers=wh)
                return

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    resp = c.post(method_path, headers=who, json=body)
    t.join(5)
    return resp, seen.get("job")


def test_owners_local_request_runs_on_a_low_memory_pc_with_a_warning(env):
    c, app, admin, bob, wh, wid = env
    c.post("/worker/heartbeat", json={"low_memory": True}, headers=wh)
    assert any(m["id"] == "local/llama3.1:8b" for m in c.get("/v1/models", headers=admin).json()["data"])
    r, job = run_gateway_with_worker(c, wh, "/v1/chat/completions", admin, {
        "model": "local/llama3.1:8b", "messages": [{"role": "user", "content": "hi"}]},
        {"message": {"role": "assistant", "content": "hello"}, "eval_count": 1})
    assert r.status_code == 200 and r.json()["choices"][0]["message"]["content"] == "hello"
    assert r.headers["X-Shanidar-Warning"] == "your PC is low on memory; this may be slow"
    r, _ = run_gateway_with_worker(c, wh, "/v1/embeddings", admin, {"model": "local/all-minilm", "input": ["a"]},
                                   {"embeddings": [[0.1, 0.2]], "prompt_eval_count": 1, "dimensions": 2})
    assert r.status_code == 200 and "X-Shanidar-Warning" in r.headers
    # the owner's community/ request may use their own low-memory PC too
    r, job = run_gateway_with_worker(c, wh, "/v1/chat/completions", admin, {
        "model": "community/llama3.1:8b", "messages": [{"role": "user", "content": "hi"}]},
        {"message": {"role": "assistant", "content": "hi"}, "eval_count": 1})
    assert r.status_code == 200 and job["owner_job"] is True


def test_stranger_cannot_use_a_low_memory_pc_through_the_gateway(env):
    c, app, admin, bob, wh, wid = env
    c.post("/worker/heartbeat", json={"low_memory": True}, headers=wh)
    assert not any(m["id"] == "community/llama3.1:8b" for m in c.get("/v1/models", headers=bob).json()["data"])
    r = c.post("/v1/chat/completions", headers=bob, json={
        "model": "community/llama3.1:8b", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 404                                 # no PC will run it: refused, not queued forever

# ---- worker side --------------------------------------------------------------------------------------------------

class FakeHttp:
    def __init__(self, job):
        self.job, self.calls = job, []

    def post(self, path, params=None, json=None):
        self.calls.append((path, params, json))
        if path == "/worker/lease":
            return httpx.Response(200, json=self.job, request=httpx.Request("POST", "http://c" + path))
        return httpx.Response(200, json={}, request=httpx.Request("POST", "http://c" + path))


def make_worker(tmp_path, job):
    w = object.__new__(agent.Worker)
    w.home, w.stop, w.current_job, w.lost_jobs, w.auto_reason = tmp_path, threading.Event(), None, set(), None
    w.low_memory_reason, w.http, ran = None, FakeHttp(job), []
    w.run_job = lambda j: ran.append(j["id"])
    return w, ran


def test_worker_hands_back_a_model_job_if_memory_ran_out_during_the_poll(tmp_path, monkeypatch):
    readings = iter([None, "low memory: 700 MB RAM free (needs 1500 MB)"])   # fine at ask time, low on arrival
    monkeypatch.setattr(idle, "low_memory", lambda: next(readings))
    w, ran = make_worker(tmp_path, {"id": 5, "type": "chat", "attempts": 1, "spec": {}})
    w.poll_once()
    assert ran == [] and w.http.calls[0][1]["low_memory"] is False
    assert w.http.calls[1][0] == "/worker/jobs/5/release" and "low memory" in w.http.calls[1][2]["error"]


def test_worker_sends_low_memory_with_the_lease_request_and_still_runs_light_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(idle, "low_memory", lambda: "low memory: 700 MB RAM free (needs 1500 MB)")
    w, ran = make_worker(tmp_path, {"id": 6, "type": "echo", "attempts": 1, "spec": {}})
    w.poll_once()
    assert w.http.calls[0][1]["low_memory"] is True and ran == [6]


def test_a_failing_memory_probe_never_stops_the_worker(tmp_path, monkeypatch):
    def boom():
        raise OSError("no /proc")
    monkeypatch.setattr(idle, "low_memory", boom)
    w, ran = make_worker(tmp_path, {"id": 7, "type": "chat", "attempts": 1, "spec": {}})
    w.poll_once()
    assert ran == [7]


def test_worker_never_hands_back_its_owners_own_job(tmp_path, monkeypatch):
    monkeypatch.setattr(idle, "low_memory", lambda: "low memory: 700 MB RAM free (needs 1500 MB)")
    w, ran = make_worker(tmp_path, {"id": 8, "type": "chat", "attempts": 1, "spec": {}, "owner_job": True})
    w.poll_once()
    assert ran == [8] and not any("release" in c[0] for c in w.http.calls)


def test_no_model_warm_up_when_starting_low_on_memory(tmp_path, monkeypatch):
    from shanidar import config
    warmed = []
    monkeypatch.setattr(agent, "warm_up", warmed.append)
    cases = (("low memory: 900 MB RAM free (needs 1500 MB)", ["chat"], []),
             (None, ["chat", "echo"], [config.DEFAULT_CHAT_MODEL]),
             (None, ["echo", "batch"], []))          # started with --types echo,batch: takes no chats, warms nothing
    for low, types, expect in cases:
        monkeypatch.setattr(idle, "low_memory", lambda low=low: low)
        w, _ = make_worker(tmp_path, None)
        w.auto_pause, w.caps_dirty, w.latest_caps, w.caps_unsent = False, False, None, False
        w._caps_lock, w.hb_http, w.id, w.url = threading.Lock(), None, 1, "http://c"
        w.cleanup_orphans = lambda: None
        w.caps = lambda types=types: {"models": [config.DEFAULT_CHAT_MODEL], "job_types": types}
        w.stop.set()                       # background loops exit at once; run() returns after warm-up
        warmed.clear()
        w.run()
        assert warmed == expect
