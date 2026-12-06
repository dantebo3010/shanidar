"""Worker agent: registers this machine, keeps a heartbeat, pulls jobs and runs them.

First run:  uv run python -m shanidar.worker.agent --name laptop --api-key <your key>
Later runs: uv run python -m shanidar.worker.agent        (token is remembered in the worker home dir)
Pause:      uv run shanidar worker pause   (stops taking new jobs; batch jobs checkpoint and go back to the queue)
Auto-pause: add --auto-pause to yield whenever the owner uses keyboard/mouse or another program uses the GPU
"""
import argparse
import json
import os
import subprocess
import threading
import time
import traceback
from pathlib import Path

import httpx

from shanidar import config
from shanidar.worker import idle, probe
from shanidar.worker.runners import RUNNERS, Released, warm_up

HOME = Path(os.environ.get("SHANIDAR_WORKER_HOME", Path.home() / ".shanidar" / "worker"))


def paused_flag(home: Path = HOME) -> Path:
    return home / "paused"


class JobContext:
    def __init__(self, worker: "Worker", job: dict):
        self.w, self.job_id, self.worker_id, self.attempt = worker, job["id"], worker.id, job["attempts"]
        self.workdir = worker.home / "jobs" / str(job["id"])
        self.workdir.mkdir(parents=True, exist_ok=True)

    def log(self, text: str) -> None:
        print(f"   [{self.job_id}] {text}")
        try:
            self.w.http.post(f"/worker/jobs/{self.job_id}/log", json={"text": text}, timeout=10)
        except Exception:
            pass

    def stream(self, delta: str) -> None:
        """Live partial output (chat tokens) so the user sees the answer being written."""
        try:
            self.w.http.post(f"/worker/jobs/{self.job_id}/stream",
                             json={"attempt": self.attempt, "delta": delta}, timeout=10)
        except Exception:
            pass

    def should_stop(self) -> bool:
        return self.w.paused or self.job_id in self.w.lost_jobs

    def upload_checkpoint(self, data: bytes) -> None:
        r = self.w.http.put(f"/worker/jobs/{self.job_id}/checkpoint", content=data,
                            headers={"Content-Type": "application/octet-stream"}, timeout=120)
        r.raise_for_status()

    def download_checkpoint(self) -> bytes | None:
        r = self.w.http.get(f"/worker/jobs/{self.job_id}/checkpoint", timeout=120)
        return r.content if r.status_code == 200 else None


class Worker:
    def __init__(self, url: str, home: Path, name: str | None, api_key: str | None,
                 use_gpu: bool | None, job_types: list[str] | None, auto_pause: bool):
        self.url, self.home = url.rstrip("/"), home.resolve()  # docker bind mounts need absolute paths
        self.use_gpu, self.job_types, self.auto_pause = use_gpu, job_types, auto_pause
        self.http = httpx.Client(base_url=self.url, timeout=httpx.Timeout(70, connect=5))
        self.stop = threading.Event()
        self.current_job: int | None = None
        self.lost_jobs: set[int] = set()
        self.auto_reason: str | None = None
        self.home.mkdir(parents=True, exist_ok=True)
        cfg_path = self.home / "worker.json"
        cfg = json.loads(cfg_path.read_text()) if cfg_path.exists() else {}
        if cfg.get("url") != self.url:
            cfg = {}  # different coordinator: register again
        # Owner's choices persist across restarts unless overridden on the command line.
        if use_gpu is None:
            self.use_gpu = cfg.get("use_gpu", True)
        if job_types is None:
            self.job_types = cfg.get("job_types")
        if not cfg.get("token"):
            if not (name and api_key):
                raise SystemExit("First run needs --name and --api-key (or SHANIDAR_API_KEY) to register.")
            r = self.http.post("/workers/register", json={"name": name, "caps": self.caps()},
                               headers={"Authorization": f"Bearer {api_key}"})
            r.raise_for_status()
            cfg = {"url": self.url, **r.json()}
            print(f"registered as worker {cfg['worker_id']} (trusted={cfg['trusted']})")
        cfg.update(use_gpu=self.use_gpu, job_types=self.job_types)
        cfg_path.write_text(json.dumps(cfg, indent=2))
        self.id, self.token = cfg["worker_id"], cfg["token"]
        self.http.headers["Authorization"] = f"Bearer {self.token}"

    def caps(self) -> dict:
        return probe.capabilities(self.use_gpu, self.job_types)

    @property
    def paused(self) -> bool:
        return paused_flag(self.home).exists() or self.auto_reason is not None

    def watch_owner(self) -> None:
        while not self.stop.is_set():
            reason = idle.owner_busy(running_job=self.current_job is not None)
            if reason != self.auto_reason:
                print(f"[owner] {'pausing: ' + reason if reason else 'owner idle again: resuming'}")
                self.auto_reason = reason
            self.stop.wait(2)

    def heartbeat_loop(self) -> None:
        """Renews job leases. If this stops (crash, unplugged, PC off) the coordinator requeues the job."""
        last_caps = 0.0
        while not self.stop.is_set():
            try:
                body = {"paused": self.paused}
                if time.monotonic() - last_caps > 60:  # refresh capabilities (e.g. new Ollama model) once a minute
                    body["caps"], last_caps = self.caps(), time.monotonic()
                r = self.http.post("/worker/heartbeat", json=body, timeout=10)
                r.raise_for_status()
                job = self.current_job
                if job is not None and job not in r.json()["jobs"]:
                    print(f"[heartbeat] lease on job {job} lost (reassigned) — stopping it")
                    self.lost_jobs.add(job)
            except Exception as e:
                print(f"[heartbeat] {e}")
            self.stop.wait(config.HEARTBEAT_S)

    def run_job(self, job: dict) -> None:
        jid = job["id"]
        print(f"-> job {jid} ({job['type']}, attempt {job['attempts']})")
        ctx = JobContext(self, job)
        self.current_job = jid
        try:
            result = RUNNERS[job["type"]](job["spec"], ctx)
        except Released as e:
            if jid not in self.lost_jobs:
                self.http.post(f"/worker/jobs/{jid}/release", json={"error": str(e)})
                print(f"   job {jid} released back to the queue ({e})")
            return
        except Exception as e:
            print(f"   job {jid} failed: {e}")
            self.http.post(f"/worker/jobs/{jid}/fail", json={"error": f"{type(e).__name__}: {e}"})
            return
        finally:
            self.current_job = None
        r = self.http.post(f"/worker/jobs/{jid}/complete", json={"result": result})
        if r.status_code == 409:
            print(f"   job {jid}: coordinator says lease was lost, result discarded")
        else:
            r.raise_for_status()
            print(f"   job {jid} done, credit: {r.json().get('credit')}")

    def cleanup_orphans(self) -> None:
        """Containers from a previous crashed run of this worker are no longer supervised (their lease
        is gone and their checkpoints aren't uploaded): remove them."""
        try:
            r = subprocess.run(["docker", "ps", "-aq", "--filter", f"name=shanidar-job-.*-w{self.id}$"],
                               capture_output=True, text=True, timeout=15)
            ids = r.stdout.split()
            if ids:
                subprocess.run(["docker", "rm", "-f", *ids], capture_output=True, timeout=60)
                print(f"removed {len(ids)} orphaned job container(s)")
        except Exception:
            pass

    def run(self) -> None:
        self.cleanup_orphans()
        threading.Thread(target=self.heartbeat_loop, daemon=True).start()
        if self.auto_pause:
            threading.Thread(target=self.watch_owner, daemon=True).start()
        if config.DEFAULT_CHAT_MODEL in self.caps()["models"]:
            print(f"loading {config.DEFAULT_CHAT_MODEL} into memory…")
            warm_up(config.DEFAULT_CHAT_MODEL)
        print(f"worker {self.id} polling {self.url} — Ctrl+C to stop")
        while not self.stop.is_set():
            if self.paused:
                time.sleep(2)
                continue
            try:
                r = self.http.post("/worker/lease", params={"wait": config.LONG_POLL_S})
                if r.status_code == 204:
                    continue
                r.raise_for_status()
                self.run_job(r.json())
            except httpx.HTTPError as e:
                print(f"[lease] coordinator unreachable: {e}; retrying in 3s")
                time.sleep(3)
            except Exception:
                traceback.print_exc()
                time.sleep(3)


def main() -> None:
    p = argparse.ArgumentParser(description="shanidar worker agent")
    p.add_argument("--url", default=config.SHANIDAR_URL)
    p.add_argument("--home", type=Path, default=HOME, help="separate dir per worker if running several on one PC")
    p.add_argument("--name")
    p.add_argument("--api-key", default=os.environ.get("SHANIDAR_API_KEY"))
    p.add_argument("--no-gpu", action="store_true", help="advertise as CPU-only")
    p.add_argument("--types", help="comma-separated job types to accept, e.g. echo,batch")
    p.add_argument("--auto-pause", action="store_true", help="yield to the owner automatically")
    a = p.parse_args()
    w = Worker(a.url, a.home, a.name, a.api_key, False if a.no_gpu else None,
               a.types.split(",") if a.types else None, a.auto_pause)
    try:
        w.run()
    except KeyboardInterrupt:
        w.stop.set()
        print("stopped")


if __name__ == "__main__":
    main()
