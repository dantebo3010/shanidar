"""Agents that can read files keep their model calls on trusted PCs; small-model guard rails in the agent loop.

The model calls here go through the real in-process gateway (no fake model), so the job that a worker sees is
exactly what the agent produced."""
import asyncio
import threading

import pytest
from fastapi.testclient import TestClient

from shanidar.coordinator import agents
from shanidar.coordinator.app import create_app
from tests.test_agents import FakeModel, headers, make_app, tool_call, wait_for

CAPS = {"job_types": ["chat"], "models": ["gemma3:4b"], "vram_gb": 8, "ram_gb": 16, "gpu_name": "RTX", "isolation": "vm", "sandbox_engine": {"backend": "cpu", "models": ["gemma3:4b"]}}  # volunteers answer others' AI jobs only in a sandboxed engine


@pytest.fixture
def env(tmp_path):
    app = create_app(tmp_path, sweep=False)
    with TestClient(app) as c:
        admin = headers(tmp_path)

        def user(name):
            return {"Authorization": f"Bearer {c.post('/users', json={'name': name}, headers=admin).json()['api_key']}"}

        def worker(owner, name, caps=CAPS):
            w = c.post("/workers/register", json={"name": name, "caps": caps}, headers=owner).json()
            return {"Authorization": f"Bearer {w['token']}"}, w["trusted"]
        yield c, admin, user, worker


def ws_of(c, h):
    return c.get("/files/workspaces", headers=h).json()[0]["id"]


def start_run(c, h, tools, model="community/gemma3:4b"):
    return c.post("/agents", json={"goal": "summarise my data", "model": model, "tools": tools}, headers=h).json()


def queued_chat(c, h):
    jobs = [j for j in c.get("/jobs", headers=h).json() if j["type"] == "chat" and j["state"] == "queued"]
    return jobs[0] if jobs else None


def test_agent_with_files_runs_only_on_trusted_pcs(env):
    c, admin, user, worker = env
    alice, bob = user("alice"), user("bob")
    volunteer, v_trusted = worker(bob, "bobs-pc")        # someone else's untrusted PC
    trusted, t_trusted = worker(admin, "platform-pc")
    assert (v_trusted, t_trusted) == (False, True)
    run = start_run(c, alice, [f"workspace:{ws_of(c, alice)}"])
    job = wait_for(lambda: queued_chat(c, alice), what="the agent's model job")
    assert job["classification"] == "private"
    assert c.post("/worker/lease", params={"wait": 0}, headers=volunteer).status_code == 204   # volunteer: nothing
    leased = c.post("/worker/lease", params={"wait": 0}, headers=trusted)
    assert leased.status_code == 200 and leased.json()["id"] == job["id"]
    c.post(f"/agents/{run['id']}/cancel", headers=alice)


def test_agent_model_calls_without_files_go_only_to_sandboxed_volunteers(env):
    """Decision 2026-12-21: without Files, an agent's model calls are community AI jobs. A volunteer answers them
    only inside its AI sandbox; one without a sandbox (only its own Ollama) gets nothing."""
    c, admin, user, worker = env
    alice, bob, carol = user("alice"), user("bob"), user("carol")
    unsandboxed, _ = worker(carol, "carols-pc", {**CAPS, "isolation": "container", "sandbox_engine": None})
    sandboxed, _ = worker(bob, "bobs-pc")
    run = start_run(c, alice, [])
    job = wait_for(lambda: queued_chat(c, alice), what="the agent's model job")
    assert job["classification"] == "public"
    assert c.post("/worker/lease", params={"wait": 0}, headers=unsandboxed).status_code == 204
    assert c.post("/worker/lease", params={"wait": 0}, headers=sandboxed).json()["id"] == job["id"]
    c.post(f"/agents/{run['id']}/cancel", headers=alice)


def test_private_run_fails_fast_when_only_volunteers_have_the_model(env):
    c, _, user, worker = env
    alice, bob = user("alice"), user("bob")
    worker(bob, "bobs-pc")                                # only a volunteer has gemma3:4b
    run = start_run(c, alice, [f"workspace:{ws_of(c, alice)}"])
    done = wait_for(lambda: (d := c.get(f"/agents/{run['id']}", headers=alice).json())["state"] != "running" and d,
                    what="the run to stop")
    assert done["state"] == "failed" and "no trusted computer" in done["error"]
    assert queued_chat(c, alice) is None                  # nothing left waiting forever


def test_own_pc_counts_for_private_work(env):
    c, _, user, worker = env
    alice = user("alice")
    mine, trusted = worker(alice, "alices-pc")            # untrusted, but it's alice's own PC
    assert trusted is False
    run = start_run(c, alice, [f"workspace:{ws_of(c, alice)}"])
    job = wait_for(lambda: queued_chat(c, alice), what="the agent's model job")
    leased = c.post("/worker/lease", params={"wait": 0}, headers=mine)
    assert job["classification"] == "private" and leased.status_code == 200
    c.post(f"/agents/{run['id']}/cancel", headers=alice)


def test_http_clients_cannot_set_the_private_flag(env):
    c, admin, user, worker = env
    alice = user("alice")
    vol, _ = worker(user("bob"), "bobs-pc")
    body = {"model": "community/gemma3:4b", "stream": True, "shanidar_private": True,
            "messages": [{"role": "user", "content": "hi"}]}
    with c.stream("POST", "/v1/chat/completions", json=body, headers={**alice, "shanidar_private": "1",
                                                                       "X-Shanidar-Private": "1"}) as r:
        assert r.status_code == 200
        job = wait_for(lambda: queued_chat(c, alice), what="the chat job")
        assert job["classification"] == "public"           # unchanged: the flag only exists inside the app
        assert c.post("/worker/lease", params={"wait": 0}, headers=vol).status_code == 200


def test_private_flag_holds_across_a_fallback_chain(env):
    c, admin, user, worker = env
    alice = user("alice")
    vol, _ = worker(user("bob"), "bobs-pc")
    trusted, _ = worker(admin, "platform-pc")
    u = dict(c.app.state.db.conn.execute("SELECT * FROM users WHERE name = 'alice'").fetchone())
    result = {}

    async def call():
        stop = asyncio.Event()
        # openai/ is skipped (alice has no key), then community/ must still be private
        result["r"] = await agents.call_model(c.app, u, "openai/gpt-4o-mini", [{"role": "user", "content": "hi"}], None,
                                              stop, private=True, extra_body={"fallback": ["community/gemma3:4b"],
                                                                              "fallback_wait_s": 1})
    t = threading.Thread(target=lambda: asyncio.run(call()), daemon=True)
    t.start()
    job = wait_for(lambda: queued_chat(c, alice) or (result.get("r") and pytest.fail(f"no job: {result['r']}")),
                   what="the fallback job")
    assert job["classification"] == "private"
    assert c.post("/worker/lease", params={"wait": 0}, headers=vol).status_code == 204
    assert c.post("/worker/lease", params={"wait": 0}, headers=trusted).status_code == 200


# ---------- loop guard rails (fake model) ----------

def test_rereading_known_data_does_not_block_the_write(tmp_path):
    read = tool_call("read_workspace_file", {"name": "n.csv"}, 0)
    both = {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
        {"id": "r2", "type": "function", "function": {"name": "read_workspace_file",
                                                      "arguments": '{"name": "n.csv", "offset": "0"}'}},
        {"id": "w2", "type": "function", "function": {"name": "write_workspace_file",
                                                      "arguments": '{"name": "s.md", "content": "sum is 6"}'}},
        {"id": "f2", "type": "function", "function": {"name": "finish", "arguments": '{"answer": "sum is 6"}'}}]}}]}
    app = make_app(tmp_path, FakeModel(read, both))
    with TestClient(app) as c:
        a = headers(tmp_path)
        ws = ws_of(c, a)
        c.post(f"/files/workspaces/{ws}/upload", params={"name": "n.csv"}, content=b"x\n1\n2\n3\n", headers=a)
        run = start_run(c, a, [f"workspace:{ws}"], model="local/x")
        done = wait_for(lambda: (d := c.get(f"/agents/{run['id']}", headers=a).json())["state"] != "running" and d,
                        what="agent to finish")
        assert done["state"] == "succeeded" and done["answer"] == "sum is 6"
        assert not [s for s in done["steps"] if s["kind"] == "tool" and s["state"] == "failed"]


def test_tool_call_written_as_text_is_not_an_answer(tmp_path):
    text = {"choices": [{"message": {"role": "assistant",
                                     "content": '{"name": "read_csv", "parameters": {"filename": "a.csv"}}'}}]}
    fake = FakeModel(text, tool_call("finish", {"answer": "done properly"}, 1))
    app = make_app(tmp_path, fake)
    with TestClient(app) as c:
        a = headers(tmp_path)
        run = start_run(c, a, [], model="local/x")
        done = wait_for(lambda: (d := c.get(f"/agents/{run['id']}", headers=a).json())["state"] != "running" and d,
                        what="agent to finish")
        assert done["state"] == "succeeded" and done["answer"] == "done properly"
        assert any(m.get("role") == "user" and m["content"] == agents.NUDGE for m in fake.calls[1]["messages"])


def test_tool_call_text_repeatedly_fails_honestly(tmp_path):
    text = {"choices": [{"message": {"role": "assistant",
                                     "content": '{"name": "read_csv", "parameters": {"filename": "a.csv"}}'}}]}
    app = make_app(tmp_path, FakeModel(text, text, text))
    with TestClient(app) as c:
        a = headers(tmp_path)
        run = start_run(c, a, [], model="local/x")
        done = wait_for(lambda: (d := c.get(f"/agents/{run['id']}", headers=a).json())["state"] != "running" and d,
                        what="agent to stop")
        assert done["state"] == "failed" and "tool calls as text" in done["error"]
        assert done["answer"] is None


@pytest.mark.parametrize("text,expected", [
    ('{"name": "read_csv", "parameters": {"filename": "s.csv"}}', True),
    ('}\n{"name": "x", "arguments": {}}\n{"name": "x", "arguments": {}}', True),
    ("Number of students: 8\nTop student: Dara", False),
    ('I called {"name": "x"} earlier and it worked.', False),
    ("", False),
])
def test_looks_like_tool_call(text, expected):
    assert agents.looks_like_tool_call(text) is expected
