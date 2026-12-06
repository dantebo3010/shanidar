# Plan: First software prototype — community compute platform (MVP)

## Context
The project (see `CLAUDE.md`) is a community-powered AI cloud. Hardware is still being assembled (Xeon has no cooler, no ISP yet), so the user wants to **start with software now**. The project folder contains only `CLAUDE.md` and switch backups — no code exists.

This laptop is a capable dev box and a real GPU worker today: Ryzen 9 5900HX, **RTX 3070 Laptop 8GB**, 16GB RAM, **Docker, Ollama, WSL2 (Kali), Git** installed. No standalone Python (only a venv belonging to another app).

**Goal:** reach the CLAUDE.md §8 milestone in software: a user submits a job → scheduler picks an eligible worker → worker runs it → result + logs stored on trusted storage → contributor gets a verified ledger entry → killing a worker causes detectable requeue / checkpoint resume. Built so the same code later runs with the coordinator on the Xeon and workers on the gaming PC and old Linux PCs.

## Decisions (made for the user; easy to revisit)
- **Python 3.12**, managed with **uv** (fast, one tool for venv + deps). Install: `winget install astral-sh.uv`, then `uv python install 3.12`.
- **Coordinator:** FastAPI + SQLite (WAL mode). SQLite is plenty for the prototype and runs fine on the 16GB Xeon; swap to Postgres later behind a thin data-access module.
- **Workers pull, never get pushed to:** worker long-polls `POST /lease`. Works behind home NAT/firewalls — essential for volunteers.
- **Leases + heartbeats** for failure detection (no "instant handoff" claims).
- **Inference via Ollama's local HTTP API** (already installed); **batch jobs via Docker** with locked-down containers.
- **Credits:** append-only ledger, granted only on verified completion; reward rate is a **config placeholder**, explicitly not final economics.
- Name: **Shanidar** (chosen 2026-12-07; package `shanidar`, CLI `shanidar` / `shan`). Formal trademark/domain registration still pending.
- **Networking = Tailscale** (user request). Every machine (laptop, gaming PC, later Xeon/old PCs, even a friend's PC abroad) joins one tailnet; workers reach the coordinator at its MagicDNS name `http://<coordinator-host>:8000` — no ISP, router, port-forwarding or public exposure needed. Coordinator binds only to the Tailscale IP (+ localhost). Tailnet ACLs: tag `tag:worker` may only reach `tag:coordinator:8000`; workers cannot reach each other or the owner's other devices. App-level worker tokens still required (Tailscale is transport, not job authorization). Install: `winget install tailscale.tailscale`, `tailscale up`; coordinator URL configured via env `SHANIDAR_URL`.
- **Speed first** (user request): smallest thing that works, built in two fast passes instead of five milestones; no ORM, no frontend framework, no auth beyond static tokens, single-file modules where possible.

## Repo layout (new)
```
AI strat up/
  shanidar/
    pyproject.toml          # uv-managed; deps: fastapi, uvicorn, httpx, psutil, nvidia-ml-py, docker, pydantic, pytest
    coordinator/
      app.py                # FastAPI routes
      db.py                 # SQLite schema + queries (only module that touches SQL)
      scheduler.py          # feasibility filter + ranking (pure functions, unit-tested)
      leases.py             # lease grant/expiry/requeue loop
      ledger.py             # append-only credit entries + balances
      storage.py            # artifacts/logs/checkpoints on local disk (later MinIO/S3)
      auth.py               # hashed API keys for users and workers
      static/index.html     # minimal web UI: chat, submit job, jobs, workers, ledger
    worker/
      agent.py              # register, heartbeat, lease loop, pause/drain
      probe.py              # CPU/RAM/GPU/VRAM/Ollama-models detection
      idle.py               # owner-activity detection (local only, nothing private sent)
      runners/ollama_chat.py
      runners/docker_batch.py
    cli/main.py               # `shanidar submit`, `shanidar status`, `shanidar logs`, `shanidar balance`, `shanidar worker pause`
    jobs/examples/          # mnist_checkpoint.py etc. (batch demo images)
    tests/
  docs/
    decisions/0001-*.md     # short ADRs for each choice above
    milestone-log.md        # what was demoed, commands, results
```

## Core data model (SQLite)
- `users(id, name, api_key_hash, trust)`
- `workers(id, owner_user_id, token_hash, trusted bool, cpu_cores, ram_gb, gpu_name, vram_gb, models json, labels, last_heartbeat, rtt_ms, state[online|paused|draining|offline], reliability)`
- `jobs(id, user_id, type[chat|batch|benchmark], spec json, requirements json, classification[public|private], state[queued|leased|running|succeeded|failed], attempts, max_attempts, checkpoint_ref, result_ref, created/updated)`
- `leases(id, job_id, worker_id, expires_at, active)`
- `ledger(id, user_id, delta, kind[earn|spend|adjust], job_id, work_units, rate_version, created_at)` — append-only; balance = SUM.

## Key behaviours
1. **Scheduling (`scheduler.py`):** step 1 hard filter — type supported, VRAM/RAM ≥ requirement, model present (or pullable), `classification=private` ⇒ only `trusted` workers, worker not paused. Step 2 rank — reliability, current load, measured RTT, (later) region. Pure function `pick(job, workers) -> worker|None`.
2. **Leases:** lease TTL ~30s, renewed by heartbeat. Background loop expires stale leases → job back to `queued`, `attempts+1`, worker reliability decremented; `max_attempts` → `failed`.
3. **Checkpointing:** batch jobs write to `/ckpt` inside the container; worker uploads checkpoints periodically; on requeue the next worker downloads the latest checkpoint and the job resumes.
4. **Owner-first (`idle.py`):** if local CPU/GPU use by *other* processes exceeds a threshold, or the owner runs `shanidar worker pause`, the worker stops leasing, lets chat jobs finish, and checkpoints+releases batch jobs.
5. **Container sandbox (`docker_batch.py`):** image allowlist, `--network none`, `--read-only` + tmpfs, non-root user, `--cpus/--memory` limits, `--gpus` only when required, no host mounts except job in/out dirs. Never run on the owner's Windows host directly.
6. **Credits (`ledger.py`):** on success, compute `work_units` (chat: generated tokens; batch: benchmark-normalized seconds) × `RATE[rate_version]` from config. Verification v1: trusted workers accepted; for untrusted workers, a configurable % of deterministic jobs are re-run on a second worker and outputs hash-compared before credit is granted. Credits are never auto-spent.

## Build order — two fast passes
- **Pass A (one session): working loop + chatbot.** Install uv + Tailscale, scaffold, `git init`. Coordinator (jobs, workers, leases, ledger, scheduler) + worker agent + `chat` runner via Ollama (small model that fits 8GB, e.g. `llama3.2:3b` / `qwen2.5:7b` q4) + one-page web UI. Laptop is coordinator *and* GPU worker. **Demo:** chat in browser → job leased → answered → credit row; kill worker → lease expires → requeued → completes on restart.
- **Pass B (next session): batch + multi-worker + Tailscale.** Docker batch runner with sandbox flags + MNIST checkpoint job; second CPU-only worker (container on laptop, then the gaming PC over Tailscale); private-job → trusted-only rule; owner-busy pause. **Demo:** stop worker at epoch 3 → other worker resumes from epoch 3; chat routes to GPU, CPU batch to CPU worker.
- **Later (when hardware ready):** move coordinator to the Xeon on the tailnet; old PCs join as CPU workers. Nothing in code changes — only `SHANIDAR_URL`.

Deferred to save time: ADR docs (one `docs/decisions.md` instead), redundancy-based verification (keep the hook, trust-only for now), RTT/region ranking.

Deliberately **out of scope** now: Kubernetes, payments/subscriptions, plugin marketplace, coding agent, multi-region, real user signup.

## Verification
- `uv run pytest` — unit tests for `scheduler.pick` (feasibility + private/trusted rule), lease expiry/requeue, ledger balance math and no-auto-spend.
- Integration test: start coordinator + 2 in-process workers, submit jobs, kill one worker, assert requeue, completion, and exactly one ledger credit per job.
- Manual demo per milestone: `uv run uvicorn shanidar.coordinator.app:app`, `uv run python -m shanidar.worker.agent`, `shanidar submit ...`, open `http://localhost:8000` for chat/jobs/workers/ledger; record commands and outputs in `docs/milestone-log.md`.

## Working style
Build one milestone at a time, show the demo, get the user's OK before the next. Keep code small and explained; update `CLAUDE.md` with confirmed facts (e.g. laptop specs, what's built).
