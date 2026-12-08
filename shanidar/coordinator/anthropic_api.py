"""Anthropic-style Messages API (POST /v1/messages), so tools built for Claude's API format can use Shanidar.

It is an adapter over the OpenAI-compatible gateway: the request is translated to chat-completions form,
run through the same routing (local / community / provider, fallback, tools), and the answer — JSON or a
live stream — is translated back to Anthropic's format. `anthropic/<model>` without a fallback chain goes
natively to Anthropic with the user's own key, so nothing is lost in translation.
"""
import json
import uuid

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.requests import Request as StarletteRequest

from shanidar.coordinator import auth, providers

SHANIDAR_FIELDS = ("fallback", "fallback_allow_less_private", "fallback_wait_s")
ERROR_TYPES = {400: "invalid_request_error", 401: "authentication_error", 403: "permission_error",
               404: "not_found_error", 413: "request_too_large", 429: "rate_limit_error", 529: "overloaded_error"}
STOP = {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use", "content_filter": "end_turn"}


class Unsupported(ValueError):
    pass


def error(status: int, message: str) -> JSONResponse:
    etype = ERROR_TYPES.get(status, "api_error" if status >= 500 else "invalid_request_error")
    return JSONResponse({"type": "error", "error": {"type": etype, "message": message}}, status_code=status)


def _blocks(content) -> list[dict]:
    return [{"type": "text", "text": content}] if isinstance(content, str) else list(content or [])


def _text_of(content) -> str:
    return "".join(b.get("text", "") for b in _blocks(content) if b.get("type") == "text")


def to_openai(body: dict) -> dict:
    """Anthropic Messages request -> OpenAI chat-completions request."""
    msgs = []
    if body.get("system"):
        msgs.append({"role": "system", "content": _text_of(body["system"])})
    for m in body.get("messages") or []:
        role, blocks = m.get("role"), _blocks(m.get("content"))
        if role == "assistant":
            text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}}
                     for b in blocks if b.get("type") == "tool_use"]
            msgs.append({"role": "assistant", "content": text or None, **({"tool_calls": calls} if calls else {})})
            continue
        # user turn: tool results become OpenAI tool messages (they must follow the assistant's tool calls)
        parts = []
        for b in blocks:
            t = b.get("type")
            if t == "tool_result":
                content = b.get("content")
                text = content if isinstance(content, str) else _text_of(content)
                msgs.append({"role": "tool", "tool_call_id": b.get("tool_use_id"),
                             "content": ("ERROR: " if b.get("is_error") else "") + text})
            elif t == "text":
                parts.append({"type": "text", "text": b.get("text", "")})
            elif t == "image" and (b.get("source") or {}).get("type") == "base64":
                s = b["source"]
                parts.append({"type": "image_url", "image_url": {"url": f"data:{s['media_type']};base64,{s['data']}"}})
            else:
                raise Unsupported(f"content block type '{t}' is not supported")
        if parts:
            only_text = all(p["type"] == "text" for p in parts)
            msgs.append({"role": "user", "content": "".join(p["text"] for p in parts) if only_text else parts})
    out = {"model": body.get("model"), "messages": msgs, "stream": bool(body.get("stream"))}
    if body.get("max_tokens"):
        out["max_tokens"] = body["max_tokens"]
    for k in ("temperature", "top_p"):
        if body.get(k) is not None:
            out[k] = body[k]
    if body.get("stop_sequences"):
        out["stop"] = body["stop_sequences"]
    if body.get("tools"):
        out["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                          "parameters": t.get("input_schema") or {"type": "object"}}}
                        for t in body["tools"]]
    tc = body.get("tool_choice") or {}
    if tc:
        out["tool_choice"] = {"auto": "auto", "any": "required", "none": "none"}.get(tc.get("type")) or \
            {"type": "function", "function": {"name": tc.get("name")}}
    for k in SHANIDAR_FIELDS:
        if k in body:
            out[k] = body[k]
    return out


def to_anthropic(oai: dict, model: str) -> dict:
    """OpenAI chat completion -> Anthropic message."""
    ch = (oai.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    content = [{"type": "text", "text": msg["content"]}] if msg.get("content") else []
    for c in msg.get("tool_calls") or []:
        try:
            args = json.loads(c["function"].get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {"_raw": c["function"].get("arguments")}
        content.append({"type": "tool_use", "id": c.get("id") or f"toolu_{uuid.uuid4().hex[:20]}",
                        "name": c["function"]["name"], "input": args})
    u = oai.get("usage") or {}
    out = {"id": f"msg_{oai.get('id', uuid.uuid4().hex)}", "type": "message", "role": "assistant", "model": model,
           "content": content, "stop_reason": STOP.get(ch.get("finish_reason"), "end_turn"), "stop_sequence": None,
           "usage": {"input_tokens": u.get("prompt_tokens", 0), "output_tokens": u.get("completion_tokens", 0)}}
    if "shanidar" in oai:
        out["shanidar"] = oai["shanidar"]
    return out


def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps({'type': name, **data}, ensure_ascii=False)}\n\n"


async def stream_to_anthropic(body_iterator, model: str):
    """OpenAI SSE chunks (as produced by the gateway or a provider) -> Anthropic SSE events."""
    mid = f"msg_{uuid.uuid4().hex[:24]}"
    yield _event("message_start", {"message": {"id": mid, "type": "message", "role": "assistant", "model": model,
                                               "content": [], "stop_reason": None, "stop_sequence": None,
                                               "usage": {"input_tokens": 0, "output_tokens": 0}}})
    index, open_kind, tools, finish, usage, info, buf = -1, None, {}, None, {}, None, ""

    def close():
        nonlocal open_kind
        if open_kind is not None:
            open_kind = None
            return _event("content_block_stop", {"index": index})
        return ""

    async for piece in body_iterator:
        buf += piece.decode() if isinstance(piece, bytes) else piece
        while "\n" in buf:
            line, buf = buf.split("\n", 1)
            line = line.strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                continue
            chunk = json.loads(data)
            if chunk.get("error"):
                if (s := close()):
                    yield s
                e = chunk["error"]
                yield _event("error", {"error": {"type": "api_error", "message": e.get("message", str(e))}})
                return
            usage = chunk.get("usage") or usage
            info = chunk.get("shanidar") or info
            for ch in chunk.get("choices") or []:
                d = ch.get("delta") or {}
                if d.get("content"):
                    if open_kind != "text":
                        if (s := close()):
                            yield s
                        index += 1
                        open_kind = "text"
                        yield _event("content_block_start", {"index": index, "content_block": {"type": "text", "text": ""}})
                    yield _event("content_block_delta", {"index": index, "delta": {"type": "text_delta", "text": d["content"]}})
                for tc in d.get("tool_calls") or []:
                    key = tc.get("index", 0)
                    if key not in tools:
                        if (s := close()):
                            yield s
                        index += 1
                        tools[key] = index
                        open_kind = f"tool{key}"
                        fn = tc.get("function") or {}
                        yield _event("content_block_start", {"index": index, "content_block": {
                            "type": "tool_use", "id": tc.get("id") or f"toolu_{uuid.uuid4().hex[:20]}",
                            "name": fn.get("name"), "input": {}}})
                    args = (tc.get("function") or {}).get("arguments")
                    if args:
                        yield _event("content_block_delta", {"index": tools[key],
                                                             "delta": {"type": "input_json_delta", "partial_json": args}})
                if ch.get("finish_reason"):
                    finish = ch["finish_reason"]
    if (s := close()):
        yield s
    delta = {"delta": {"stop_reason": STOP.get(finish, "end_turn"), "stop_sequence": None},
             "usage": {"input_tokens": usage.get("prompt_tokens", 0), "output_tokens": usage.get("completion_tokens", 0)}}
    if info:
        delta["shanidar"] = info
    yield _event("message_delta", delta)
    yield _event("message_stop", {})


def estimate_tokens(oai: dict) -> int:
    """Rough input-token estimate without a tokenizer: ~4 characters per token for ASCII text, ~1.2 for other
    scripts, plus a small overhead per message and for tools. Calibrated live on llama3.1:8b (2026-12-07):
    English matched exactly; Sorani Kurdish is split into many more tokens (~1.1 characters each), so a
    lower ratio under-counts badly. Tokenizers differ by model — use ?exact=true when it matters."""
    def chars(s: str) -> float:
        ascii_n = sum(1 for ch in s if ord(ch) < 128)
        return ascii_n / 4 + (len(s) - ascii_n) / 1.2

    n = 0.0
    for m in oai.get("messages") or []:
        n += 4  # role + message framing
        c = m.get("content")
        n += chars(c if isinstance(c, str) else json.dumps(c or "", ensure_ascii=False))
        for tc in m.get("tool_calls") or []:
            n += chars(json.dumps(tc, ensure_ascii=False))
    if oai.get("tools"):
        n += chars(json.dumps(oai["tools"], ensure_ascii=False)) + 10
    return max(1, round(n))


def register(app: FastAPI, chat_completions) -> None:
    """chat_completions: the gateway's OpenAI-compatible handler, called in-process (keeps live streaming)."""

    @app.post("/v1/messages")
    async def messages(request: Request, user=Depends(auth.current_user)):
        try:
            body = await request.json()
        except Exception:
            return error(400, "body must be JSON")
        model = body.get("model")
        if not model or not isinstance(body.get("messages"), list) or not body["messages"]:
            return error(400, "model and a non-empty messages list are required")
        if not body.get("max_tokens"):
            return error(400, "max_tokens is required")
        r = providers.route(model)
        if r.kind == "provider" and r.provider == "anthropic" and not any(k in body for k in SHANIDAR_FIELDS):
            return await _native_anthropic(request, user, r, body)
        try:
            oai = to_openai(body)
        except Unsupported as e:
            return error(400, str(e))
        sent = False

        async def receive():  # hand the translated body to the gateway handler; afterwards, real disconnects
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": json.dumps(oai).encode(), "more_body": False}
            return await request.receive()

        resp = await chat_completions(StarletteRequest(request.scope, receive), user=user)
        headers = {k: v for k, v in resp.headers.items() if k.lower().startswith("x-shanidar")}
        if isinstance(resp, StreamingResponse) and resp.status_code == 200:
            return StreamingResponse(stream_to_anthropic(resp.body_iterator, model), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-cache", **headers})
        data = json.loads(resp.body or b"{}")
        if resp.status_code >= 400:
            e = data.get("error") or {}
            return error(resp.status_code, e.get("message") if isinstance(e, dict) else str(e) or "request failed")
        return JSONResponse(to_anthropic(data, model), headers=headers)

    @app.post("/v1/messages/count_tokens")
    async def count_tokens(request: Request, exact: bool = False, user=Depends(auth.current_user)):
        """Input tokens for a Messages request. anthropic/<m>: Anthropic's own exact count (user's key).
        Otherwise an estimate (Ollama has no tokenizer endpoint), or with ?exact=true for local/community
        models: the prompt is run through the real model on a worker for 1 output token and the measured
        prompt size is returned (costs a small job; community runs count toward the free chat limit)."""
        try:
            body = await request.json()
        except Exception:
            return error(400, "body must be JSON")
        model = body.get("model")
        if not model or not isinstance(body.get("messages"), list) or not body["messages"]:
            return error(400, "model and a non-empty messages list are required")
        r = providers.route(model)
        if r.kind == "provider" and r.provider == "anthropic":
            creds = providers.get_credentials(request.app.state.db.conn, request.app.state.keybox, user["id"], "anthropic")
            if creds is None:
                return error(400, "connect your Anthropic API key first (PUT /connections/anthropic)")
            resp = await request.app.state.http.post(
                f"{creds[0]}/messages/count_tokens", json={**body, "model": r.model},
                headers={"x-api-key": creds[1], "content-type": "application/json",
                         "anthropic-version": request.headers.get("anthropic-version", "2023-06-01")})
            try:
                data = resp.json()
            except Exception:
                data = {"type": "error", "error": {"type": "api_error", "message": resp.text[:300]}}
            return JSONResponse(data, status_code=resp.status_code)
        try:
            oai = to_openai({k: v for k, v in body.items() if k not in SHANIDAR_FIELDS})
        except Unsupported as e:
            return error(400, str(e))
        if exact and r.kind != "provider":
            oai.update(max_tokens=1, stream=False)
            sent = False

            async def receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": json.dumps(oai).encode(), "more_body": False}
                return await request.receive()

            resp = await chat_completions(StarletteRequest(request.scope, receive), user=user)
            data = json.loads(resp.body or b"{}")
            if resp.status_code >= 400:
                e = data.get("error") or {}
                return error(resp.status_code, e.get("message") if isinstance(e, dict) else str(e))
            return {"input_tokens": (data.get("usage") or {}).get("prompt_tokens", 0),
                    "shanidar": {"estimate": False, "method": "measured on the model"}}
        return {"input_tokens": estimate_tokens(oai),
                "shanidar": {"estimate": True, "method": "characters (~4 per token Latin, ~2 other scripts)"}}

    async def _native_anthropic(request: Request, user: dict, r: providers.Route, body: dict):
        conn = request.app.state.db.conn
        creds = providers.get_credentials(conn, request.app.state.keybox, user["id"], "anthropic")
        if creds is None:
            return error(400, "connect your Anthropic API key first (PUT /connections/anthropic)")
        base, key = creds
        headers = {"x-api-key": key, "anthropic-version": request.headers.get("anthropic-version", "2023-06-01"),
                   "content-type": "application/json"}
        if request.headers.get("anthropic-beta"):
            headers["anthropic-beta"] = request.headers["anthropic-beta"]
        upstream = {**body, "model": r.model}
        http = request.app.state.http
        route = {"X-Shanidar-Route": "provider:anthropic", "X-Shanidar-Model": f"anthropic/{r.model}"}
        if body.get("stream"):
            resp = await http.send(http.build_request("POST", f"{base}/messages", json=upstream, headers=headers),
                                   stream=True)
            if resp.status_code >= 400:
                raw = await resp.aread()
                await resp.aclose()
                return JSONResponse(json.loads(raw or b"{}"), status_code=resp.status_code, headers=route)

            async def passthrough():
                try:
                    async for chunk in resp.aiter_bytes():
                        yield chunk
                finally:
                    await resp.aclose()
            return StreamingResponse(passthrough(), media_type="text/event-stream", headers=route)
        resp = await http.post(f"{base}/messages", json=upstream, headers=headers)
        try:
            data = resp.json()
        except Exception:
            data = {"type": "error", "error": {"type": "api_error", "message": resp.text[:500]}}
        return JSONResponse(data, status_code=resp.status_code, headers=route)
