from shanidar.coordinator.scheduler import feasible, pick, should_take


def worker(id, trusted=True, state="online", reliability=1.0, **caps):
    base = {"job_types": ["echo", "chat"], "models": ["gemma3:4b"], "vram_gb": 8, "ram_gb": 16, "gpu_name": "RTX"}
    base.update(caps)
    return {"id": id, "trusted": trusted, "state": state, "reliability": reliability, "caps": base}


def job(type="chat", classification="public", **req):
    return {"id": 1, "type": type, "classification": classification, "requirements": req}


def test_private_jobs_only_go_to_trusted_workers():
    assert not feasible(job(classification="private"), worker(1, trusted=False))[0]
    assert feasible(job(classification="private"), worker(1, trusted=True))[0]


def test_private_job_may_run_on_requesters_own_untrusted_machine():
    mine = {**worker(1, trusted=False), "owner_user_id": 7}
    theirs = {**worker(2, trusted=False), "owner_user_id": 8}
    j = {**job(classification="private"), "user_id": 7}
    assert feasible(j, mine)[0] and not feasible(j, theirs)[0]


def test_untagged_model_name_means_latest():
    assert feasible(job(model="all-minilm"), worker(1, models=["all-minilm:latest"]))[0]
    assert feasible(job(model="all-minilm:latest"), worker(1, models=["all-minilm"]))[0]
    assert not feasible(job(model="all-minilm:v2"), worker(1, models=["all-minilm:latest"]))[0]
    assert feasible(job(model="huihui_ai/qwen3:8b"), worker(1, models=["huihui_ai/qwen3:8b"]))[0]


def test_hard_requirements():
    assert not feasible(job(model="llama3.1:8b"), worker(1))[0]
    assert not feasible(job(min_vram_gb=16), worker(1))[0]
    assert not feasible(job(needs_gpu=True), worker(1, gpu_name=None, vram_gb=0))[0]
    assert not feasible(job(type="chat"), worker(1, job_types=["echo"]))[0]
    assert not feasible(job(), worker(1, state="paused"))[0]
    assert feasible(job(model="gemma3:4b"), worker(1))[0]


def test_pick_prefers_reliable_then_bigger_gpu_for_gpu_jobs():
    a, b, c = worker(1, reliability=0.5), worker(2, vram_gb=16), worker(3)
    assert pick(job(model="gemma3:4b"), [a, b, c])["id"] == 2
    assert pick(job(type="batch"), [a, b, c]) is None


def test_cpu_jobs_go_to_cpu_workers_keeping_gpus_free():
    gpu = worker(1, job_types=["batch"], images=["img"], docker_gpu=True)
    cpu = worker(2, job_types=["batch"], images=["img"], gpu_name=None, vram_gb=0)
    assert pick(job(type="batch", image="img"), [gpu, cpu])["id"] == 2
    assert pick(job(type="batch", image="img", needs_gpu=True), [gpu, cpu])["id"] == 1
    # a CPU box that recently dropped out once still beats occupying the GPU machine
    cpu["reliability"], gpu["reliability"] = 0.8, 0.9
    assert pick(job(type="batch", image="img"), [gpu, cpu])["id"] == 2
    # but a very unreliable CPU box loses to the GPU machine
    cpu["reliability"] = 0.4
    assert pick(job(type="batch", image="img"), [gpu, cpu])["id"] == 1


def test_image_must_be_present_on_worker():
    assert not feasible(job(type="batch", image="other"), worker(1, job_types=["batch"], images=["img"]))[0]


def test_should_take_defers_to_better_idle_worker_until_window_passes():
    weak, strong = worker(1, reliability=0.5), worker(2)
    assert not should_take(job(), weak, [strong], waited_s=0, prefer_window_s=3)
    assert should_take(job(), weak, [strong], waited_s=5, prefer_window_s=3)
    assert should_take(job(), strong, [weak], waited_s=0, prefer_window_s=3)
