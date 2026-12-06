"""Model gateway: one OpenAI-compatible API for every model, wherever it runs.

  local/<model>      -> the caller's OWN worker(s) only (their PC). Free, earns no credits.
  community/<model>  -> community workers (bare model names too). Free tier / credits.
  <provider>/<model> -> external provider using the caller's own key. Billed by the provider.

Any tool that speaks the OpenAI API can point at  <coordinator>/v1  with a platform key.
"""
import json
import time

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from shanidar import config
from shanidar.coordinator import auth, jobs, providers
from shanidar.coordinator.db import now, row, tx

# Generation options passed through to Ollama on local/community routes (OpenAI name -> Ollama name).
OLLAMA_OPTIONS = {"temperature": "temperature", "top_p": "top_p", "seed": "seed", "stop": "stop",
                  "max_tokens": "num_predict", "max_completion_tokens": "num_predict"}
MODELS_CACHE_S = 600


class Connect(BaseModel):
    api_key: str = Field(min_length=8, max_length=500)
    base_url: str | None = None


def community_chats_today(conn, user_id: int) -> int:
    """Free-tier usage: community chat jobs in the last 24 h (local runs and re-runs don't count)."""
    return conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE user_id = ? AND type = 'chat' AND created_at > ?"
        " AND verifies_job_id IS NULL AND json_extract(requirements, '$.owner_only') IS NULL",
        (user_id, now() - 86400)).fetchone()[0]


def check_free_quota(conn, user: dict) -> None:
    if not user["is_admin"] and community_chats_today(conn, user["id"]) >= config.FREE_CHATS_PER_DAY:
        raise HTTPException(429, f"free tier limit reached ({config.FREE_CHATS_PER_DAY} community chats per 24 h);"
                                 " local models and your own provider keys are not limited")


def log_usage(conn, user_id, route, provider, model, job_id=None, prompt=None, completion=None, status=200):
    with tx(conn):
        conn.execute(
            "INSERT INTO usage(user_id, route, provider, model, job_id, prompt_tokens, completion_tokens, status,"
            " created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (user_id, route, provider, model, job_id, prompt, completion, status, now()))


def _oai_error(status: int, message: str, type_: str = "invalid_request_error") -> JSONResponse:
    return JSONResponse({"error": {"message": message, "type": type_, "code": status}}, status_code=status)


def _chunk(cid: str, model: str, delta: dict, finish=None, extra: dict | None = None) -> str:
    c = {"id": cid, "object": "chat.completion.chunk", "created": int(time.time()), "model": model,
         "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if extra:
        c.update(extra)
    return f"data: {json.dumps(c)}\n\n"


def register(app: FastAPI) -> None:
    def db(request: Request):
        return request.app.state.db.conn

    # ---------- provider connections (bring your own key) ----------
    @app.get("/providers")
    def list_providers():
        return [{"id": k, "name": v["name"], "base_url": v["base_url"]} for k, v in providers.PROVIDERS.items()]

    @app.get("/connections")
    def connections(user=Depends(auth.current_user), conn=Depends(db)):
        return providers.list_keys(conn, user["id"])

    @app.put("/connections/{provider}")
    async def connect(provider: str, body: Connect, request: Request, user=Depends(auth.current_user)):
        if provider not in providers.PROVIDERS:
            raise HTTPException(404, f"unknown provider; choose one of {sorted(providers.PROVIDERS)}")
        base = providers.PROVIDERS[provider]["base_url"]
        if provider == "custom":
            if not body.base_url:
                raise HTTPException(422, "custom provider needs base_url (an OpenAI-compatible /v1 URL)")
            try:
                base = providers.check_custom_url(body.base_url, allow_private=bool(user["is_admin"]))
            except ValueError as e:
                raise HTTPException(422, str(e))
        # verify the key by listing models; store either way so a flaky network doesn't block setup
        status = "unverified"
        try:
            r = await request.app.state.http.get(f"{base}/models", headers=providers.auth_headers(provider, body.api_key),
                                                 timeout=10)
            if r.status_code in (401, 403):
                raise HTTPException(400, f"{providers.PROVIDERS[provider]['name']} rejected this key ({r.status_code})")
            if r.status_code == 200:
                status = "verified"
        except HTTPException:
            raise
        except Exception:
            pass
        conn = request.app.state.db.conn
        with tx(conn):
            providers.save_key(conn, request.app.state.keybox, user["id"], provider, body.api_key,
                               base if provider == "custom" else None, status)
        request.app.state.__dict__.setdefault("models_cache", {}).pop((user["id"], provider), None)
        return {"provider": provider, "status": status, "key": f"…{body.api_key[-4:]}"}

    @app.delete("/connections/{provider}")
    def disconnect(provider: str, user=Depends(auth.current_user), conn=Depends(db)):
        with tx(conn):
            n = conn.execute("DELETE FROM provider_keys WHERE user_id = ? AND provider = ?",
                             (user["id"], provider)).rowcount
        if not n:
            raise HTTPException(404, "not connected")
        return {"ok": True}

    @app.get("/usage")
    def usage(user=Depends(auth.current_user), conn=Depends(db), limit: int = 100):
        return [dict(r) for r in conn.execute(
            "SELECT route, provider, model, job_id, prompt_tokens, completion_tokens, status, created_at"
            " FROM usage WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user["id"], limit))]

    # ---------- OpenAI-compatible API ----------
    @app.get("/v1/models")
    async def models(request: Request, user=Depends(auth.current_user)):
        conn, out = request.app.state.db.conn, []
        for r in conn.execute("SELECT owner_user_id, caps FROM workers WHERE state = 'online'"):
            caps = json.loads(r["caps"])
            if "chat" not in caps.get("job_types", []):
                continue
            for m in caps.get("models", []):
                out.append({"id": f"community/{m}", "object": "model", "owned_by": "community"})
                if r["owner_user_id"] == user["id"]:
                    out.append({"id": f"local/{m}", "object": "model", "owned_by": "your-pc"})
        for c in providers.list_keys(conn, user["id"]):
            for mid in await _provider_models(request, user["id"], c["provider"]):
                out.append({"id": f"{c['provider']}/{mid}", "object": "model", "owned_by": c["provider"]})
        uniq = {m["id"]: m for m in out}
        return {"object": "list", "data": sorted(uniq.values(), key=lambda m: m["id"])}

    async def _provider_models(request: Request, user_id: int, provider: str) -> list[str]:
        cache = request.app.state.__dict__.setdefault("models_cache", {})
        hit = cache.get((user_id, provider))
        if hit and time.time() - hit[0] < MODELS_CACHE_S:
            return hit[1]
        creds = providers.get_credentials(request.app.state.db.conn, request.app.state.keybox, user_id, provider)
        ids: list[str] = []
        if creds:
            try:
                r = await request.app.state.http.get(f"{creds[0]}/models",
                                                     headers=providers.auth_headers(provider, creds[1]), timeout=8)
                if r.status_code == 200:
                    ids = sorted(m["id"] for m in r.json().get("data", []) if "id" in m)
            except Exception:
                pass
        cache[(user_id, provider)] = (time.time(), ids)
        return ids

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request, user=Depends(auth.current_user)):
        try:
            body = await request.json()
        except Exception:
            return _oai_error(400, "body must be JSON")
        model_id = body.get("model") or config.DEFAULT_CHAT_MODEL
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            return _oai_error(400, "messages must be a non-empty list")
        r = providers.route(model_id)
        if r.kind == "provider":
            return await _proxy(request, user, r, body)
        return await _run_on_workers(request, user, r, model_id, body)

    async def _proxy(request: Request, user: dict, r: providers.Route, body: dict):
        """External provider with the user's own key. Runs on the coordinator only — keys never reach workers."""
        conn = request.app.state.db.conn
        creds = providers.get_credentials(conn, request.app.state.keybox, user["id"], r.provider)
        if creds is None:
            return _oai_error(400, f"connect your {providers.PROVIDERS[r.provider]['name']} API key first "
                                   f"(PUT /connections/{r.provider})")
        base, key = creds
        http = request.app.state.http
        upstream = {**body, "model": r.model}
        headers = {**providers.auth_headers(r.provider, key), "Content-Type": "application/json"}
        if body.get("stream"):
            req = http.build_request("POST", f"{base}/chat/completions", json=upstream, headers=headers)
            resp = await http.send(req, stream=True)
            log_usage(conn, user["id"], "provider", r.provider, r.model, status=resp.status_code)
            if resp.status_code >= 400:
                detail = (await resp.aread()).decode(errors="replace")
                await resp.aclose()
                return _oai_error(resp.status_code, f"{r.provider}: {detail[:500]}", "upstream_error")

            async def passthrough():
                try:
                    async for chunk in resp.aiter_bytes():  # decoded (gzip etc.) — we don't forward content-encoding
                        yield chunk
                finally:
                    await resp.aclose()
            return StreamingResponse(passthrough(), media_type="text/event-stream",
                                     headers={"X-Shanidar-Route": f"provider:{r.provider}"})
        resp = await http.post(f"{base}/chat/completions", json=upstream, headers=headers)
        try:
            data = resp.json()
        except Exception:
            data = {"error": {"message": resp.text[:500]}}
        u = data.get("usage") or {}
        log_usage(conn, user["id"], "provider", r.provider, r.model, None,
                  u.get("prompt_tokens"), u.get("completion_tokens"), resp.status_code)
        return JSONResponse(data, status_code=resp.status_code, headers={"X-Shanidar-Route": f"provider:{r.provider}"})

    async def _run_on_workers(request: Request, user: dict, r: providers.Route, model_id: str, body: dict):
        """Local (your own PC) or community: becomes a chat job on a worker; streamed back in OpenAI format."""
        conn = request.app.state.db.conn
        req = {"model": r.model}
        if r.kind == providers.LOCAL:
            req["owner_only"] = user["id"]
            mine = [row(w) for w in conn.execute(
                "SELECT * FROM workers WHERE owner_user_id = ? AND state = 'online'", (user["id"],))]
            if not any(r.model in (w["caps"] or {}).get("models", []) for w in mine):
                return _oai_error(404, f"none of your online machines has '{r.model}'. Start a worker on your PC "
                                       "and pull the model with Ollama (ollama pull <model>).", "model_not_found")
        else:
            try:
                check_free_quota(conn, user)
            except HTTPException as e:
                return _oai_error(429, e.detail, "rate_limit_exceeded")
        options = {o: body[k] for k, o in OLLAMA_OPTIONS.items() if body.get(k) is not None}
        spec = {"model": r.model, "messages": body["messages"], **({"options": options} if options else {})}
        job = jobs.create_job(conn, user, "chat", spec, req, "private" if r.kind == providers.LOCAL else "public")
        cid, route_tag = f"chatcmpl-{job['id']}", f"{r.kind}:job-{job['id']}"

        if body.get("stream"):
            async def sse():
                sent_any = False
                async for kind, data in jobs.follow(request.app.state, job["id"], request.is_disconnected):
                    if kind == "delta":
                        if not sent_any:
                            yield _chunk(cid, model_id, {"role": "assistant", "content": ""})
                            sent_any = True
                        yield _chunk(cid, model_id, {"content": data})
                    elif kind == "reset" and sent_any:
                        yield f"data: {json.dumps({'error': {'message': 'worker changed mid-answer; please retry', 'type': 'server_error'}})}\n\n"
                        return
                    elif kind == "done":
                        _finish_usage(conn, user, r, job["id"], data)
                        if data["state"] != "succeeded":
                            yield f"data: {json.dumps({'error': {'message': data.get('error') or 'job failed', 'type': 'server_error'}})}\n\n"
                            return
                        res = data["result"]
                        yield _chunk(cid, model_id, {}, "stop", {
                            "usage": {"prompt_tokens": res.get("prompt_eval_count", 0),
                                      "completion_tokens": res.get("eval_count", 0),
                                      "total_tokens": res.get("prompt_eval_count", 0) + res.get("eval_count", 0)},
                            "shanidar": {"route": r.kind, "job_id": job["id"], "worker_id": data["worker_id"]}})
                        yield "data: [DONE]\n\n"
                        return
            return StreamingResponse(sse(), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-cache", "X-Shanidar-Route": route_tag})

        final = None
        async for kind, data in jobs.follow(request.app.state, job["id"], request.is_disconnected):
            if kind == "done":
                final = data
        if final is None:
            return _oai_error(499, "client disconnected")
        _finish_usage(conn, user, r, job["id"], final)
        if final["state"] != "succeeded":
            return _oai_error(502, final.get("error") or "job failed", "server_error")
        res = final["result"]
        return JSONResponse({
            "id": cid, "object": "chat.completion", "created": int(final["created_at"]), "model": model_id,
            "choices": [{"index": 0, "message": res["message"], "finish_reason": "stop"}],
            "usage": {"prompt_tokens": res.get("prompt_eval_count", 0), "completion_tokens": res.get("eval_count", 0),
                      "total_tokens": res.get("prompt_eval_count", 0) + res.get("eval_count", 0)},
            "shanidar": {"route": r.kind, "job_id": job["id"], "worker_id": final["worker_id"]},
        }, headers={"X-Shanidar-Route": route_tag})

    def _finish_usage(conn, user, r, job_id, final):
        res = final.get("result") or {}
        log_usage(conn, user["id"], r.kind, None, r.model, job_id, res.get("prompt_eval_count"),
                  res.get("eval_count"), 200 if final["state"] == "succeeded" else 502)
