"""External AI providers (bring your own key) and model-name routing.

Every provider here speaks the OpenAI chat-completions format at `base_url`, so one proxy serves all.
Users' keys are encrypted with a server secret (data/secret.key) and only ever used by the coordinator.
"""
import ipaddress
import socket
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from cryptography.fernet import Fernet

from shanidar.coordinator.db import now

PROVIDERS = {
    "openai":     {"name": "OpenAI",          "base_url": "https://api.openai.com/v1"},
    "anthropic":  {"name": "Anthropic",       "base_url": "https://api.anthropic.com/v1"},  # OpenAI-compatible endpoint
    "google":     {"name": "Google Gemini",   "base_url": "https://generativelanguage.googleapis.com/v1beta/openai"},
    "openrouter": {"name": "OpenRouter",      "base_url": "https://openrouter.ai/api/v1"},
    "mistral":    {"name": "Mistral",         "base_url": "https://api.mistral.ai/v1"},
    "groq":       {"name": "Groq",            "base_url": "https://api.groq.com/openai/v1"},
    "deepseek":   {"name": "DeepSeek",        "base_url": "https://api.deepseek.com/v1"},
    "xai":        {"name": "xAI",             "base_url": "https://api.x.ai/v1"},
    "together":   {"name": "Together AI",     "base_url": "https://api.together.xyz/v1"},
    "custom":     {"name": "Custom (any OpenAI-compatible URL)", "base_url": None},
}
LOCAL, COMMUNITY = "local", "community"


@dataclass
class Route:
    kind: str          # local | community | provider
    model: str         # model name as the backend knows it
    provider: str | None = None


def route(model_id: str) -> Route:
    """'local/gemma3:4b' -> your own PC; 'openai/gpt-4o-mini' -> OpenAI with your key;
    'community/x' or a bare name -> community workers. Ollama names may contain '/', so only a
    known prefix is treated as a route."""
    prefix, _, rest = model_id.partition("/")
    if rest and prefix == LOCAL:
        return Route(LOCAL, rest)
    if rest and prefix == COMMUNITY:
        return Route(COMMUNITY, rest)
    if rest and prefix in PROVIDERS:
        return Route("provider", rest, prefix)
    return Route(COMMUNITY, model_id)


# ---------- encryption ----------
class KeyBox:
    def __init__(self, data_dir: Path):
        p = data_dir / "secret.key"
        if not p.exists():
            p.write_bytes(Fernet.generate_key())
        self.f = Fernet(p.read_bytes())

    def seal(self, secret: str) -> bytes:
        return self.f.encrypt(secret.encode())

    def open(self, blob: bytes) -> str:
        return self.f.decrypt(blob).decode()


def check_custom_url(url: str, allow_private: bool) -> str:
    """Custom endpoints: https only, and no private/loopback addresses unless the caller is the admin
    (stops the coordinator being used to probe its own network)."""
    u = urlparse(url)
    if u.scheme not in ("https", "http") or not u.hostname:
        raise ValueError("base_url must be an http(s) URL")
    if allow_private:
        return url.rstrip("/")
    if u.scheme != "https":
        raise ValueError("custom endpoints must use https")
    try:
        for info in socket.getaddrinfo(u.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                raise ValueError("custom endpoint resolves to a private address")
    except socket.gaierror:
        raise ValueError("custom endpoint host not found")
    return url.rstrip("/")


def save_key(conn, box: KeyBox, user_id: int, provider: str, key: str, base_url: str | None, status: str) -> None:
    conn.execute(
        "INSERT INTO provider_keys(user_id, provider, base_url, key_enc, last4, status, created_at)"
        " VALUES (?,?,?,?,?,?,?) ON CONFLICT(user_id, provider) DO UPDATE SET"
        " base_url = excluded.base_url, key_enc = excluded.key_enc, last4 = excluded.last4,"
        " status = excluded.status, created_at = excluded.created_at",
        (user_id, provider, base_url, box.seal(key), key[-4:], status, now()),
    )


def list_keys(conn, user_id: int) -> list[dict]:
    return [
        {"provider": r["provider"], "name": PROVIDERS.get(r["provider"], {}).get("name", r["provider"]),
         "base_url": r["base_url"], "key": f"…{r['last4']}", "status": r["status"], "created_at": r["created_at"]}
        for r in conn.execute("SELECT * FROM provider_keys WHERE user_id = ? ORDER BY provider", (user_id,))
    ]


def get_credentials(conn, box: KeyBox, user_id: int, provider: str) -> tuple[str, str] | None:
    """(base_url, api_key) for a user's connected provider, or None."""
    r = conn.execute("SELECT * FROM provider_keys WHERE user_id = ? AND provider = ?", (user_id, provider)).fetchone()
    if r is None:
        return None
    base = r["base_url"] if provider == "custom" else PROVIDERS[provider]["base_url"]
    return base, box.open(r["key_enc"])


def auth_headers(provider: str, key: str) -> dict:
    h = {"Authorization": f"Bearer {key}"}
    if provider == "anthropic":  # Anthropic's native endpoints (e.g. /models) want these instead
        h.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    return h
