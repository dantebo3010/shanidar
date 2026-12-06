"""`shanidar` command-line client.

API key comes from --key, then $SHANIDAR_API_KEY, then data/admin.key (when run on the coordinator machine).
Examples:
  shanidar chat "Explain what a GPU does in one sentence"            (default community model)
  shanidar chat --model local/gemma3:4b "hi"                         (your own PC, free)
  shanidar connect openai  then  shanidar chat --model openai/gpt-4o-mini "hi"
  shanidar models | shanidar connections | shanidar usage
  shanidar submit-echo --sleep 30 hello
  shanidar submit-train --epochs 10 --epoch-seconds 2
  shanidar jobs | shanidar job 3 | shanidar workers | shanidar balance
  shanidar add-user alice
  shanidar worker pause | shanidar worker resume
"""
import argparse
import json
import os
import sys

import httpx

from shanidar import config


def _key(a) -> str:
    if a.key:
        return a.key
    if os.environ.get("SHANIDAR_API_KEY"):
        return os.environ["SHANIDAR_API_KEY"]
    p = config.DATA_DIR / "admin.key"
    if p.exists():
        return p.read_text().strip()
    sys.exit("No API key: pass --key or set SHANIDAR_API_KEY")


def _print(x) -> None:
    print(json.dumps(x, indent=2, default=str))


def main() -> None:
    p = argparse.ArgumentParser(prog="shanidar")
    p.add_argument("--url", default=config.SHANIDAR_URL)
    p.add_argument("--key")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("chat", help="chat with any model: local/<m> (your PC), community/<m>, <provider>/<m>")
    c.add_argument("prompt"); c.add_argument("--model")
    sub.add_parser("models", help="every model you can use right now")
    cn = sub.add_parser("connect", help="add your own API key for a provider (openai, anthropic, google, ...)")
    cn.add_argument("provider"); cn.add_argument("--base-url", help="only for provider 'custom'")
    sub.add_parser("connections")
    dc = sub.add_parser("disconnect"); dc.add_argument("provider")
    sub.add_parser("usage", help="your recent gateway requests")
    e = sub.add_parser("submit-echo"); e.add_argument("message"); e.add_argument("--sleep", type=float, default=0)
    sub.add_parser("jobs")
    j = sub.add_parser("job"); j.add_argument("id", type=int)
    sub.add_parser("workers")
    sub.add_parser("balance")
    u = sub.add_parser("add-user"); u.add_argument("name")
    sub.add_parser("set-password", help="set a password for your account so you can log in on the web page")
    tr = sub.add_parser("submit-train", help="sandboxed demo training job with per-epoch checkpoints")
    tr.add_argument("--epochs", type=int, default=10); tr.add_argument("--epoch-seconds", type=float, default=0)
    tr.add_argument("--lr", type=float, default=0.02); tr.add_argument("--cpus", type=float, default=2)
    tr.add_argument("--private", action="store_true")
    w = sub.add_parser("worker"); w.add_argument("action", choices=["pause", "resume", "status"])
    w.add_argument("--home", help="worker home dir, if not the default")
    a = p.parse_args()

    if a.cmd == "worker":  # local only: the owner controls their own machine
        from shanidar.worker.agent import paused_flag
        from pathlib import Path
        flag = paused_flag(Path(a.home)) if a.home else paused_flag()
        if a.action == "pause":
            flag.parent.mkdir(parents=True, exist_ok=True); flag.touch()
        elif a.action == "resume":
            flag.unlink(missing_ok=True)
        print("paused" if flag.exists() else "active")
        return

    http = httpx.Client(base_url=a.url, headers={"Authorization": f"Bearer {_key(a)}"}, timeout=30)

    def call(method, path, **kw):
        r = http.request(method, path, **kw)
        if r.status_code >= 400:
            sys.exit(f"{r.status_code}: {r.text}")
        return r.json()

    if a.cmd == "chat":
        # Every model goes through the OpenAI-compatible gateway: local/…, community/…, or <provider>/…
        body = {"model": a.model or config.DEFAULT_CHAT_MODEL, "stream": True,
                "messages": [{"role": "user", "content": a.prompt}]}
        info, usage = None, None
        with http.stream("POST", "/v1/chat/completions", json=body, timeout=None) as r:
            if r.status_code >= 400:
                r.read()
                sys.exit(f"{r.status_code}: {r.json().get('error', {}).get('message', r.text)}")
            route = r.headers.get("X-Shanidar-Route", "")
            for line in r.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                chunk = json.loads(data)
                if chunk.get("error"):
                    sys.exit(f"\nerror: {chunk['error'].get('message')}")
                piece = (chunk.get("choices") or [{}])[0].get("delta", {}).get("content")
                if piece:
                    print(piece, end="", flush=True)
                info, usage = chunk.get("shanidar", info), chunk.get("usage", usage)
        print()
        where = f"{info['route']}, worker {info['worker_id']}" if info else route
        tokens = f", {usage['completion_tokens']} tokens" if usage else ""
        print(f"[{body['model']} via {where}{tokens}]", file=sys.stderr)
    elif a.cmd == "models":
        for m in call("GET", "/v1/models")["data"]:
            print(m["id"])
    elif a.cmd == "connect":
        import getpass
        key = getpass.getpass(f"{a.provider} API key (input hidden): ").strip()
        _print(call("PUT", f"/connections/{a.provider}", json={"api_key": key, "base_url": a.base_url}))
    elif a.cmd == "connections":
        for c in call("GET", "/connections"):
            print(f"{c['provider']:<12} {c['status']:<11} key {c['key']}  {c['base_url'] or ''}")
    elif a.cmd == "disconnect":
        _print(call("DELETE", f"/connections/{a.provider}"))
    elif a.cmd == "usage":
        for u in call("GET", "/usage"):
            print(f"{u['route']:<10} {u['provider'] or '':<11} {u['model']:<30} "
                  f"in={u['prompt_tokens']} out={u['completion_tokens']} status={u['status']}")
    elif a.cmd == "submit-echo":
        _print(call("POST", "/jobs", json={"type": "echo", "spec": {"message": a.message, "sleep": a.sleep}}))
    elif a.cmd == "submit-train":
        cmd = ["python", "/app/train.py", "--epochs", str(a.epochs), "--epoch-seconds", str(a.epoch_seconds),
               "--lr", str(a.lr)]
        _print(call("POST", "/jobs", json={
            "type": "batch", "classification": "private" if a.private else "public",
            "spec": {"image": "shanidar/py-numpy:1", "command": cmd, "cpus": a.cpus, "memory_mb": 512}}))
    elif a.cmd == "jobs":
        for j in call("GET", "/jobs"):
            print(f"{j['id']:>4}  {j['type']:<5} {j['state']:<10} attempts={j['attempts']} worker={j['worker_id']}")
    elif a.cmd == "job":
        _print(call("GET", f"/jobs/{a.id}"))
    elif a.cmd == "workers":
        for w in call("GET", "/workers"):
            c = w["caps"]
            print(f"{w['id']:>3} {w['name']:<14} {w['state']:<8} trusted={bool(w['trusted'])} busy={w['busy']} "
                  f"rel={w['reliability']:.2f} gpu={c.get('gpu_name')} vram={c.get('vram_gb')} types={c.get('job_types')}")
    elif a.cmd == "balance":
        _print(call("GET", "/ledger"))
    elif a.cmd == "add-user":
        _print(call("POST", "/users", json={"name": a.name}))
    elif a.cmd == "set-password":
        import getpass
        pw = getpass.getpass("New password (8+ characters): ")
        if pw != getpass.getpass("Repeat: "):
            sys.exit("passwords differ")
        _print(call("POST", "/me/password", json={"password": pw}))


if __name__ == "__main__":
    main()
