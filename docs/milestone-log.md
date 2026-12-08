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

## Pass E — workload distribution across Windows, Linux and Mac (2026-12-07) ✅

How work is divided: **many independent jobs** go whole to one PC each (pull model = automatic load balancing); **one big job** is split into a *group* of small pieces that every PC pulls in parallel, then combined on the coordinator with a built-in reducer (`collect`, `best_max:<field>`, `best_min:<field>` — no user code on the coordinator). The scheduler matches on **capabilities, not OS name**: `os`, `arch` (x86_64/arm64), `accelerator` (cuda/metal/rocm/none), `runtimes` (docker/ollama), `docker_gpu` (containers can reach the GPU — never on macOS), `bench.cpu_score` (measured speed, 1.0 = this laptop).

| Check | Result |
| --- | --- |
| `pytest` | 55 passed (adds grid expansion, pieces across many PCs + best result, failed pieces reported, straggler backup from checkpoint on a different PC + first-finisher-wins + late result refused, group cancel revokes running pieces, job names, GPU containers only where Docker reaches the GPU, arch/accelerator/os matching, faster CPU preferred, macOS idle parser, a PC that failed a job doesn't get it back) |
| Real **Linux worker** | WSL2 Kali, own Docker engine, reaching the coordinator over **Tailscale** like a remote PC; `scripts/linux-worker-setup.sh` (no root; uv) |
| Benchmark | laptop CPU score ≈ 1.0 (reference); Linux/WSL worker 0.60 |
| **Sweep demo** (group 35) | 6 pieces (3 learning rates × 2 sizes) on 3 PCs: Windows GPU, Windows CPU, Linux. Linux job deliberately frozen after epoch 2 → at 41 s a **backup started on another PC from the epoch-2 checkpoint**, won at 53 s, frozen original auto-cancelled. 6/6 pieces, best `--lr 0.05 --hidden 32` → 64.9 %, total 59 s |
| Rewards | batch work = wall s × CPU limit × the PC's cpu_score (replaces the placeholder) |

Bugs found + fixed in the demos:
- Linux bind mounts keep host ownership → container (uid 10001) couldn't write checkpoints. Jobs now run as the worker's own non-root uid on Linux/macOS.
- One broken PC burned all 3 attempts of a piece. A PC that fails a job is now excluded from that job's retries.
- Group progress counted a piece won by its backup as "cancelled". Fixed (test added).

Not verified: macOS (no Mac here — Apple GPU/idle detection unit-tested only); AMD/ROCm detection; multi-arch (arm64) images; splitting one model across PCs (not attempted — needs fast LAN).

## Plugins — CLI, examples and author docs (2026-12-07) ✅

(Back end by session ai-strat-up-21; this entry covers the CLI, examples and docs.)

| Check | Result |
| --- | --- |
| `shanidar plugins …` | list (-q/--mine/--installed/--kind), show, create, update, publish/unpublish, install/uninstall, fork, archive, run (--input / --input-json / --input-file, --community, --model, --wait), review-queue, review |
| `pytest` | **60 passed** (adds 5 CLI tests driving `main()` against an in-process coordinator: create/list/show from example files, publish → review → approve → new version back to pending, install/fork/archive, run input forms + private-by-default, `--wait` prints the result) |
| Examples in the real Docker sandbox | `word_stats.py` (incl. Sorani text: سڵاو counted 2×), `csv_stats.py` (numpy; empty cell and text column handled) — both exit 0 with correct output |
| Live through the system | `summarizer` (prompt) → chat job on the GPU worker, streamed, correct format; `csv-stats` and `word-stats` (script) → sandboxed batch jobs on the **Linux worker**, correct results |
| Fixes | `--input-json` with bad JSON now gives a clear message + tip instead of a traceback; CLI prints Kurdish/Arabic as letters, not `\u` escapes |

Docs: `docs/plugins.md` (kinds, `INPUT`/`output()` contract, sandbox limits, private vs public + review on every public version, install/fork/archive, trusted-only by default, CLI examples). Examples: `examples/plugins/`.

## Gateway 1/5 — tool calling (2026-12-07) ✅

`/v1/chat/completions` now supports OpenAI-style `tools` on every route.
- **local/community (Ollama):** the gateway translates OpenAI → Ollama on the way in (`tools` as-is; assistant `tool_calls[].function.arguments` JSON string → object; `{role: tool, tool_call_id}` → `{role: tool, tool_name}`; content-part lists flattened to text) and Ollama → OpenAI on the way out (ids `call_<job>_<n>`, arguments as a JSON string, `content: null`, `finish_reason: "tool_calls"`; in streams a `delta.tool_calls` chunk before the finish chunk). `tool_choice: "none"` drops the tools. The worker collects tool calls from Ollama's stream.
- **providers:** passed through unchanged (tools out, tool_calls back).
- **Non-retryable failures:** a 4xx from Ollama (e.g. "gemma3:4b does not support tools") is a `JobError`: the job fails once instead of being retried on 3 PCs, and the client gets **HTTP 400** with the reason.

| Check | Result |
| --- | --- |
| `pytest` | **71 passed** (adds 10: message/tool-call translation incl. Kurdish arguments, local non-stream + stream tool calls, tool_choice none, provider passthrough, non-retryable fail = 1 attempt, 400 to client, worker collects tool calls from Ollama stream, worker raises JobError on Ollama 4xx) |
| Live, official OpenAI SDK, `local/llama3.1:8b` | `finish_reason=tool_calls`, `get_weather({"city": "Sulaymaniyah"})` in 8.5 s → tool result sent back → "The current weather in Sulaymaniyah is 9°C with light rain." Streaming tool call ✅ |
| Live, `local/gemma3:4b` + tools | HTTP 400 "does not support tools" in ~2 s, single attempt |

UI note (for the web session): the chat page doesn't need changes; tool calling is an API feature for apps/agents. Optional later: show "model supports tools" in the model picker (needs per-model capability info from workers — not built).

## Gateway 2/5 — fallback routing (2026-12-07) ✅  (+ fix: failed PC could strand a job)

**Rules:** fallback is **opt-in** — per request (`"fallback": [models]`, `"fallback_allow_less_private"`, `"fallback_wait_s"`) or as a saved rule per model (`PUT/GET/DELETE /routing/fallbacks`, `shanidar fallback set|list|clear`, `shanidar chat --fallback a,b --allow-less-private`). Privacy order: **your PC > community workers > outside provider**; a chain that would move to a less private route is refused (HTTP 400 / 422) unless `allow_less_private` — checked **before anything is sent**. Moving to a more private route needs no flag. A route is skipped when: your PC lacks the model, no online community worker has it, free limit reached, no worker claims the job within `wait_s` (default 20 s; the job is cancelled, not left queued), provider key not connected, provider unreachable or returns 408/409/425/429/5xx/529. Never mid-answer; never on a provider 400/401. Every response says what was skipped: header `X-Shanidar-Fallback` and `shanidar.skipped`.

Also: a community request for a model **no online worker has** (and no fallback) now returns 404 at once instead of queuing a job that would wait forever.

**Fix (from review):** `avoid_workers` is now a preference: a PC that failed a job steps aside only if another online PC could run it; otherwise it may retry (bounded by max_attempts). Previously a private/plugin job with a single trusted PC was stranded after one transient error.

| Check | Result |
| --- | --- |
| `pytest` | **82 passed** (adds 8 fallback tests: no fallback unless opted in + no orphan job, less-private needs permission and nothing is sent, more-private allowed, community→own key, provider 503→next provider but 400 not retried, unclaimed job cancelled then fallback, saved rule validated/applied/deleted, served-first reports no skips; 1 CLI test; 1 regression test for the stranding bug) |
| Live | (1) `community/qwen3:14b`, no fallback → immediate 404 · (2) + `--fallback local/gemma3:4b` → answered by my PC, skip reason shown · (3) `openai/…` with no key → fell back to my PC · (4) `local/…` → `openai/…` without permission → refused before sending |

UI note (for the web session): optional — in Connections or the model picker, a "Fallback" setting per model using `/routing/fallbacks`, with a clear "allow leaving my PC" checkbox; and show `X-Shanidar-Fallback` under an answer ("answered by your PC because …").

## Gateway 3/5 — model pull with progress (2026-12-07) ✅

`POST /models/pull {model, worker_ids?}` → one `pull` job per target PC (default: all **your own** online PCs with Ollama). Only a PC's owner may make it download (it uses their disk and internet); invalid names and `:cloud` models (third-party service) are refused with 422; already-installed models are skipped. The worker streams Ollama's `/api/pull`, sums progress over layers, posts `{status, completed, total}` to `POST /worker/jobs/{id}/progress`; progress appears in `GET /jobs/{id}` (`progress.percent`) and `GET /models/pulls`. After success the worker re-advertises its models on the next heartbeat (≤5 s), so the model is usable at once. Unknown models fail once (not retried); cancelled/paused pulls stop (Ollama keeps the partial download). Own downloads earn no credits. CLI: `shanidar pull MODEL [--worker ID] [--wait]`, `shanidar pulls`.

| Check | Result |
| --- | --- |
| `pytest` | **88 passed** (adds 6: owner-only + targeted to that PC + progress percent + no credit; can't pull onto others' PCs; bad name / :cloud / already installed; no capable PC → 409; worker sums layer progress + triggers caps refresh; unknown model not retryable) |
| Live | `:cloud` refused · `gemma3:4b` "already installed" · `smollm2:135m` (0.25 GB) pulled with live % in 48 s → listed as `local/` and `community/` → answered a chat |

Process hygiene (after a mistake earlier today): restarts now stop only PIDs this session started (`data\pids.json`; the WSL worker writes `data\linux-worker.pid`), never by name.

## Gateway 4/5 — /v1/embeddings (2026-12-07) ✅

OpenAI-compatible `POST /v1/embeddings` on all routes: `local/<m>` (your PC, private), `community/<m>` (workers), `<provider>/<m>` (your key, passed through). Input: a string or up to 256 strings (≤ 400k characters); `encoding_format` `float` or `base64` (float32 little-endian, which the official OpenAI SDK requests by default); `dimensions` only for providers. **No fallback for embeddings, on purpose:** vectors from different models aren't comparable, so silently switching model would corrupt a search index. New `embed` job type on Ollama workers (`/api/embed`); placeholder reward `embed_token`. A model that can't embed → 400; a model nobody has → immediate 404.

Also: the model that actually answered is now reported everywhere (`shanidar.model` + header `X-Shanidar-Model`, incl. provider streams) — requested by the web session for fallback answers. And a bug found live: Ollama stores untagged names as `:latest`, so `all-minilm` didn't match `all-minilm:latest` → fixed with tag-aware matching in the scheduler, gateway and pull (test added).

| Check | Result |
| --- | --- |
| `pytest` | **95 passed** (adds 6 embeddings tests: OpenAI format incl. Kurdish input, base64 decodes exactly like the SDK, validation incl. 413 + immediate 404, can't-embed → 400, provider passthrough with own key, worker calls `/api/embed`; 1 tag-matching test; model field asserted in fallback tests) |
| Live | pulled `all-minilm` (0.04 GB) via `shanidar pull --wait` → official OpenAI SDK: 4 vectors × 384 dims; query "How does work get divided between computers?" ranks the coordinator sentence first (0.451) and the unrelated Sulaymaniyah sentence last (−0.018); float format ✅ · `shanidar.model` live (`local/gemma3:4b` after a fallback) |

Open (user decision): community embeddings are not counted against the free daily limit (only chats are) — needs a quota rule.

## Gateway 5/5 — Anthropic-style /v1/messages (2026-12-07) ✅

`POST /v1/messages` lets tools built for Claude's API format use Shanidar. It's an **adapter over the same gateway**: the request (system, text, images, `tool_use`/`tool_result` blocks, tools + `tool_choice`, `max_tokens`, `stop_sequences`, temperature/top_p, plus Shanidar's `fallback*` fields) is translated to chat-completions form and run in-process through the existing handler — so routing (local/community/provider), fallback, tools and quotas all apply — then the answer is translated back: JSON (`content` blocks, `stop_reason` end_turn/max_tokens/tool_use, `usage`) or a **live** stream with Anthropic's event sequence (`message_start`, `content_block_start/delta/stop` incl. `input_json_delta` for tool use, `message_delta`, `message_stop`). Errors use Anthropic's `{type: "error", error: {type, message}}`. `anthropic/<model>` without a fallback goes **natively** to Anthropic with the user's key (`x-api-key`, `anthropic-version`/`anthropic-beta` forwarded). Auth now also accepts `x-api-key` (what the Anthropic SDK sends).

Behaviour change: image content sent to `local/`/`community/` models now returns 400 instead of being silently dropped (the model would have answered without seeing it) — applies to `/v1/chat/completions` too.

| Check | Result |
| --- | --- |
| `pytest` | **103 passed** (adds 8: request translation incl. system/tools/tool_result order, response translation incl. tool_use, local via `x-api-key` non-stream (Kurdish text, max_tokens → num_predict), stream event order, tool-use stream with `input_json_delta`, Anthropic error shapes + 401, images to local refused, native passthrough with the user's own key + beta header) |
| Live, **official Anthropic Python SDK**, `local/llama3.1:8b` | non-stream 1.1 s ("Sulaymaniyah is known for its beautiful lakes, mountains, and traditional Kurdish culture."), stream first text 0.65 s, tool use `get_weather({'city': 'Erbil'})` → `tool_result` → "The weather in Erbil is currently 33 degrees Celsius with a sunny sky." |

Not done: `/v1/messages/count_tokens`, extended thinking blocks (dropped from assistant history), images on local models (needs vision models + Ollama image support).

## Follow-ups: embeddings free limit + /v1/messages/count_tokens (2026-12-07) ✅

**Embeddings free limit** (the user hasn't decided the rule — configurable, reversible default): `SHANIDAR_FREE_EMBEDS`, default **500 community embedding requests per rolling 24 h**, admin exempt; `local/` and own-key provider requests are free and not counted. Separate from the chat limit; `GET /me` now returns `free_embeds {used_24h, limit}` next to `free_chats`. Over the limit → 429 `rate_limit_exceeded`.

**`POST /v1/messages/count_tokens`** (Anthropic format): `anthropic/<m>` → Anthropic's own exact count with the user's key. Otherwise a **flagged estimate** (`shanidar.estimate: true`) — this Ollama (0.40.21) has no tokenizer endpoint — or `?exact=true` for local/community: the prompt runs through the real model for 1 output token and the measured prompt size is returned. The estimate is script-aware and was calibrated live on llama3.1:8b: English 51 vs 51 exact; Sorani first came out 43 % low (Kurdish letters split into ~1.1 characters per token), recalibrated to −9 %.

| Check | Result |
| --- | --- |
| `pytest` | **108 passed** (adds 2 quota tests + 3 count_tokens tests). Note: a test I wrote first hung the suite (second fake worker gave up while the scheduler correctly preferred the first idle one) — test fixed, no product bug |
| Live | Anthropic SDK `messages.count_tokens` works; estimate vs exact: English +0 %, Sorani −43 % → −9 % after recalibration; `GET /me` shows `free_embeds` |

## Follow-up: images on vision-capable local/community models (2026-12-07) ✅

Workers now report per-model capabilities from Ollama `/api/show` (`caps.model_caps`, e.g. `gemma3:4b: [completion, vision]`, `llama3.1:8b: [completion, tools]`), cached per model digest. The gateway converts OpenAI `image_url` parts (and Anthropic image blocks, via the adapter) into Ollama's `message.images`; a request with images gets `needs_vision`, so only a PC whose copy of the model reports `vision` (and takes chat jobs) can run it. Text-only models still return 400 ("… can't see images"). **Only inline base64 `data:` images are accepted** — the coordinator never fetches image links (no SSRF); ~11 MB of images per request max.

Also: a batch/plugin program that exits 0 **without writing a result** is now a non-retryable error ("plugin scripts must call output(...)") — it would fail the same on every PC, so it fails once instead of burning 3 attempts (reported by the web session's agent test).

| Check | Result |
| --- | --- |
| `pytest` | **125 passed** (adds 6 vision tests: text-only refuses, links refused, only vision-capable PC takes it + Ollama message format, Anthropic image block reaches Ollama, oversized images rejected, capabilities read once per digest; 1 test: no-result is not retryable) |
| Live, `gemma3:4b` (already installed — nothing downloaded) | generated image (left half red, right half blue): **OpenAI SDK** "The left half of the image is red, and the right half is blue." · **Anthropic SDK** same answer · `llama3.1:8b` with an image → 400 "can't see images" |

UI note: `GET /workers` caps now include `model_caps` — usable for "sees images" / "can use tools" badges in the model picker.
