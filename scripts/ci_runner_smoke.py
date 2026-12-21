"""End-to-end check of Shanidar's model runner on a real machine (used by CI on an Apple Silicon Mac).

Downloads the pinned llama.cpp build for this OS (sha256-checked), pulls the tiny smollm2:135m model (sha256-checked),
starts it and asks one question, on the CPU (hosted runners may not expose a GPU). With --gpu it then also tries the
GPU backend, and only reports what happened (a CPU fallback is fine there). Exit code 0 = the CPU path works.

    uv run python scripts/ci_runner_smoke.py [--gpu]
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("SHANIDAR_RUNNER_HOME", tempfile.mkdtemp(prefix="shanidar-runner-"))

from shanidar.runner import chat, engine, gpu, store  # noqa: E402

MODEL = "smollm2:135m"


def ask(e: engine.Engine, label: str) -> None:
    t = time.monotonic()
    url = e.ensure(MODEL)
    load = time.monotonic() - t
    res = chat.stream_chat(url, MODEL, {"messages": [{"role": "user", "content": "Name one colour of the sky."}],
                                        "options": {"num_predict": 24, "temperature": 0}}, lambda s: None)
    answer = res["message"]["content"].strip()
    st = e.status()
    print(f"[{label}] backend={st['backend']} ctx={st['ctx']} load={load:.1f}s tokens/s={res.get('tokens_per_s')} "
          f"answer={answer[:80]!r}" + (f" note={st['note']}" if st.get("note") else ""))
    if not answer:
        raise SystemExit(f"[{label}] the model answered nothing")
    e.stop()


def main() -> None:
    print(f"host={store.host_key()} gpu={gpu.detect()} backend={store.pick_backend()} home={store.HOME}")
    exe = store.server_binary()          # pinned build for this PC, checksum-verified, unpacked
    print(f"llama-server: {exe}")
    store.pull(MODEL)
    os.environ["SHANIDAR_RUNNER_CPU"] = "1"
    ask(engine.Engine(idle_s=0), "cpu")
    if "--gpu" in sys.argv:
        os.environ.pop("SHANIDAR_RUNNER_CPU")
        try:
            ask(engine.Engine(idle_s=0), "gpu")
        except Exception as ex:   # informational: hosted runners often have no usable GPU
            print(f"[gpu] not available here: {ex}")
    print("OK")


if __name__ == "__main__":
    main()
