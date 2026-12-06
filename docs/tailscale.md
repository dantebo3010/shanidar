# Connecting machines with Tailscale

Tailscale puts every machine (this laptop, the gaming PC, later the Xeon and old PCs, even a friend's PC abroad) on one private network. Workers reach the coordinator without an ISP router, port forwarding or anything exposed to the public internet.

## 1. Coordinator machine (this laptop for now)

1. Sign in once: run `tailscale up` (or click the Tailscale tray icon → Log in) and finish in the browser.
2. Keep the coordinator bound to localhost and let Tailscale publish it **only to your tailnet**, with HTTPS:
   ```powershell
   .venv\Scripts\python.exe -m uvicorn shanidar.coordinator.app:app --host 127.0.0.1 --port 8000
   tailscale serve --bg 8000
   tailscale serve status        # shows https://<machine>.<tailnet>.ts.net
   ```
   `serve` is tailnet-only. Never use `tailscale funnel` here — that would publish it to the whole internet.

## 2. Each worker machine

1. Install Tailscale and sign in to the **same** tailnet (`winget install --id Tailscale.Tailscale -e`, then `tailscale up`).
2. Copy the project (or `git clone` it later), then `uv sync`.
3. Register once against the coordinator URL from step 1:
   ```powershell
   $env:SHANIDAR_URL = "https://<machine>.<tailnet>.ts.net"
   uv run python -m shanidar.worker.agent --name gaming-pc --api-key <key>
   ```
   - Your own machines: use the admin key → registered as **trusted**.
   - Someone else's machine: create them a user (`uv run shanidar add-user alice`) and give them *their* key → registered as an **untrusted volunteer** (no private jobs, credits held until verification).
4. Optional: `--auto-pause` to yield automatically when the owner uses keyboard/mouse or another program uses the GPU.

## 3. Lock the tailnet down (do this before any non-owned machine joins)

Admin console → Access controls. This policy lets volunteer workers reach **only** the coordinator — not each other and not your personal devices. Your own (admin) devices keep full access.

```jsonc
{
  "tagOwners": {
    "tag:coordinator": ["autogroup:admin"],
    "tag:worker":      ["autogroup:admin"]
  },
  "grants": [
    // your own untagged devices: full access, as today
    { "src": ["autogroup:admin"], "dst": ["*"], "ip": ["*"] },
    // workers may only talk to the coordinator's HTTPS endpoint
    { "src": ["tag:worker"], "dst": ["tag:coordinator"], "ip": ["tcp:443"] }
  ]
}
```

Then tag machines: coordinator `tailscale up --advertise-tags=tag:coordinator`, workers `tailscale up --advertise-tags=tag:worker` (or tag them in the admin console).

Tailscale only protects the *network path*. Job access is still controlled by the platform's own worker tokens, the private-job → trusted-worker rule, and the Docker sandbox.
