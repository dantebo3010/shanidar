"""Model pull: the owner of a worker PC asks it to download an Ollama model, and watches the progress.

  POST /models/pull  {model, worker_ids?}  -> one 'pull' job per target PC (default: all your online PCs with Ollama)
  GET  /models/pulls                       -> your pull jobs with live progress
  POST /worker/jobs/{id}/progress          -> worker reports {status, completed, total} (bytes)

Only a PC's owner may make it download a model: it uses their disk and internet. ':cloud' models are
refused (they forward prompts to a third party, which a worker must never do).
"""
import re
import time

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from shanidar.coordinator import auth, jobs, leases, scheduler
from shanidar.coordinator.db import row

MODEL_RE = re.compile(r"^[a-z0-9][a-z0-9._\-/]{0,120}(:[a-z0-9._\-]{1,60})?$")


class PullRequest(BaseModel):
    model: str = Field(min_length=1, max_length=180)
    worker_ids: list[int] | None = None


class Progress(BaseModel):
    status: str = Field(max_length=200)
    completed: int = 0
    total: int = 0


def check_model_name(name: str) -> str:
    name = name.strip().lower()
    if not MODEL_RE.match(name):
        raise HTTPException(422, "not a valid Ollama model name (e.g. qwen2.5:7b or library/llama3.1:8b)")
    if name.endswith(":cloud") or "-cloud" in name.split(":")[-1]:
        raise HTTPException(422, "':cloud' models run on a third-party service, not on your PC; they can't be pulled")
    return name


def progress_view(state, job: dict) -> dict | None:
    p = state.progress.get(job["id"])
    if not p:
        return None
    pct = round(100 * p["completed"] / p["total"], 1) if p["total"] else None
    return {**p, "percent": pct}


def register(app: FastAPI) -> None:
    def db(request: Request):
        return request.app.state.db.conn

    @app.post("/models/pull")
    def pull(body: PullRequest, request: Request, user=Depends(auth.current_user), conn=Depends(db)):
        model = check_model_name(body.model)
        mine = [row(w) for w in conn.execute("SELECT * FROM workers WHERE owner_user_id = ?", (user["id"],))]
        if body.worker_ids is not None:
            unknown = set(body.worker_ids) - {w["id"] for w in mine}
            if unknown:
                raise HTTPException(403, f"you can only pull models onto your own machines (not {sorted(unknown)})")
            targets = [w for w in mine if w["id"] in body.worker_ids]
        else:
            targets = [w for w in mine if w["state"] in scheduler.WORKING_STATES]  # a download needs little RAM
        targets = [w for w in targets if "pull" in (w["caps"] or {}).get("job_types", [])]
        if not targets:
            raise HTTPException(409, "none of the chosen machines is online with Ollama running")
        out = []
        for w in targets:
            if scheduler.has_model(w["caps"], model):
                out.append({"worker_id": w["id"], "worker": w["name"], "job_id": None, "status": "already installed"})
                continue
            job = jobs.create_job(conn, user, "pull", {"model": model}, {"target_worker": w["id"]}, "private",
                                  f"pull {model} on {w['name']}")
            out.append({"worker_id": w["id"], "worker": w["name"], "job_id": job["id"], "status": "queued"})
        return {"model": model, "pulls": out}

    @app.get("/models/pulls")
    def pulls(request: Request, user=Depends(auth.current_user), conn=Depends(db), limit: int = 30):
        out = []
        for r in conn.execute("SELECT * FROM jobs WHERE type = 'pull' AND user_id = ? ORDER BY id DESC LIMIT ?",
                              (user["id"], limit)):
            j = row(r)
            w = conn.execute("SELECT name FROM workers WHERE id = ?",
                             ((j["requirements"] or {}).get("target_worker"),)).fetchone()
            out.append({"job_id": j["id"], "model": j["spec"]["model"], "worker": w["name"] if w else None,
                        "worker_id": (j["requirements"] or {}).get("target_worker"), "state": j["state"],
                        "error": j["error"], "progress": progress_view(request.app.state, j),
                        "created_at": j["created_at"], "finished_at": j["finished_at"]})
        return out

    @app.post("/worker/jobs/{job_id}/progress")
    def report(job_id: int, body: Progress, request: Request, w=Depends(auth.current_worker), conn=Depends(db)):
        if not leases.touch(conn, job_id, w["id"], time.time()):  # progress = alive: extends the lease
            raise HTTPException(409, "you do not hold this job")
        request.app.state.progress[job_id] = {**body.model_dump(), "at": time.time()}
        return {"ok": True}
