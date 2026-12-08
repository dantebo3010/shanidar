"""Static bearer tokens: users have API keys, workers have worker tokens. Only hashes are stored."""
import hashlib
import secrets

from fastapi import Header, HTTPException, Request

from shanidar.coordinator.db import now, row


def new_token(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(24)}"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_user(conn, name: str, is_admin: bool = False, password: str | None = None) -> tuple[dict, str]:
    key = new_token("ck")
    cur = conn.execute(
        "INSERT INTO users(name, api_key_hash, is_admin, created_at, password_hash) VALUES (?,?,?,?,?)",
        (name, hash_token(key), int(is_admin), now(), hash_password(password) if password else None),
    )
    user = row(conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone())
    return user, key


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${h.hex()}"


def check_password(password: str, stored: str | None) -> bool:
    if not stored or not stored.startswith("scrypt$"):
        return False
    _, salt, want = stored.split("$")
    got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return secrets.compare_digest(got.hex(), want)


def issue_key(conn, user_id: int, label: str) -> str:
    """A new login key for a user (each browser/device gets its own; old ones keep working)."""
    key = new_token("ck")
    conn.execute("INSERT INTO api_keys(user_id, key_hash, label, created_at) VALUES (?,?,?,?)",
                 (user_id, hash_token(key), label, now()))
    return key


def _bearer(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "missing bearer token")
    return authorization.removeprefix("Bearer ").strip()


def current_user(request: Request, authorization: str | None = Header(None),
                 x_api_key: str | None = Header(None)) -> dict:
    # Bearer for OpenAI-style clients; x-api-key for Anthropic-style clients (their SDK sends that header)
    token = x_api_key.strip() if x_api_key and not authorization else _bearer(authorization)
    h = hash_token(token)
    u = request.app.state.db.conn.execute(
        "SELECT * FROM users WHERE api_key_hash = ?"
        " OR id = (SELECT user_id FROM api_keys WHERE key_hash = ?)", (h, h)
    ).fetchone()
    if u is None:
        raise HTTPException(401, "invalid API key")
    return row(u)


def current_worker(request: Request, authorization: str | None = Header(None)) -> dict:
    token = _bearer(authorization)
    w = request.app.state.db.conn.execute(
        "SELECT * FROM workers WHERE token_hash = ?", (hash_token(token),)
    ).fetchone()
    if w is None:
        raise HTTPException(401, "invalid worker token")
    return row(w)
