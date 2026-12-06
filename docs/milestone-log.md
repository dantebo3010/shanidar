# Milestone log

## Pass A — working loop + chatbot (2026-12-06) ✅

Everything ran on the dev laptop (Ryzen 9 5900HX, RTX 3070 Laptop 8GB, 16GB RAM, Windows 11), acting as both coordinator and trusted GPU worker. Ollama model: `gemma3:4b`.

| Check | Result |
| --- | --- |
| `uv run pytest` | 10 passed: scheduler rules, lease expiry/requeue, max attempts, one credit per job, held credit for untrusted volunteers, private jobs refused by untrusted workers, pause, append-only ledger |
| Real chat job via `shanidar chat` | Answered by worker 1 on GPU; 44 tokens → ledger `earn` 0.0044 (placeholder rate `v0-placeholder`) |
| Scheduling overhead | submit → leased in 0.17–0.34 s |
| Warm chat latency (end to end, incl. CLI start) | 2.3 s |
| Cold model load | 160 s for first request (Ollama loading from disk). Fix: worker now pre-loads the default model on start and asks Ollama to keep it loaded 30 min |
| Crash demo | 25 s echo job; worker process killed at ~6 s → lease expired → job requeued 16 s later (TTL 15 s) → restarted worker completed it as attempt 2. Events: `leased → lease_expired → requeued → leased → succeeded` |

Not yet: the retry restarts from zero (no checkpoints) — that is Pass B (Docker batch jobs with checkpoint resume).

### How to run
```powershell
uv sync
uv run uvicorn shanidar.coordinator.app:app --host 127.0.0.1 --port 8000   # creates data/admin.key on first start
$env:SHANIDAR_API_KEY = (Get-Content data\admin.key -Raw).Trim()
uv run python -m shanidar.worker.agent --name laptop-3070                   # first run registers; later runs need no args
uv run shanidar chat "hello"      # or open http://127.0.0.1:8000 and paste the admin key
uv run shanidar workers | uv run shanidar jobs | uv run shanidar balance
uv run shanidar worker pause      # owner takes the PC back; resume with `shanidar worker resume`
```

## Pass B — sandboxed batch jobs, checkpoints, multi-worker routing, owner-first (2026-12-06) ✅ (Tailscale: installed, awaiting login)

Two workers on the laptop: `laptop-3070` (GPU, trusted) and `cpu-sim` (CPU-only, `--no-gpu --types echo,batch`, standing in for an old office PC).

| Check | Result |
| --- | --- |
| `pytest` | 14 passed (adds: CPU jobs prefer CPU workers even with a small reliability gap, image must be on worker, checkpoint read/write only by lease holder, release doesn't burn an attempt or hurt reliability, batch spec validated → 422) |
| Batch image `shanidar/py-numpy:1` | 279 MB; numpy MLP on synthetic data, checkpoint each epoch; 8 epochs → 61.5% test accuracy |
| Sandbox | `--network none` (verified: "Network is unreachable"), read-only root, `--cap-drop ALL`, `no-new-privileges`, non-root uid 10001, CPU/memory/pids limits, `--init`; worker only runs images on its own allowlist |
| Routing | chat → GPU worker; CPU training → CPU worker |
| **Crash + checkpoint resume** | job 8: epochs 1–3 on cpu-sim → worker + container killed → lease expired → GPU worker downloaded epoch-3 checkpoint → epochs 4–8 → **61.5%, identical to an uninterrupted run**; 32 s from crash to finish |
| **Owner pause** | job 12: `shanidar worker pause` after epoch 2 → container stopped, checkpoint kept, job `released` (attempt not counted) → GPU worker resumed from epoch 2 → 61.5% |

Bugs found and fixed during the demos:
- Relative worker home → Docker rejected bind mounts. Now resolved to an absolute path.
- Worker forgot `--no-gpu/--types` after restart. Now persisted in `worker.json`.
- A 0.08 reliability gap outweighed "keep GPUs free". Hardware fit now gets a +30 bonus (tested).
- Container ignored SIGTERM (Python as PID 1) and ran 10 s past the pause. Fixed with `--init`; a job that finishes anyway is now submitted, not released.
- A crashed worker could leave its container running. Worker now removes its orphaned containers on start.

Open questions surfaced:
- **Credit for partial work:** when a job moves between workers, only the finishing worker is credited today. Earlier workers' checkpointed epochs also did useful work — needs a rule (e.g. credit per accepted checkpoint).
- `normalized_seconds` = wall time × CPU limit is a placeholder, not a benchmark.

### Tailscale (2026-12-06) ✅
- Laptop joined the tailnet as `my-laptop` (100.x.y.z), MagicDNS on.
- `tailscale serve --bg 8000` → `https://my-laptop.your-tailnet.ts.net` (tailnet only; coordinator still bound to 127.0.0.1). First HTTPS call took ~30 s while the certificate was issued.
- A third worker (`via-tailscale`, CPU, echo-only) registered and completed echo job 13 entirely over the tailnet URL.
- ACL lockdown from `docs/tailscale.md` not applied yet — do it before any non-owned device joins.

## Pass C — streaming, accounts, free tier, volunteer verification, launcher (2026-12-06) ✅

All on the dev laptop (laptop-only development for now).

| Check | Result |
| --- | --- |
| `pytest` | 27 passed (adds sign-up/login/rate limit, free-chat quota, verification pass/fail/track record, no re-verification of trusted work, live streaming, stream tail regression, auto-pause rules) |
| **Streaming chat** | First words after **0.46 s** (was ~2.3 s for a whole reply); web page and `shanidar chat` both stream |
| Bug found + fixed | Stream lost its last chunk when the job completed (buffer dropped before sent). Stream now sends any unsent tail from the final result; regression test added |
| **Accounts** | `/auth/signup`, `/auth/login` (scrypt password hashes, one key per login, 5 failed tries/min limit); web page has a sign-in screen; `shanidar set-password` for the admin |
| **Free tier** | 50 chats per user per 24 h (placeholder, admin exempt) → HTTP 429 after that |
| **Volunteer verification** | `vol-demo` signed up, ran an untrusted CPU worker; its training job 16 credit was **held** → trusted worker re-ran it as job 18 → results matched → hold cleared and credit **released** (0.00403 spendable). Fail path (forfeit + reliability halved) and track-record release for chat covered by tests |
| **Launcher** | `scripts\start.ps1` starts Docker/Ollama if needed, coordinator, GPU + CPU workers, Tailscale serve; `scripts\stop.ps1` stops them |

Rules (placeholders, configurable via env): `SHANIDAR_VERIFY_RATE` 0.25 (demo used 1.0), `SHANIDAR_TRUST_AFTER` 5 passes, `SHANIDAR_FREE_CHATS` 50, `SHANIDAR_OPEN_SIGNUP` 1.

Not yet demonstrated live: auto-pause end-to-end (logic unit-tested; detection verified earlier).

## Rename: commons → Shanidar (2026-12-07)

Package, CLI (`shanidar` / `shan`), env vars (`SHANIDAR_*`), DB file, worker home and batch image renamed; existing DB, ledger and worker registrations carried over. 28 non-gateway tests pass; `tests/test_gateway.py` failures pre-date the rename (Pass D in progress). Prototype restarted and `shanidar workers` / `shan balance` / `shanidar chat` verified.

## Pass D — universal model gateway: any provider + local models (2026-12-07) ✅

Core idea (user): accept every AI platform's API, and let people use **local models**. One OpenAI-compatible API; the model name picks the route:

| Model id | Runs on | Cost |
| --- | --- | --- |
| `local/<model>` | the caller's **own** workers only (their PC) | free, earns no credits, not counted in the free tier |
| `community/<model>` or bare name | community workers | free tier / credits |
| `<provider>/<model>` | OpenAI, Anthropic, Google, OpenRouter, Mistral, Groq, DeepSeek, xAI, Together, or any https OpenAI-compatible URL (`custom`) | user's own key, billed by the provider |

| Check | Result |
| --- | --- |
| `pytest` | **36 passed** (adds: route parsing; key verified + encrypted at rest; provider call uses the user's key and strips the prefix; provider streaming passthrough; `/v1/models` merges local/community/provider per user; local runs only on own PC, private, free, no self-credit; custom URL can't target private network; own untrusted PC may run its owner's private work) |
| Live `shanidar models` | 7 community + 7 `local/` models from this laptop's Ollama |
| Live local chat | `local/gemma3:4b` answered via worker 1, 37 tokens |
| Live community chat | `community/gemma3:4b` answered, 145 tokens |
| Provider without key | clear 400: "connect your OpenAI API key first" |
| **Official OpenAI Python SDK** (only `base_url` + key changed) | models list 14, non-stream "SDK OK", streaming "1,2,3,4,5" ✅ |

Bugs found + fixed: provider stream used `aiter_raw` (fails on some responses) → `aiter_bytes`; a user's own *untrusted* PC was refused that user's own private `local/` job → owner may always run their own private work (test added).

Not yet: real provider keys untested live (mocked in tests); web Connections tab and grouped model picker only syntax-checked, not clicked through; Anthropic-format (`/v1/messages`) input API not built; consumer subscriptions (ChatGPT Plus etc.) unsupported by design — API keys / official OAuth only.
