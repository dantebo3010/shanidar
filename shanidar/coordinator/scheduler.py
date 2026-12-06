"""Placement rules. Pure functions over plain dicts so they are easy to test and reason about.

Step 1 (hard filter): can this worker technically and safely run this job at all?
Step 2 (rank): among feasible idle workers, who should get it first?
"""


def feasible(job: dict, worker: dict) -> tuple[bool, str]:
    caps = worker.get("caps") or {}
    req = job.get("requirements") or {}

    if worker.get("state") != "online":
        return False, f"worker is {worker.get('state')}"
    if job["type"] not in caps.get("job_types", []):
        return False, f"worker does not run '{job['type']}' jobs"
    if req.get("owner_only") is not None and req["owner_only"] != worker.get("owner_user_id"):
        return False, "local model: runs only on the requester's own machines"
    # Anyone may run their own private work on their own machine, even if the platform doesn't trust it.
    own_machine = job.get("user_id") is not None and job.get("user_id") == worker.get("owner_user_id")
    if job.get("classification") == "private" and not (worker.get("trusted") or own_machine):
        return False, "private job needs a trusted worker"
    if req.get("trusted_only") and not worker.get("trusted"):
        return False, "verification re-runs need a trusted worker"
    if req.get("exclude_worker") == worker.get("id"):
        return False, "a worker cannot verify its own result"
    if req.get("needs_gpu") and not caps.get("gpu_name"):
        return False, "needs a GPU"
    if caps.get("vram_gb", 0) < req.get("min_vram_gb", 0):
        return False, "not enough VRAM"
    if caps.get("ram_gb", 0) < req.get("min_ram_gb", 0):
        return False, "not enough RAM"
    if caps.get("cpu_cores", 0) < req.get("min_cpus", 0):
        return False, "not enough CPU cores"
    model = req.get("model")
    if model and model not in caps.get("models", []):
        return False, f"model {model} not available"
    image = req.get("image")
    if image and image not in caps.get("images", []):
        return False, f"image {image} not available"
    return True, "ok"


def uses_gpu(job: dict) -> bool:
    req = job.get("requirements") or {}
    return bool(req.get("needs_gpu") or req.get("model"))


HARDWARE_FIT_BONUS = 30  # worth a 0.3 reliability gap: right kind of machine beats a slightly more reliable one


def score(job: dict, worker: dict) -> float:
    """Higher is better. GPU jobs prefer GPU machines (more VRAM first); CPU-only jobs prefer machines
    *without* a GPU, so GPUs stay free for work that needs them. Then reliability. Latency/region come later."""
    caps = worker.get("caps") or {}
    vram = caps.get("vram_gb", 0)
    has_gpu = bool(caps.get("gpu_name"))
    fit = has_gpu == uses_gpu(job)
    return (HARDWARE_FIT_BONUS if fit else 0) + worker.get("reliability", 1.0) * 100 + (vram if uses_gpu(job) else 0)


def pick(job: dict, workers: list[dict]) -> dict | None:
    """Best feasible worker for a job, or None."""
    ok = [w for w in workers if feasible(job, w)[0]]
    return max(ok, key=lambda w: (score(job, w), -w["id"]), default=None)


def should_take(job: dict, me: dict, idle_workers: list[dict], waited_s: float, prefer_window_s: float) -> bool:
    """Pull model: worker `me` is asking for work. Take this job if I'm feasible and either I'm the
    best idle candidate, or the job has already waited long enough that anyone feasible may take it."""
    if not feasible(job, me)[0]:
        return False
    if waited_s >= prefer_window_s:
        return True
    candidates = [w for w in idle_workers if w["id"] != me["id"]] + [me]
    best = pick(job, candidates)
    return best is not None and best["id"] == me["id"]
