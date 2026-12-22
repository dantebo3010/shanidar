"""Settings, read from environment variables so the same code runs on the laptop, the Xeon, or a worker."""
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("SHANIDAR_DATA", Path(__file__).resolve().parent.parent / "data"))
DB_PATH = Path(os.environ.get("SHANIDAR_DB", DATA_DIR / "shanidar.db"))

# Coordinator URL as seen by workers and the CLI. Over Tailscale this becomes http://<host>:8000
SHANIDAR_URL = os.environ.get("SHANIDAR_URL", "http://127.0.0.1:8000")

LEASE_TTL_S = float(os.environ.get("SHANIDAR_LEASE_TTL", "15"))   # job is requeued if not renewed in time
HEARTBEAT_S = float(os.environ.get("SHANIDAR_HEARTBEAT", "5"))
LONG_POLL_S = float(os.environ.get("SHANIDAR_LONG_POLL", "20"))
MAX_ATTEMPTS = int(os.environ.get("SHANIDAR_MAX_ATTEMPTS", "3"))
# A better-ranked idle worker gets first chance at a job; after this many seconds any feasible worker may take it.
PREFER_WINDOW_S = float(os.environ.get("SHANIDAR_PREFER_WINDOW", "3"))

# Share of volunteers' deterministic jobs re-run on a trusted worker before credits are released.
VERIFY_RATE = float(os.environ.get("SHANIDAR_VERIFY_RATE", "0.25"))
# After this many verified passes (and no failures) a volunteer's unchecked held credits are released.
TRUST_AFTER_PASSES = int(os.environ.get("SHANIDAR_TRUST_AFTER", "5"))

# Free tier: chat jobs per user per rolling 24 h (admin exempt). Placeholder, not final pricing.
FREE_CHATS_PER_DAY = int(os.environ.get("SHANIDAR_FREE_CHATS", "50"))
# Free tier: community embedding requests per user per rolling 24 h (admin exempt; local/ and own-key provider
# requests are free). Placeholder default until the user decides; change with the env var.
# Community embeddings are free (user decision 2026-12-09). Set a number to add a daily limit later; 0/unset = none.
FREE_EMBEDS_PER_DAY = int(os.environ.get("SHANIDAR_FREE_EMBEDS", "0") or 0)
# Anyone who can reach the coordinator (i.e. your tailnet) may create an account.
OPEN_SIGNUP = os.environ.get("SHANIDAR_OPEN_SIGNUP", "1") == "1"

# Who may use OTHER volunteers' computers: accounts the host marked as one of these. "everyone" switches the rule off.
# (coordinator/access.py)
_FOR = {w.strip().rstrip("s") for w in os.environ.get("SHANIDAR_VOLUNTEERS_FOR", "students,researchers").lower().split(",")}
VOLUNTEERS_FOR: frozenset[str] | None = None if "everyone" in _FOR else frozenset(_FOR & {"student", "researcher"})

DEFAULT_CHAT_MODEL =os.environ.get("SHANIDAR_CHAT_MODEL", "gemma3:4b")

# PLACEHOLDER reward rates (credits per work unit). NOT final economics — see CLAUDE.md §3.
# Versioned so every ledger row records which rate produced it.
RATE_VERSION = "v0-placeholder"
RATES = {
    "v0-placeholder": {
        "chat_token": 0.0001,   # per generated token
        "embed_token": 0.00001,  # per embedded input token (much cheaper to compute than generation)
        "batch_second": 0.001,  # per benchmark-normalised second
        "echo": 0.0,
    }
}
