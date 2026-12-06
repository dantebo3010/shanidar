"""Detect what this machine can contribute. Only hardware facts are reported — no user activity."""
import os
import subprocess

import httpx
import psutil

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")


def gpu() -> dict:
    try:
        import pynvml
        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        name = pynvml.nvmlDeviceGetName(h)
        name = name.decode() if isinstance(name, bytes) else name
        vram = pynvml.nvmlDeviceGetMemoryInfo(h).total / 2**30
        pynvml.nvmlShutdown()
        return {"gpu_name": name, "vram_gb": round(vram, 1)}
    except Exception:
        return {"gpu_name": None, "vram_gb": 0}


def ollama_models() -> list[str] | None:
    """Locally stored models, or None if Ollama isn't running. Ollama ':cloud' models are excluded:
    they forward prompts to a third-party service, which a worker must never do silently."""
    try:
        r = httpx.get(f"{OLLAMA_URL}/api/tags", timeout=3)
        r.raise_for_status()
        return sorted(m["name"] for m in r.json().get("models", []) if not m["name"].endswith(":cloud")
                      and m.get("size", 1) > 0)
    except Exception:
        return None


def docker_images(allowed: list[str]) -> list[str] | None:
    """Allowlisted images present locally, or None if Docker isn't running."""
    try:
        r = subprocess.run(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"],
                           capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            return None
        local = set(r.stdout.split())
        return [i for i in allowed if i in local]
    except Exception:
        return None


def capabilities(use_gpu: bool = True, job_types: list[str] | None = None) -> dict:
    caps = {
        "cpu_cores": psutil.cpu_count(logical=False) or 1,
        "ram_gb": round(psutil.virtual_memory().total / 2**30, 1),
        **(gpu() if use_gpu else {"gpu_name": None, "vram_gb": 0}),
        "models": [],
        "job_types": ["echo"],
    }
    models = ollama_models()
    if models is not None:
        caps["models"] = models
        caps["job_types"].append("chat")
    from shanidar.worker.runners import ALLOWED_IMAGES
    images = docker_images(ALLOWED_IMAGES)
    if images:
        caps["images"] = images
        caps["job_types"].append("batch")
    if job_types is not None:
        caps["job_types"] = [t for t in caps["job_types"] if t in job_types]
    return caps
