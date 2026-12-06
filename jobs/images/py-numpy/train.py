"""Demo batch job: train a small 2-layer neural network (numpy) on a deterministic synthetic
classification task, checkpointing every epoch so another worker can resume after a failure.

Contract with the worker (same for every batch image):
  /ckpt  read-write: latest checkpoint; present on start if this is a resumed attempt
  /out   read-write: write result.json here when finished
  no network, read-only root filesystem, non-root user
"""
import argparse
import json
import os
import time

import numpy as np

CKPT, OUT = "/ckpt/state.npz", "/out/result.json"


def data(seed: int, n: int = 4000, d: int = 20, k: int = 4):
    rng = np.random.default_rng(seed)
    centers = rng.normal(0, 0.35, (k, d))
    y = rng.integers(0, k, n)
    x = centers[y] + rng.normal(0, 1.0, (n, d))
    split = int(n * 0.8)
    return x[:split], y[:split], x[split:], y[split:], k


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--epochs", type=int, default=10)
    p.add_argument("--epoch-seconds", type=float, default=0, help="extra sleep per epoch so demos can interrupt")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--hidden", type=int, default=64)
    p.add_argument("--lr", type=float, default=0.1)
    a = p.parse_args()

    xtr, ytr, xte, yte, k = data(a.seed)
    rng = np.random.default_rng(a.seed + 1)
    params = {"w1": rng.normal(0, 0.1, (xtr.shape[1], a.hidden)), "b1": np.zeros(a.hidden),
              "w2": rng.normal(0, 0.1, (a.hidden, k)), "b2": np.zeros(k)}
    start, history, resumed_from = 0, [], None
    if os.path.exists(CKPT):
        z = np.load(CKPT)
        params = {n: z[n] for n in params}
        start = int(z["epoch"])
        history = json.loads(str(z["history"]))
        resumed_from = start
        print(f"resuming from checkpoint after epoch {start}", flush=True)

    def forward(x):
        h = np.maximum(0, x @ params["w1"] + params["b1"])
        logits = h @ params["w2"] + params["b2"]
        e = np.exp(logits - logits.max(1, keepdims=True))
        return h, e / e.sum(1, keepdims=True)

    for epoch in range(start, a.epochs):
        order = np.random.default_rng(a.seed + epoch).permutation(len(xtr))
        for i in range(0, len(order), 64):
            b = order[i:i + 64]
            x, y = xtr[b], ytr[b]
            h, prob = forward(x)
            g = prob.copy(); g[np.arange(len(y)), y] -= 1; g /= len(y)
            gh = (g @ params["w2"].T) * (h > 0)
            params["w2"] -= a.lr * h.T @ g;  params["b2"] -= a.lr * g.sum(0)
            params["w1"] -= a.lr * x.T @ gh; params["b1"] -= a.lr * gh.sum(0)
        acc = float((forward(xte)[1].argmax(1) == yte).mean())
        history.append({"epoch": epoch + 1, "test_acc": round(acc, 4)})
        time.sleep(a.epoch_seconds)
        tmp = "/ckpt/state.tmp.npz"
        np.savez(tmp, epoch=epoch + 1, history=json.dumps(history), **params)
        os.replace(tmp, CKPT)  # atomic: a worker never uploads a half-written checkpoint
        print(f"epoch {epoch + 1}/{a.epochs} test_acc={acc:.4f} (checkpoint saved)", flush=True)

    with open(OUT, "w") as f:
        json.dump({"epochs": a.epochs, "final_test_acc": history[-1]["test_acc"], "history": history,
                   "resumed_from_epoch": resumed_from}, f)
    print("done", flush=True)


if __name__ == "__main__":
    main()
