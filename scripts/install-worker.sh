#!/usr/bin/env bash
# Join this Linux or macOS PC to a Shanidar coordinator as a volunteer worker.
#
#   bash install-worker.sh --url https://<coordinator> --code ABCD-EFGH-JKMN [--name my-pc]
#
# What it does (and doesn't):
#   * checks for uv (Python manager), Ollama (AI models) and Docker (sandboxed jobs) and tells you what is
#     missing - it never installs system software for you and never uses sudo;
#   * installs Shanidar into its own folder (default ~/.local/share/shanidar), nothing system-wide;
#   * joins this PC with your one-time code (as an untrusted volunteer) and writes a limits file you can edit;
#   * does NOT start anything at login; it creates start-worker.sh for you to run.
set -euo pipefail

URL="" CODE="" NAME="$(hostname -s 2>/dev/null || hostname)"
SOURCE=""   # default: <url>/install/shanidar.zip, the exact code the coordinator runs
INSTALL_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/shanidar"
API_KEY="${SHANIDAR_API_KEY:-}"
WHOME="$HOME/.shanidar/worker"   # this PC's worker settings
while [ $# -gt 0 ]; do
  case "$1" in
    --url) URL="$2"; shift 2 ;;
    --code) CODE="$2"; shift 2 ;;
    --name) NAME="$2"; shift 2 ;;
    --source) SOURCE="$2"; shift 2 ;;
    --install-dir) INSTALL_DIR="$2"; shift 2 ;;
    --api-key) API_KEY="$2"; shift 2 ;;
    --worker-home) WHOME="$2"; shift 2 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
[ -n "$URL" ] && [ -n "$CODE" ] || { echo "usage: $0 --url URL --code CODE [--name NAME]" >&2; exit 2; }

say() { printf '%s\n' "$*"; }
have() { command -v "$1" >/dev/null 2>&1; }
say "Shanidar volunteer setup for '$NAME' -> $URL"

# 1. Requirements -----------------------------------------------------------------------------------------
if ! have uv; then
  say "uv (the Python installer we use) is not installed. Install it, open a new terminal, and run this again:"
  say "    curl -LsSf https://astral.sh/uv/install.sh | sh        (or: brew install uv)"
  exit 1
fi
if curl -fsS -m 3 http://127.0.0.1:11434/api/version >/dev/null 2>&1; then
  say "  Ollama: running (this PC can answer AI chat/embedding jobs)"
elif have ollama; then
  say "  Ollama: installed but not running - start it (ollama serve) to offer AI jobs"
else
  say "  Ollama: not installed - optional; without it this PC only takes non-AI jobs. https://ollama.com"
fi
if have docker && docker version --format '{{.Server.Version}}' >/dev/null 2>&1; then
  say "  Docker: running (this PC can take sandboxed batch jobs)"
else
  say "  Docker: not running or no permission - optional; without it this PC takes no batch jobs."
fi
if ! curl -fsS -m 10 "${URL%/}/health" >/dev/null; then
  say "Cannot reach $URL. Check the address (and Tailscale, if your group uses it)."; exit 1
fi
say "  Coordinator: reachable"

# 2. Install into its own folder --------------------------------------------------------------------------
if [ -f "$WHOME/worker.json" ]; then
  say "This PC already has worker settings in $WHOME. Run 'shanidar worker leave' first, or pass --worker-home DIR."
  exit 1
fi
[ -n "$SOURCE" ] || SOURCE="${URL%/}/install/shanidar.zip"
VENV="$INSTALL_DIR/venv"; PY="$VENV/bin/python"
mkdir -p "$INSTALL_DIR"
say "Installing Shanidar into $INSTALL_DIR (uv may download its own Python 3.12 into its cache)..."
uv venv "$VENV" --python 3.12 --quiet
uv pip install --python "$PY" --quiet "$SOURCE"

# 3. Owner limits (first, so the very first capabilities sent already respect them), then join --------------
"$PY" - "$WHOME" <<'EOF' >/dev/null
import sys, psutil
from pathlib import Path
from shanidar.worker.limits import write_default
write_default(Path(sys.argv[1]), psutil.cpu_count(logical=False) or 1, psutil.virtual_memory().total / 2**30)
EOF
JOIN=(-m shanidar.worker.agent --url "$URL" --join "$CODE" --name "$NAME" --home "$WHOME" --register-only)
[ -n "$API_KEY" ] && JOIN+=(--api-key "$API_KEY")
"$PY" "${JOIN[@]}" || { say "Joining failed (see above). Ask for a new code if yours expired."; exit 1; }

# 4. Start script -----------------------------------------------------------------------------------------
START="$INSTALL_DIR/start-worker.sh"
printf '#!/usr/bin/env bash\nexec "%s" -m shanidar.worker.agent --url "%s" --home "%s" --auto-pause\n' "$PY" "$URL" "$WHOME" > "$START"
chmod +x "$START"

say ""
say "Done. This PC has joined as a volunteer."
say "  Start sharing:   $START        (Ctrl+C stops it)"
say "  Your limits:     $WHOME/limits.json  (CPUs, RAM, GPU on/off, hours - edits apply within seconds)"
say "  Status / pause:  $VENV/bin/shanidar worker status --home \"$WHOME\"   (also: pause, resume)"
say "  Leave for good:  $VENV/bin/shanidar worker leave --home \"$WHOME\"    (deregisters this PC and deletes its local data)"
say "  What runs here and what we can see: ${URL%/}/install/guide.md"
