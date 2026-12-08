"""Anthropic-style /v1/messages: an adapter over the gateway (local/community/providers) + native Anthropic."""
import json
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from shanidar.coordinator import anthropic_api
from shanidar.coordinator.app import create_app

KEY = "sk-ant-test-GOOD-1234"
CAPS = {"job_types": ["chat"], "models": ["llama3.1:8b"], "vram_gb": 8, "ram_gb": 16, "gpu_name": "RTX"}
TOOL = {"name": "get_weather", "description": "weather", "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}}}
SENT = {}


def anthropic_upstream(request: httpx.Request) -> httpx.Response:
    SENT["url"], SENT["headers"] = str(request.url), dict(request.headers)
    SENT["body"] = json.loads(request.content) if request.content else None
    if request.url.path.endswith("/models"):
        return httpx.Response(200, json={"data": []})
    return httpx.Response(200, json={"id": "msg_native", "type": "message", "role": "assistant",
                                     "content": [{"type": "text", "text": "native hi"}], "stop_reason": "end_turn",
                                     "usage": {"input_tokens": 3, "output_tokens": 2}})


@pytest.fixture
def env(tmp_path):
    app = create_app(tmp_path, sweep=False)
    app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(anthropic_upstream))
    with TestClient(app) as c:
        key = (tmp_path / "admin.key").read_text()
        yield c, {"x-api-key": key, "anthropic-version": "2023-06-01"}, {"Authorization": f"Bearer {key}"}


def worker_answers(c, bearer, result):
    w = c.post("/workers/register", json={"name": "pc", "caps": CAPS}, headers=bearer).json()
    wh = {"Authorization": f"Bearer {w['token']}"}
    seen = {}

    def run():
        for _ in range(200):
            r = c.post("/worker/lease", params={"wait": 0}, headers=wh)
            if r.status_code == 200:
                seen["job"] = r.json()
                jid = r.json()["id"]
                text = result["message"].get("content", "")
                if text:
                    c.post(f"/worker/jobs/{jid}/stream", json={"attempt": r.json()["attempts"], "delta": text}, headers=wh)
                c.post(f"/worker/jobs/{jid}/complete", json={"result": result}, headers=wh)
                return

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, seen


# ---------- translation ----------
def test_request_translation_covers_system_tools_and_tool_results():
    oai = anthropic_api.to_openai({
        "model": "local/llama3.1:8b", "max_tokens": 50, "system": [{"type": "text", "text": "Be brief."}],
        "tools": [TOOL], "tool_choice": {"type": "any"}, "stop_sequences": ["END"],
        "messages": [
            {"role": "user", "content": "Weather in Erbil?"},
            {"role": "assistant", "content": [{"type": "text", "text": "Checking."},
                                              {"type": "tool_use", "id": "toolu_1", "name": "get_weather", "input": {"city": "Erbil"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "31C"},
                                         {"type": "text", "text": "Thanks"}]}]})
    m = oai["messages"]
    assert m[0] == {"role": "system", "content": "Be brief."}
    assert m[2]["tool_calls"][0]["function"] == {"name": "get_weather", "arguments": '{"city": "Erbil"}'}
    assert m[3] == {"role": "tool", "tool_call_id": "toolu_1", "content": "31C"} and m[4]["content"] == "Thanks"
    assert oai["tools"][0]["function"]["parameters"] == TOOL["input_schema"] and oai["tool_choice"] == "required"
    assert oai["max_tokens"] == 50 and oai["stop"] == ["END"]


def test_response_translation_text_and_tool_use():
    out = anthropic_api.to_anthropic({"id": "chatcmpl-9", "choices": [{"finish_reason": "tool_calls", "message": {
        "content": None, "tool_calls": [{"id": "call_9_0", "function": {"name": "get_weather", "arguments": '{"city":"Duhok"}'}}]}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 4}}, "local/llama3.1:8b")
    assert out["stop_reason"] == "tool_use" and out["content"] == [
        {"type": "tool_use", "id": "call_9_0", "name": "get_weather", "input": {"city": "Duhok"}}]
    assert out["usage"] == {"input_tokens": 10, "output_tokens": 4} and out["type"] == "message"


# ---------- through the gateway ----------
def test_local_model_with_x_api_key_non_stream(env):
    c, xkey, bearer = env
    t, seen = worker_answers(c, bearer, {"message": {"role": "assistant", "content": "سڵاو!"}, "eval_count": 2,
                                         "prompt_eval_count": 5})
    r = c.post("/v1/messages", headers=xkey, json={"model": "local/llama3.1:8b", "max_tokens": 20, "system": "Kurdish only.",
                                                    "messages": [{"role": "user", "content": "hi"}]})
    t.join(5)
    d = r.json()
    assert r.status_code == 200 and d["content"] == [{"type": "text", "text": "سڵاو!"}] and d["stop_reason"] == "end_turn"
    assert d["usage"] == {"input_tokens": 5, "output_tokens": 2} and d["shanidar"]["route"] == "local"
    assert seen["job"]["spec"]["messages"][0] == {"role": "system", "content": "Kurdish only."}
    assert seen["job"]["spec"]["options"]["num_predict"] == 20       # max_tokens reached the model


def test_streaming_events_in_anthropic_order(env):
    c, xkey, bearer = env
    t, _ = worker_answers(c, bearer, {"message": {"role": "assistant", "content": "Hello there"}, "eval_count": 2})
    with c.stream("POST", "/v1/messages", headers=xkey, json={"model": "local/llama3.1:8b", "max_tokens": 20, "stream": True,
                                                               "messages": [{"role": "user", "content": "hi"}]}) as r:
        events = [line[7:] for line in r.iter_lines() if line.startswith("event: ")]
        assert r.status_code == 200
    t.join(5)
    assert events[0] == "message_start" and events[-2:] == ["message_delta", "message_stop"]
    assert "content_block_start" in events and "content_block_delta" in events and "content_block_stop" in events


def test_tool_use_stream(env):
    c, xkey, bearer = env
    t, _ = worker_answers(c, bearer, {"message": {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": "get_weather", "arguments": {"city": "Erbil"}}}]}, "eval_count": 9})
    with c.stream("POST", "/v1/messages", headers=xkey, json={"model": "local/llama3.1:8b", "max_tokens": 50, "stream": True,
                                                               "tools": [TOOL], "messages": [{"role": "user", "content": "w?"}]}) as r:
        datas = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    t.join(5)
    start = next(d for d in datas if d["type"] == "content_block_start")
    assert start["content_block"]["type"] == "tool_use" and start["content_block"]["name"] == "get_weather"
    partial = "".join(d["delta"]["partial_json"] for d in datas if d["type"] == "content_block_delta")
    assert json.loads(partial) == {"city": "Erbil"}
    assert next(d for d in datas if d["type"] == "message_delta")["delta"]["stop_reason"] == "tool_use"


def test_errors_use_anthropic_shape(env):
    c, xkey, _ = env
    r = c.post("/v1/messages", headers=xkey, json={"model": "local/llama3.1:8b", "messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 400 and r.json()["type"] == "error" and "max_tokens" in r.json()["error"]["message"]
    r = c.post("/v1/messages", headers=xkey, json={"model": "community/none", "max_tokens": 5,
                                                    "messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 404 and r.json()["error"]["type"] == "not_found_error"
    assert c.post("/v1/messages", headers={"x-api-key": "wrong"}, json={}).status_code == 401


def test_images_to_a_local_model_are_refused_not_dropped(env):
    c, xkey, bearer = env
    c.post("/workers/register", json={"name": "pc", "caps": CAPS}, headers=bearer)
    r = c.post("/v1/messages", headers=xkey, json={"model": "local/llama3.1:8b", "max_tokens": 5, "messages": [
        {"role": "user", "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBOR"}},
                                     {"type": "text", "text": "what is this?"}]}]})
    assert r.status_code == 400 and "can't see images" in r.json()["error"]["message"]   # text-only model


def test_native_anthropic_passthrough_with_users_key(env):
    c, xkey, bearer = env
    assert c.post("/v1/messages", headers=xkey, json={"model": "anthropic/claude-x", "max_tokens": 5,
                                                       "messages": [{"role": "user", "content": "hi"}]}).status_code == 400
    c.put("/connections/anthropic", json={"api_key": KEY}, headers=bearer)
    r = c.post("/v1/messages", headers={**xkey, "anthropic-beta": "some-beta"},
               json={"model": "anthropic/claude-x", "max_tokens": 5, "messages": [{"role": "user", "content": "hi"}]})
    assert r.json()["content"][0]["text"] == "native hi"
    assert SENT["url"].endswith("/v1/messages") and SENT["body"]["model"] == "claude-x"
    assert SENT["headers"]["x-api-key"] == KEY and SENT["headers"]["anthropic-beta"] == "some-beta"   # user's key, not ours


# ---------- /v1/messages/count_tokens ----------
def test_count_tokens_estimate_is_flagged_and_script_aware(env):
    c, xkey, _ = env
    body = {"model": "local/llama3.1:8b", "messages": [{"role": "user", "content": "hello world " * 20}]}
    r = c.post("/v1/messages/count_tokens", headers=xkey, json=body).json()
    assert r["shanidar"]["estimate"] is True and 50 < r["input_tokens"] < 80     # 240 ASCII chars ~ 60 tokens
    kurdish = c.post("/v1/messages/count_tokens", headers=xkey, json={
        "model": "local/llama3.1:8b", "messages": [{"role": "user", "content": "سڵاو " * 48}]}).json()
    assert kurdish["input_tokens"] > r["input_tokens"]                           # same length, more tokens
    with_tools = c.post("/v1/messages/count_tokens", headers=xkey, json={**body, "tools": [TOOL]}).json()
    assert with_tools["input_tokens"] > r["input_tokens"]


def test_count_tokens_exact_runs_the_model(env):
    c, xkey, bearer = env
    t, seen = worker_answers(c, bearer, {"message": {"role": "assistant", "content": "x"}, "eval_count": 1,
                                         "prompt_eval_count": 42})
    r = c.post("/v1/messages/count_tokens?exact=true", headers=xkey, json={
        "model": "local/llama3.1:8b", "messages": [{"role": "user", "content": "hi"}]}).json()
    t.join(5)
    assert r == {"input_tokens": 42, "shanidar": {"estimate": False, "method": "measured on the model"}}
    assert seen["job"]["spec"]["options"]["num_predict"] == 1                    # only 1 token generated


def test_count_tokens_anthropic_passthrough(env):
    c, xkey, bearer = env
    c.put("/connections/anthropic", json={"api_key": KEY}, headers=bearer)
    c.post("/v1/messages/count_tokens", headers=xkey, json={"model": "anthropic/claude-x",
                                                            "messages": [{"role": "user", "content": "hi"}]})
    assert SENT["url"].endswith("/v1/messages/count_tokens") and SENT["body"]["model"] == "claude-x"
    assert SENT["headers"]["x-api-key"] == KEY
