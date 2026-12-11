"""Autonomous agents: the loop with a fake model, durable resume after a restart, pause/cancel, limits, quota.

Every wait in this file has a deadline, and fake workers are daemon threads with a bounded number of tries,
so a broken agent loop fails a test instead of hanging the suite."""
import asyncio
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from shanidar import config
from shanidar.coordinator import gateway
from shanidar.coordinator.app import create_app

BATCH_CAPS = {"job_types": ["batch"], "images": ["shanidar/py-numpy:1"], "cpu_cores": 8, "ram_gb": 16}
CHAT_CAPS = {"job_types": ["chat"], "models": ["llama3.1:8b"], "vram_gb": 8, "ram_gb": 16, "gpu_name": "RTX"}
PRIMES = "p=[n for n in range(2,80) if all(n%d for d in range(2,n))][:20]\nprint(sum(p))"


def wait_for(fn, timeout=10.0, what="condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def tool_call(name, args, i=0):
    return {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
        {"id": f"call_{name}_{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


class FakeModel:
    """Scripted model: replies[i] is the response to the i-th call; 'hang' waits until the run is stopped."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    async def __call__(self, model, messages, tools, stop):
        self.calls.append({"model": model, "messages": messages, "tools": [t["function"]["name"] for t in tools or []]})
        reply = self.replies.pop(0) if self.replies else "hang"
        if reply == "hang":
            try:
                await asyncio.wait_for(stop.wait(), 15)
            except asyncio.TimeoutError:
                pass
            return None, "stopped"
        return reply, None


def make_app(tmp_path, fake=None):
    app = create_app(tmp_path, sweep=False)
    if fake is not None:
        app.state.agent_model = fake
    return app


def headers(tmp_path):
    return {"Authorization": f"Bearer {(tmp_path / 'admin.key').read_text()}"}


def fake_worker(c, admin, caps, result, log=None, tries=300):
    """A daemon worker that leases one job, optionally logs a line, and completes it with `result`."""
    w = c.post("/workers/register", json={"name": "pc", "caps": caps}, headers=admin).json()
    wh = {"Authorization": f"Bearer {w['token']}"}
    seen = {}

    def run():
        for _ in range(tries):
            r = c.post("/worker/lease", params={"wait": 0}, headers=wh)
            if r.status_code == 200:
                job = r.json()
                seen["job"] = job
                if log:
                    c.post(f"/worker/jobs/{job['id']}/log", json={"text": log}, headers=wh)
                c.post(f"/worker/jobs/{job['id']}/complete", json={"result": result}, headers=wh)
                return
            time.sleep(0.05)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return seen, t


def run_state(c, h, run_id, states=("succeeded", "failed", "cancelled"), timeout=10.0):
    return wait_for(lambda: (lambda r: r if r["state"] in states else None)(c.get(f"/agents/{run_id}", headers=h).json()),
                    timeout, f"run {run_id} to reach {states}")


def test_tool_call_then_result_then_finish(tmp_path):
    fake = FakeModel(tool_call("run_python", {"code": PRIMES}), tool_call("finish", {"answer": "The sum is 639."}))
    with TestClient(make_app(tmp_path, fake)) as c:
        h = headers(tmp_path)
        seen, t = fake_worker(c, h, BATCH_CAPS, {}, log="639")
        run = c.post("/agents", json={"goal": "Sum the first 20 primes", "model": "local/llama3.1:8b"}, headers=h).json()
        done = run_state(c, h, run["id"])
        t.join(5)
    assert done["state"] == "succeeded" and done["answer"] == "The sum is 639."
    assert [s["kind"] for s in done["steps"]] == ["model", "tool", "model", "answer"]
    tool = done["steps"][1]
    assert tool["tool"] == "run_python" and tool["state"] == "done" and json.loads(tool["content"])["printed"] == "639"
    # a run without Files: its code may use volunteers, but only in a VM sandbox; it runs exactly the model's code
    assert seen["job"]["classification"] == "public" and seen["job"]["requirements"]["isolation"] == "vm"
    assert seen["job"]["spec"]["isolation"] == "vm" and repr(PRIMES) in seen["job"]["spec"]["command"][2]
    # the second model call saw the tool result; tools offered were run_python + finish
    assert fake.calls[1]["messages"][-1]["role"] == "tool" and "639" in fake.calls[1]["messages"][-1]["content"]
    assert fake.calls[0]["tools"] == ["run_python", "finish"]
    assert done["steps_used"] == 2


def test_resume_after_restart_waits_for_the_same_job(tmp_path):
    # first life: the model asks for code; no worker yet, so the tool step is left 'running' with its job
    with TestClient(make_app(tmp_path, FakeModel(tool_call("run_python", {"code": PRIMES})))) as c:
        h = headers(tmp_path)
        run_id = c.post("/agents", json={"goal": "primes", "model": "local/llama3.1:8b"}, headers=h).json()["id"]
        step = wait_for(lambda: next((s for s in c.get(f"/agents/{run_id}", headers=h).json()["steps"]
                                      if s["kind"] == "tool" and s["job_id"]), None), what="tool job")
    # second life (same data dir): the run resumes by itself, waits for the SAME job, then finishes
    fake2 = FakeModel(tool_call("finish", {"answer": "639"}))
    with TestClient(make_app(tmp_path, fake2)) as c:
        h = headers(tmp_path)
        assert c.get(f"/agents/{run_id}", headers=h).json()["state"] == "running"
        seen, t = fake_worker(c, h, BATCH_CAPS, {}, log="639")
        done = run_state(c, h, run_id)
        t.join(5)
        batch_jobs = [j for j in c.get("/jobs", headers=h).json() if j["type"] == "batch"]
    assert done["state"] == "succeeded" and done["answer"] == "639"
    assert seen["job"]["id"] == step["job_id"] and len(batch_jobs) == 1  # no second sandbox job
    assert [s["kind"] for s in done["steps"]] == ["model", "tool", "model", "answer"]


def test_pause_resume_and_cancel(tmp_path):
    fake = FakeModel("hang", tool_call("finish", {"answer": "done"}))
    with TestClient(make_app(tmp_path, fake)) as c:
        h = headers(tmp_path)
        run_id = c.post("/agents", json={"goal": "wait", "model": "local/llama3.1:8b"}, headers=h).json()["id"]
        wait_for(lambda: fake.calls, what="first model call")
        assert c.post(f"/agents/{run_id}/pause", headers=h).json()["state"] == "paused"
        time.sleep(0.3)
        assert c.get(f"/agents/{run_id}", headers=h).json()["state"] == "paused"
        assert c.post(f"/agents/{run_id}/resume", headers=h).json()["state"] == "running"
        done = run_state(c, h, run_id)
        assert done["state"] == "succeeded" and done["steps_used"] == 1  # the aborted call didn't count
        assert c.post(f"/agents/{run_id}/pause", headers=h).status_code == 409

        fake.replies = ["hang"]
        run2 = c.post("/agents", json={"goal": "wait", "model": "local/llama3.1:8b"}, headers=h).json()["id"]
        wait_for(lambda: len(fake.calls) >= 3, what="second run's model call")
        assert c.post(f"/agents/{run2}/cancel", headers=h).json()["state"] == "cancelled"
        time.sleep(0.3)
        r = c.get(f"/agents/{run2}", headers=h).json()
        assert r["state"] == "cancelled" and r["steps"][-1]["kind"] == "note"
        assert c.post(f"/agents/{run2}/resume", headers=h).status_code == 409


def test_cancel_stops_the_sandbox_job(tmp_path):
    with TestClient(make_app(tmp_path, FakeModel(tool_call("run_python", {"code": "print(1)"})))) as c:
        h = headers(tmp_path)
        run_id = c.post("/agents", json={"goal": "test task", "model": "local/llama3.1:8b"}, headers=h).json()["id"]
        step = wait_for(lambda: next((s for s in c.get(f"/agents/{run_id}", headers=h).json()["steps"]
                                      if s["kind"] == "tool" and s["job_id"]), None), what="tool job")
        c.post(f"/agents/{run_id}/cancel", headers=h)
        job = c.get(f"/jobs/{step['job_id']}", headers=h).json()
    assert job["state"] == "cancelled"


def test_step_limit_and_unknown_tool(tmp_path):
    fake = FakeModel(*[tool_call("does_not_exist", {}, i) for i in range(5)])
    with TestClient(make_app(tmp_path, fake)) as c:
        h = headers(tmp_path)
        run = c.post("/agents", json={"goal": "test task", "model": "local/llama3.1:8b", "max_steps": 2}, headers=h).json()
        done = run_state(c, h, run["id"])
    assert done["state"] == "failed" and done["error"] == "step limit reached" and done["steps_used"] == 2
    assert "no tool called does_not_exist" in done["steps"][1]["content"]


def test_plain_answer_without_finish_is_accepted(tmp_path):
    fake = FakeModel({"choices": [{"message": {"role": "assistant", "content": "Paris."}}]})
    with TestClient(make_app(tmp_path, fake)) as c:
        h = headers(tmp_path)
        done = run_state(c, h, c.post("/agents", json={"goal": "Capital of France?", "model": "local/x"}, headers=h).json()["id"])
    assert done["state"] == "succeeded" and done["answer"] == "Paris."


def test_validation(tmp_path):
    with TestClient(make_app(tmp_path, FakeModel())) as c:
        h = headers(tmp_path)
        assert c.post("/agents", json={"goal": "test task", "model": "local/m", "tools": ["shell"]}, headers=h).status_code == 422
        assert c.post("/agents", json={"goal": "test task", "model": "local/m", "tools": ["plugin:nope"]}, headers=h).status_code == 404
        assert c.post("/agents", json={"goal": "test task", "model": "local/m", "max_steps": 500}, headers=h).status_code == 422
        tools = c.get("/agents/tools", headers=h).json()
        assert tools[0]["id"] == "run_python"
        assert c.get("/agents/999", headers=h).status_code == 404


def test_community_model_calls_count_against_the_free_quota(tmp_path, monkeypatch):
    """Real in-process gateway path (no fake model): each model call is a community chat job."""
    monkeypatch.setattr(config, "FREE_CHATS_PER_DAY", 1)
    app = make_app(tmp_path)
    with TestClient(app) as c:
        admin = headers(tmp_path)
        bob = {"Authorization": f"Bearer {c.post('/users', json={'name': 'bob'}, headers=admin).json()['api_key']}"}
        finish = {"message": {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "finish", "arguments": {"answer": "hi"}}}]}, "prompt_eval_count": 5, "eval_count": 3}
        seen, t = fake_worker(c, admin, CHAT_CAPS, finish)
        run = c.post("/agents", json={"goal": "Say hi", "model": "community/llama3.1:8b"}, headers=bob).json()
        done = run_state(c, bob, run["id"])
        t.join(5)
        assert done["state"] == "succeeded" and done["answer"] == "hi"
        assert seen["job"]["spec"]["tools"][-1]["function"]["name"] == "finish"  # tools went through the gateway
        bob_id = c.get("/me", headers=bob).json()["id"]
        assert gateway.community_chats_today(app.state.db.conn, bob_id) == 1
        # the free limit is now used up: the next run fails with the gateway's quota message
        run2 = c.post("/agents", json={"goal": "Again", "model": "community/llama3.1:8b"}, headers=bob).json()
        done2 = run_state(c, bob, run2["id"])
    assert done2["state"] == "failed" and "free tier limit" in done2["error"]


def test_other_users_cannot_see_or_control_a_run(tmp_path):
    with TestClient(make_app(tmp_path, FakeModel("hang"))) as c:
        admin = headers(tmp_path)
        bob = {"Authorization": f"Bearer {c.post('/users', json={'name': 'bob'}, headers=admin).json()['api_key']}"}
        carol = {"Authorization": f"Bearer {c.post('/users', json={'name': 'carol'}, headers=admin).json()['api_key']}"}
        run_id = c.post("/agents", json={"goal": "test task", "model": "local/m"}, headers=bob).json()["id"]
        assert c.get(f"/agents/{run_id}", headers=carol).status_code == 404
        assert c.post(f"/agents/{run_id}/cancel", headers=carol).status_code == 404
        assert c.get("/agents", headers=carol).json() == []
        c.post(f"/agents/{run_id}/cancel", headers=bob)


def test_agent_code_wrapper_always_writes_a_result(tmp_path):
    """Run the wrapped code for real: printing only -> {} result; an exception -> error with traceback."""
    import subprocess
    import sys
    from shanidar.coordinator import agents, plugins
    out = tmp_path / "out"
    out.mkdir()
    for code, check in [("print(6*7)", lambda r, p: r == {} and "42" in p),
                        ("output({'x': 1})", lambda r, p: r == {"x": 1}),
                        ("1/0", lambda r, p: "ZeroDivisionError" in r["error"])]:
        script = (plugins.PRELUDE + agents.agent_code(code)).replace("/out/result.json", str(out / "result.json").replace("\\", "/"))
        (out / "result.json").unlink(missing_ok=True)
        p = subprocess.run([sys.executable, "-c", script, "null"], capture_output=True, text=True, timeout=30)
        assert p.returncode == 0, p.stderr
        assert check(json.loads((out / "result.json").read_text()), p.stdout), (code, p.stdout)
