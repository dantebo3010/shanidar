"""Local model commands (no coordinator, no API key): pull, run, list, rm, serve.

  shanidar pull gemma3:4b        download a pinned model into ~/.shanidar/models (checked against its sha256)
  shanidar run gemma3:4b         chat with it in the terminal, on this PC only
  shanidar list | shanidar rm gemma3:4b
  shanidar serve [--port 11435]  an OpenAI-compatible API on this PC (http://127.0.0.1:11435/v1)
"""
import json
import sys
import time

import httpx

from shanidar.runner import catalog, engine, store


def _bar(prefix: str):
    last = [0.0]

    def show(done, total):
        if time.monotonic() - last[0] > 0.5 or done >= total:
            last[0] = time.monotonic()
            pct = 100 * done / total if total else 100
            sys.stdout.write(f"\r{prefix} {done / 2**30:5.2f} / {total / 2**30:.2f} GB  {pct:5.1f}%")
            sys.stdout.flush()
    return show


def pull(model: str) -> str:
    name = catalog.canonical(model)
    spec = catalog.MODELS.get(name)
    if spec is None:
        return f"'{model}' is not in the catalogue. Available: {', '.join(sorted(catalog.MODELS))}"
    exe = store.server_binary(progress=_bar(f"llama.cpp {catalog.LLAMA_TAG}"))
    print()
    m = store.pull(name, progress=_bar(name))
    print()
    return (f"{name} is ready ({m['size'] / 2**30:.2f} GB, licence: {m['license']}, from {m['repo']}). "
            f"Engine: {exe.parent.name}. Try: shanidar run {name}")


def list_models() -> str:
    rows = store.list_models()
    if not rows:
        return "No models yet. Download one: shanidar pull gemma3:4b   (catalogue: " + ", ".join(sorted(catalog.MODELS)) + ")"
    return "\n".join(f"{m['name']:<20} {m['size'] / 2**30:6.2f} GB  {', '.join(m['caps']):<22} {m['license']}"
                     for m in rows)


def rm(model: str) -> str:
    e = engine.engine()
    if e.model == catalog.canonical(model):
        e.stop()
    return f"removed {model}" if store.remove(model) else f"{model} is not downloaded"


def run(model: str, inp=None, out=None, retry_gpu: bool = False) -> None:
    """Interactive chat on this PC. /clear forgets the conversation, /exit quits."""
    inp, out = inp or sys.stdin, out or sys.stdout
    name = catalog.canonical(model)
    if not store.installed(name):
        out.write(f"{name} is not downloaded yet: shanidar pull {name}\n")
        return
    if retry_gpu:
        engine.forget_gpu_failure(name)
    e = engine.engine()
    out.write(f"loading {name}…\n")
    out.flush()
    e.ensure(name)
    st = e.status()
    if st.get("note"):
        out.write(f"note: {st['note']}\n")
    where = {"cpu": "the CPU", None: "this PC"}.get(st.get("backend"), f"the GPU ({st.get('backend')})")
    out.write(f"{name} on {where}, context {e.ctx} tokens. /clear forgets, /exit quits.\n")
    messages = []
    while True:
        out.write("\n› ")
        out.flush()
        line = inp.readline()
        if not line or line.strip() in ("/exit", "/quit"):
            break
        line = line.strip()
        if not line:
            continue
        if line == "/clear":
            messages = []
            out.write("cleared\n")
            continue
        messages.append({"role": "user", "content": line})
        reply = []
        with e.use(name) as url, httpx.stream("POST", f"{url}/v1/chat/completions", timeout=httpx.Timeout(300, connect=5),
                                              json={"model": name, "messages": messages, "stream": True}) as r:
            for raw in r.iter_lines():
                if not raw.startswith("data:") or raw.strip() == "data: [DONE]":
                    continue
                for ch in json.loads(raw[5:]).get("choices") or []:
                    piece = (ch.get("delta") or {}).get("content") or ""
                    reply.append(piece)
                    out.write(piece)
                    out.flush()
        out.write("\n")
        messages.append({"role": "assistant", "content": "".join(reply)})
    e.stop()


def serve(port: int = 11435) -> None:
    import uvicorn
    from shanidar.runner.serve import app
    print(f"Shanidar runner: OpenAI-compatible API at http://127.0.0.1:{port}/v1 (this PC only). Ctrl+C stops.")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
