"""Fallback routing: opt-in only, never silently less private, transparent about what was skipped."""
import json
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from shanidar.coordinator import gateway
from shanidar.coordinator.app import create_app

KEY = "sk-test-GOOD-1234"
CAPS = {"job_types": ["chat"], "models": ["gemma3:4b"], "vram_gb": 8, "ram_gb": 16, "gpu_name": "RTX"}
MSG = [{"role": "user", "content": "hi"}]
STATE = {"status": 200, "calls": 0}


def provider(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/models"):
        return httpx.Response(200, json={"data": []})
    STATE["calls"] += 1
    if STATE["status"] != 200:
        return httpx.Response(STATE["status"], json={"error": {"message": "overloaded"}})
    return httpx.Response(200, json={"id": "p", "object": "chat.completion", "choices": [
        {"index": 0, "message": {"role": "assistant", "content": "from provider"}, "finish_reason": "stop"}]})


@pytest.fixture
def env(tmp_path):
    STATE.update(status=200, calls=0)
    app = create_app(tmp_path, sweep=False)
    app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(provider))
    with TestClient(app) as c:
        admin = {"Authorization": f"Bearer {(tmp_path / 'admin.key').read_text()}"}
        user = {"Authorization": f"Bearer {c.post('/users', json={'name': 'dana'}, headers=admin).json()['api_key']}"}
        c.put("/connections/openai", json={"api_key": KEY}, headers=user)
        yield c, admin, user


def chat(c, who, **body):
    return c.post("/v1/chat/completions", json={"messages": MSG, **body}, headers=who)


def test_no_fallback_unless_opted_in(env):
    c, _, user = env
    r = chat(c, user, model="community/gemma3:4b")      # nobody has the model, no fallback list
    assert r.status_code == 404 and r.json()["error"]["type"] == "model_not_found"   # immediate, never hangs
    assert STATE["calls"] == 0                          # and the user's provider key was NOT used
    assert c.get("/jobs", headers=user).json() == []    # no orphan job queued


def test_less_private_fallback_needs_explicit_permission(env):
    c, _, user = env
    r = chat(c, user, model="local/gemma3:4b", fallback=["openai/gpt-4o-mini"])
    assert r.status_code == 400 and "allow_less_private" in r.json()["error"]["message"]
    assert STATE["calls"] == 0                                          # nothing was sent anywhere
    r = chat(c, user, model="local/gemma3:4b", fallback=["openai/gpt-4o-mini"], fallback_allow_less_private=True)
    assert r.status_code == 200 and r.json()["choices"][0]["message"]["content"] == "from provider"
    assert "local/gemma3:4b" in r.headers["X-Shanidar-Fallback"]        # says what was skipped and why
    assert r.headers["X-Shanidar-Model"] == "openai/gpt-4o-mini" and r.json()["shanidar"]["model"] == "openai/gpt-4o-mini"
    assert r.json()["shanidar"]["skipped"][0]["reason"].startswith("none of your online machines")


def test_more_private_fallback_is_allowed_without_flag():
    gateway.check_chain(["openai/gpt-4o", "community/gemma3:4b", "local/gemma3:4b"], False)


def test_community_without_model_falls_back_to_own_key(env):
    c, _, user = env
    r = chat(c, user, model="community/gemma3:4b", fallback=["openai/gpt-4o-mini"], fallback_allow_less_private=True)
    assert r.status_code == 200 and STATE["calls"] == 1
    assert "no online community worker" in r.headers["X-Shanidar-Fallback"]


def test_provider_overloaded_falls_back_to_next_provider_but_not_on_bad_request(env):
    c, _, user = env
    c.put("/connections/groq", json={"api_key": KEY}, headers=user)
    STATE["status"] = 503
    r = chat(c, user, model="openai/gpt-4o-mini", fallback=["groq/llama-3.1-8b-instant"])
    assert r.status_code == 503 and STATE["calls"] == 2                 # tried both; both "overloaded"
    STATE.update(status=400, calls=0)
    r = chat(c, user, model="openai/gpt-4o-mini", fallback=["groq/llama-3.1-8b-instant"])
    assert r.status_code == 400 and STATE["calls"] == 1                 # a bad request is not retried elsewhere


def test_unclaimed_community_job_is_cancelled_then_falls_back(env):
    c, admin, user = env
    # a community worker has the model but is paused (owner busy) -> nobody picks the job up
    w = c.post("/workers/register", json={"name": "busy", "caps": CAPS}, headers=admin).json()
    c.post("/worker/heartbeat", json={"paused": True}, headers={"Authorization": f"Bearer {w['token']}"})
    c.app.state.db.conn.execute("UPDATE workers SET state = 'online'")   # still counted as online/capable
    r = chat(c, user, model="community/gemma3:4b", fallback=["openai/gpt-4o-mini"],
             fallback_allow_less_private=True, fallback_wait_s=1)
    assert r.status_code == 200 and "within 1s" in r.headers["X-Shanidar-Fallback"]
    jobs = c.get("/jobs", headers=user).json()
    assert jobs[0]["state"] == "cancelled"                              # the abandoned job doesn't linger


def test_saved_rule_applies_and_is_validated(env):
    c, _, user = env
    bad = c.put("/routing/fallbacks", headers=user, json={"model": "local/gemma3:4b", "fallback": ["openai/gpt-4o"]})
    assert bad.status_code == 422
    ok = c.put("/routing/fallbacks", headers=user, json={"model": "local/gemma3:4b", "fallback": ["openai/gpt-4o"],
                                                          "allow_less_private": True, "wait_s": 5})
    assert ok.status_code == 200
    assert c.get("/routing/fallbacks", headers=user).json()[0]["fallback"] == ["openai/gpt-4o"]
    r = chat(c, user, model="local/gemma3:4b")                          # rule kicks in, no per-request list
    assert r.status_code == 200 and r.json()["choices"][0]["message"]["content"] == "from provider"
    assert c.delete("/routing/fallbacks/local/gemma3:4b", headers=user).status_code == 200
    assert chat(c, user, model="local/gemma3:4b").status_code == 404    # rule gone -> no fallback


def test_served_by_first_route_reports_no_skips(env):
    c, admin, user = env
    w = c.post("/workers/register", json={"name": "pc", "caps": CAPS}, headers=user).json()   # dana's own PC
    wh = {"Authorization": f"Bearer {w['token']}"}

    def worker():
        for _ in range(200):
            r = c.post("/worker/lease", params={"wait": 0}, headers=wh)
            if r.status_code == 200:
                c.post(f"/worker/jobs/{r.json()['id']}/complete", headers=wh,
                       json={"result": {"message": {"role": "assistant", "content": "from my pc"}, "eval_count": 2}})
                return

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    r = chat(c, user, model="local/gemma3:4b", fallback=["openai/gpt-4o"], fallback_allow_less_private=True)
    t.join(5)
    assert r.json()["choices"][0]["message"]["content"] == "from my pc" and STATE["calls"] == 0
    assert "X-Shanidar-Fallback" not in r.headers and "skipped" not in r.json()["shanidar"]
    assert r.json()["shanidar"]["model"] == "local/gemma3:4b" == r.headers["X-Shanidar-Model"]
