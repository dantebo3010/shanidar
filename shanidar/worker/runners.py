"""Job runners. Each takes (spec, ctx) and returns a JSON-able result dict, or raises.

ctx is a JobContext: ctx.log(text), ctx.should_stop() (owner paused / lease lost),
ctx.upload_checkpoint(bytes), ctx.download_checkpoint() -> bytes | None, ctx.workdir (Path).
"""
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import httpx

from shanidar.worker.probe import OLLAMA_URL

# Keep the model loaded in VRAM between jobs: a cold load from disk can take minutes, a warm reply ~1s.
KEEP_ALIVE = "30m"

# Images this worker's owner allows to run. A coordinator cannot make a worker run anything else.
ALLOWED_IMAGES = [i for i in os.environ.get("SHANIDAR_ALLOWED_IMAGES", "shanidar/py-numpy:1").split(",") if i]


class Released(Exception):
    """Job handed back to the queue (owner needs the PC, or the lease was lost) after checkpointing."""


def warm_up(model: str) -> None:
    """Load a model into VRAM ahead of the first job (an empty generate request only loads it)."""
    try:
        httpx.post(f"{OLLAMA_URL}/api/generate", json={"model": model, "keep_alive": KEEP_ALIVE},
                   timeout=httpx.Timeout(600, connect=5))
    except Exception as e:
        print(f"[warm-up] {model}: {e}")


def run_echo(spec: dict, ctx) -> dict:
    """Test job. `sleep` lets us kill a worker mid-job to demonstrate requeue."""
    secs = int(float(spec.get("sleep", 0)))
    for i in range(secs):
        if ctx.should_stop():
            raise Released("stopped")
        ctx.log(f"echo working {i + 1}/{secs}s")
        time.sleep(1)
    return {"echo": spec.get("message", ""), "slept": secs}


def run_chat(spec: dict, ctx) -> dict:
    """Streams tokens from Ollama and forwards them to the coordinator in small batches (~150 ms)."""
    ctx.log(f"ollama chat model={spec['model']}")
    text, pending, last_flush, final = [], [], time.monotonic(), {}
    with httpx.stream(
        "POST", f"{OLLAMA_URL}/api/chat",
        json={"model": spec["model"], "messages": spec["messages"], "stream": True, "keep_alive": KEEP_ALIVE,
              **({"options": spec["options"]} if spec.get("options") else {})},
        timeout=httpx.Timeout(600, connect=5),
    ) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line:
                continue
            d = json.loads(line)
            if d.get("error"):
                raise RuntimeError(d["error"])
            piece = d.get("message", {}).get("content", "")
            if piece:
                text.append(piece)
                pending.append(piece)
            if pending and (d.get("done") or time.monotonic() - last_flush > 0.15):
                ctx.stream("".join(pending))
                pending, last_flush = [], time.monotonic()
            if d.get("done"):
                final = d
    ctx.log(f"done: {final.get('eval_count', 0)} tokens in {final.get('total_duration', 0) / 1e9:.1f}s")
    return {
        "model": final.get("model", spec["model"]),
        "message": {"role": "assistant", "content": "".join(text)},
        "eval_count": final.get("eval_count", 0),
        "prompt_eval_count": final.get("prompt_eval_count", 0),
        "total_duration_s": final.get("total_duration", 0) / 1e9,
    }


def sandbox_args(name: str, spec: dict, ckpt: Path, out: Path) -> list[str]:
    """docker run flags. Untrusted job code gets: no network, read-only root, no Linux capabilities,
    no privilege escalation, a non-root user, CPU/memory/process limits, and only its own two folders."""
    args = [
        "docker", "run", "--rm", "--init", "--name", name,  # --init: stop signals reach the job promptly
        "--network", "none",
        "--read-only", "--tmpfs", "/tmp:size=256m",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--pids-limit", "256",
        "--cpus", str(spec.get("cpus", 2)),
        "--memory", f"{int(spec.get('memory_mb', 1024))}m",
        "--user", "10001:10001",
        "-v", f"{ckpt}:/ckpt", "-v", f"{out}:/out",
    ]
    if spec.get("gpu"):
        args += ["--gpus", "all"]
    return args + [spec["image"], *spec.get("command", [])]


def run_batch(spec: dict, ctx) -> dict:
    image = spec["image"]
    if image not in ALLOWED_IMAGES:
        raise PermissionError(f"image {image} is not on this worker's allowlist")
    ckpt, out = ctx.workdir / "ckpt", ctx.workdir / "out"
    for d in (ckpt, out):
        d.mkdir(parents=True, exist_ok=True)
        for f in d.iterdir():
            f.unlink()
    ckpt_file = ckpt / "state.npz"
    prior = ctx.download_checkpoint()
    if prior:
        ckpt_file.write_bytes(prior)
        ctx.log(f"downloaded checkpoint ({len(prior)} bytes) — resuming")

    name = f"shanidar-job-{ctx.job_id}-w{ctx.worker_id}"
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)  # leftover from a crashed run
    proc = subprocess.Popen(sandbox_args(name, spec, ckpt, out), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    threading.Thread(target=lambda: [ctx.log(line.rstrip()) for line in proc.stdout], daemon=True).start()

    started, last_mtime, stopped = time.monotonic(), 0.0, False

    def sync_checkpoint():
        nonlocal last_mtime
        if ckpt_file.exists() and ckpt_file.stat().st_mtime > last_mtime:
            last_mtime = ckpt_file.stat().st_mtime
            ctx.upload_checkpoint(ckpt_file.read_bytes())

    while proc.poll() is None:
        time.sleep(1)
        sync_checkpoint()
        if ctx.should_stop() and not stopped:
            stopped = True
            ctx.log("owner needs this PC (or lease lost): stopping container, keeping last checkpoint")
            subprocess.run(["docker", "stop", "-t", "5", name], capture_output=True)
    sync_checkpoint()
    elapsed = time.monotonic() - started
    result_file = out / "result.json"
    finished = proc.returncode == 0 and result_file.exists()
    if stopped and not finished:  # if it finished anyway before the stop landed, submit the result
        raise Released("stopped by owner")
    if proc.returncode != 0:
        raise RuntimeError(f"container exited with code {proc.returncode}")
    if not result_file.exists():
        raise RuntimeError("job finished without writing /out/result.json")
    result = json.loads(result_file.read_text(encoding="utf-8"))
    # PLACEHOLDER normalisation: wall seconds x CPU limit. A real benchmark-based factor comes later.
    result["normalized_seconds"] = round(elapsed * float(spec.get("cpus", 2)), 2)
    result["wall_seconds"] = round(elapsed, 2)
    return result


RUNNERS = {"echo": run_echo, "chat": run_chat, "batch": run_batch}
