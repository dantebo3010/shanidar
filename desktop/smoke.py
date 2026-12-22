"""End-to-end check of the packaged desktop app, on any system: python desktop/smoke.py <the app's program> [--chat] [--outside]

It opens the real app with its own empty folder, in "Use AI on this PC" mode, and checks that the window loads, the gateway
answers on 127.0.0.1 only, a second launch ends itself, and that nothing is left after the app is killed.
--chat also downloads smollm2:135m (145 MB) and asks it something, so the model engine is running when the app is killed.
--outside also adds a model from Hugging Face, which runs only inside the system's sandbox. If this system's sandbox can't be
used, the app must say so instead of running it.
Needs psutil and httpx."""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import psutil

OUTSIDE = "hf.co/bartowski/SmolLM2-135M-Instruct-GGUF:Q4_K_M"


def until(what: str, check, seconds: float = 60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if got := check():
                return got
        except (OSError, ValueError, httpx.HTTPError, psutil.Error):
            pass
        time.sleep(0.25)
    raise SystemExit(f"FAILED: {what} (waited {seconds:.0f} s)")


def show_logs(home: Path) -> None:
    for name in ("app.log", "helper.log"):
        if (home / name).exists():
            print(f"--- {name}\n" + (home / name).read_text(encoding="utf-8", errors="replace")[-3000:])


def main(app: Path, chat: bool, outside: bool, home: Path) -> None:
    (home / "settings.json").write_text('{"mode": "local"}', encoding="utf-8")
    env = {**os.environ, "SHANIDAR_DESKTOP_HOME": str(home)}
    began = time.monotonic()
    p = psutil.Popen([str(app)], env=env)
    until("the settings window loaded", lambda: "settings page ready" in (home / "app.log").read_text(encoding="utf-8"))
    port = until("the gateway started", lambda: json.loads((home / "settings.json").read_text(encoding="utf-8")).get("port"))
    url = f"http://127.0.0.1:{port}"
    until("the gateway answers", lambda: httpx.get(url + "/health").json()["ok"])
    print(f"ok: window and gateway up after {time.monotonic() - began:.1f} s")

    helper = next(c for c in p.children(recursive=True) if "shanidar-helper" in c.name())
    heard = {c.laddr.ip for c in helper.net_connections("tcp") if c.status == psutil.CONN_LISTEN}
    assert heard == {"127.0.0.1"}, f"the helper listens on {heard}"
    key = (home / "gateway" / "admin.key").read_text(encoding="utf-8").strip()
    assert not any(key in " ".join(x.cmdline()) for x in [p, *p.children(recursive=True)]), "the key is on a command line"
    print("ok: listens on 127.0.0.1 only, and the key is on no command line")

    second = subprocess.Popen([str(app)], env=env)
    until("a second launch ends itself", lambda: second.poll() is not None, 20)
    assert p.is_running() and sum("shanidar-helper" in c.name() for c in p.children(recursive=True)) == 1
    print("ok: a second launch ends itself and starts nothing")

    api = httpx.Client(base_url=url, headers={"Authorization": f"Bearer {key}"}, timeout=180)
    pc = until("this PC joined its own gateway", lambda: next((w for w in api.get("/models/mine").json() if w["can_add"]), None))["worker_id"]

    def ask(model: str) -> None:
        until(f"{model} is offered", lambda: any(m["id"] == f"local/{model}" for m in api.get("/v1/models").json()["data"]), 30)
        t = time.monotonic()
        r = api.post("/v1/chat/completions", json={"model": f"local/{model}", "max_tokens": 24,
                                                   "messages": [{"role": "user", "content": "Name one colour."}]})
        assert r.status_code == 200, r.text[:500]
        text = r.json()["choices"][0]["message"]["content"]
        assert text.strip(), "an empty answer"
        print(f"ok: {model} answered in {time.monotonic() - t:.1f} s: {text.strip()[:60]!r}")

    def pull(body: dict) -> None:
        r = api.post("/models/pull", json={"worker_ids": [pc], **body})
        assert r.status_code == 200, r.text[:500]
        job = r.json()["pulls"][0]["job_id"]
        done = until("the download finished", lambda: (j := api.get(f"/jobs/{job}").json())["state"] in ("succeeded", "failed") and j, 300)
        assert done["state"] == "succeeded", done["error"]

    if outside:
        job = api.post("/models/lookup", json={"model": OUTSIDE, "worker_id": pc}).json()["job_id"]
        found = until("the lookup finished", lambda: (x := api.get(f"/models/lookup/{job}").json())["state"] in ("succeeded", "failed") and x, 90)
        assert found["state"] == "succeeded", found["error"]
        found = found["result"]
        if found["problem"]:
            print(f"note: outside models can't run here, and the app says so: {found['problem']}")
        else:
            pull({"model": found["name"], "lookup_id": found["lookup_id"]})
            ask(found["name"])
    if chat:
        pull({"model": "smollm2:135m"})
        ask("smollm2:135m")

    everything = [p, *p.children(recursive=True)]
    names = sorted({x.name() for x in everything})
    if chat:
        assert any("llama-server" in n for n in names), f"no model engine among {names}"
    t = time.monotonic()
    p.kill()
    until("everything stopped after the app was killed", lambda: not [x for x in everything if x.is_running() and x.status() != psutil.STATUS_ZOMBIE], 20)
    print(f"ok: killed, and all {len(everything)} processes were gone after {time.monotonic() - t:.1f} s ({', '.join(names)})")


if __name__ == "__main__":
    flags = set(sys.argv[2:])
    with tempfile.TemporaryDirectory(prefix="shanidar-smoke-", ignore_cleanup_errors=True) as d:
        try:
            main(Path(sys.argv[1]).resolve(), "--chat" in flags, "--outside" in flags, Path(d))
        except BaseException:
            show_logs(Path(d))
            raise
