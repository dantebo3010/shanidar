"""Community plugins: things people build once and run many times, kept private or shared with everyone.

Two kinds:
  * prompt  - a reusable AI instruction (system prompt). Running it starts a chat job with the user's input.
  * script  - a small Python program. Running it starts a sandboxed batch job (no network, read-only,
              CPU/RAM limits, non-root) on a worker; the script reads INPUT and calls output({...}).

Sharing and safety:
  * visibility 'private' = only the owner sees and runs it (research code, personal tools).
  * visibility 'public'  = listed in the directory for everyone, but ONLY versions an admin approved.
    Every new version of a public plugin goes back to review; others keep getting the last approved one.
  * Runs default to classification 'private' (trusted workers only), because a plugin's input may be
    private data. The user can opt in to community (volunteer) compute per run.
  * Every version stores the sha256 of its code, so what was reviewed is exactly what runs.
"""
import hashlib
import json
import re
import subprocess
from typing import Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from shanidar import config
from shanidar.coordinator import auth, gateway, jobs, providers
from shanidar.coordinator.db import now, tx

SCHEMA = """
CREATE TABLE IF NOT EXISTS plugins (
    id INTEGER PRIMARY KEY,
    slug TEXT UNIQUE NOT NULL,
    owner_user_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,                     -- prompt | script
    visibility TEXT NOT NULL,               -- private | public
    license TEXT NOT NULL DEFAULT 'MIT',
    forked_from INTEGER REFERENCES plugins(id),
    archived INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS plugin_versions (
    id INTEGER PRIMARY KEY,
    plugin_id INTEGER NOT NULL REFERENCES plugins(id),
    version INTEGER NOT NULL,
    body TEXT NOT NULL,                     -- prompt text or python source
    settings TEXT NOT NULL DEFAULT '{}',    -- json: model | cpus, memory_mb, gpu
    sha256 TEXT NOT NULL,
    changelog TEXT,
    review TEXT NOT NULL,                   -- none | pending | approved | rejected
    review_note TEXT,
    reviewed_by INTEGER REFERENCES users(id),
    created_at REAL NOT NULL,
    UNIQUE(plugin_id, version)
);
CREATE TABLE IF NOT EXISTS plugin_installs (
    user_id INTEGER NOT NULL REFERENCES users(id),
    plugin_id INTEGER NOT NULL REFERENCES plugins(id),
    created_at REAL NOT NULL,
    PRIMARY KEY (user_id, plugin_id)
);
CREATE TABLE IF NOT EXISTS plugin_runs (
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
    plugin_id INTEGER NOT NULL REFERENCES plugins(id),
    version INTEGER NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at REAL NOT NULL
);
"""

# The only image plugin scripts run in; workers must also have it on their own allowlist.
SCRIPT_IMAGE = "shanidar/py-numpy:1"
MAX_BODY = 20_000        # chars; the script travels on the docker command line (Windows limit ~32k)
MAX_INPUT = 8_000        # chars of JSON input per run
SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])$")

# Prepended to every script, so authors write just: result = ...; output(result)
PRELUDE = (
    "import json, sys\n"
    "INPUT = json.loads(sys.argv[1]) if len(sys.argv) > 1 else None\n"
    "def output(obj):\n"
    "    with open('/out/result.json', 'w', encoding='utf-8') as f:\n"
    "        json.dump(obj, f)\n"
    "# ---- plugin code ----\n"
)


# ---------- request bodies ----------

class Settings(BaseModel):
    model: str | None = Field(None, max_length=120)        # prompt: suggested model
    cpus: float = Field(1, gt=0, le=4)                     # script limits
    memory_mb: int = Field(512, ge=64, le=4096)
    gpu: bool = False


class NewPlugin(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    slug: str | None = None
    description: str = Field("", max_length=500)
    kind: Literal["prompt", "script"]
    visibility: Literal["private", "public"] = "private"
    license: str = Field("MIT", max_length=40)
    body: str = Field(min_length=1, max_length=MAX_BODY)
    settings: Settings = Settings()


class NewVersion(BaseModel):
    body: str = Field(min_length=1, max_length=MAX_BODY)
    settings: Settings | None = None
    changelog: str | None = Field(None, max_length=500)


class EditPlugin(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=60)
    description: str | None = Field(None, max_length=500)
    visibility: Literal["private", "public"] | None = None
    license: str | None = Field(None, max_length=40)


class Fork(BaseModel):
    slug: str | None = None
    name: str | None = Field(None, min_length=2, max_length=60)


class Review(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(None, max_length=500)


class RunPlugin(BaseModel):
    input: Any = None
    # private (default) = trusted workers only; community = volunteers may run it (and see the input)
    compute: Literal["private", "community"] = "private"
    model: str | None = Field(None, max_length=120)        # prompt plugins: override the suggested model


# ---------- helpers ----------

def init(conn) -> None:
    conn.executescript(SCHEMA)


def _conn(request: Request):
    state = request.app.state
    if not getattr(state, "plugins_ready", False):
        init(state.db.conn)
        state.plugins_ready = True
    return state.db.conn


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return s if len(s) >= 3 else (s + "-plugin")[:40]


def _check_slug(conn, slug: str) -> str:
    if not SLUG_RE.match(slug):
        raise HTTPException(422, "slug: 3-40 characters, lowercase letters, digits and dashes")
    if conn.execute("SELECT 1 FROM plugins WHERE slug = ?", (slug,)).fetchone():
        raise HTTPException(409, f"the name '{slug}' is taken; choose another slug")
    return slug


def worker_model(model: str | None) -> str | None:
    """Workers know bare Ollama names ('gemma3:4b'); accept the gateway's 'community/gemma3:4b' too.
    Plugin runs are jobs on Shanidar computers, so 'local/...' or provider models can't be used here."""
    if not model:
        return None
    if model.startswith("community/"):
        return model.removeprefix("community/")
    head = model.split("/", 1)[0]
    if "/" in model and (head == "local" or head in providers.PROVIDERS):
        raise HTTPException(422, f"'{model}' isn't a community model. Plugins run on Shanidar computers;"
                                 " pick a community model such as gemma3:4b")
    return model


def _clean_settings(kind: str, s: Settings) -> dict:
    if kind == "prompt":
        return {"model": worker_model(s.model)} if s.model else {}
    return {"cpus": s.cpus, "memory_mb": s.memory_mb, "gpu": s.gpu}


def _sha(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()


def _review_for_new_version(user: dict, visibility: str) -> str:
    if visibility != "public":
        return "none"
    return "approved" if user["is_admin"] else "pending"


def _get(conn, slug: str) -> dict:
    p = conn.execute("SELECT * FROM plugins WHERE slug = ?", (slug,)).fetchone()
    if p is None:
        raise HTTPException(404, "plugin not found")
    return dict(p)


def _version(conn, plugin_id: int, *, approved_only: bool) -> dict | None:
    q = "SELECT * FROM plugin_versions WHERE plugin_id = ?"
    if approved_only:
        q += " AND review = 'approved'"
    v = conn.execute(q + " ORDER BY version DESC LIMIT 1", (plugin_id,)).fetchone()
    if v is None:
        return None
    v = dict(v)
    v["settings"] = json.loads(v["settings"])
    return v


def _visible(conn, p: dict, user: dict) -> dict:
    """The version this user may see/run, or 404. Owners and admins see their latest; others the latest approved."""
    mine = p["owner_user_id"] == user["id"]
    if mine or user["is_admin"]:
        v = _version(conn, p["id"], approved_only=False)
    elif p["visibility"] == "public" and not p["archived"]:
        v = _version(conn, p["id"], approved_only=True)
    else:
        v = None
    if v is None:
        raise HTTPException(404, "plugin not found")
    return v


def _summary(conn, p: dict, user: dict) -> dict:
    owner = conn.execute("SELECT name FROM users WHERE id = ?", (p["owner_user_id"],)).fetchone()
    latest = _version(conn, p["id"], approved_only=False)
    approved = _version(conn, p["id"], approved_only=True)
    stats = conn.execute(
        "SELECT (SELECT COUNT(*) FROM plugin_installs WHERE plugin_id = :id) AS installs,"
        " (SELECT COUNT(*) FROM plugin_runs WHERE plugin_id = :id) AS runs,"
        " (SELECT COUNT(*) FROM plugin_installs WHERE plugin_id = :id AND user_id = :u) AS installed",
        {"id": p["id"], "u": user["id"]}).fetchone()
    fork = None
    if p["forked_from"]:
        f = conn.execute("SELECT slug FROM plugins WHERE id = ?", (p["forked_from"],)).fetchone()
        fork = f["slug"] if f else None
    out = {k: p[k] for k in ("slug", "name", "description", "kind", "visibility", "license", "created_at",
                             "updated_at")}
    out.update(owner=owner["name"] if owner else None, mine=p["owner_user_id"] == user["id"],
               archived=bool(p["archived"]), forked_from=fork, installs=stats["installs"], runs=stats["runs"],
               installed=bool(stats["installed"]), approved_version=approved["version"] if approved else None)
    if out["mine"] or user["is_admin"]:
        out.update(latest_version=latest["version"] if latest else None, review=latest["review"] if latest else None,
                   review_note=latest["review_note"] if latest else None)
    return out


def _add_version(conn, p: dict, user: dict, version: int, body: str, settings: dict, changelog: str | None) -> None:
    if p["kind"] == "script":
        check_script_size(body)
    conn.execute(
        "INSERT INTO plugin_versions(plugin_id, version, body, settings, sha256, changelog, review, reviewed_by,"
        " created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (p["id"], version, body, json.dumps(settings), _sha(body), changelog,
         _review_for_new_version(user, p["visibility"]), user["id"] if user["is_admin"] else None, now()))


MAX_CMDLINE = 28_000     # Windows CreateProcess limit is 32,767; leave room for the docker flags


def script_command(body: str, inp: Any) -> list[str]:
    data = json.dumps(inp)
    if len(data) > MAX_INPUT:
        raise HTTPException(413, f"input too large (max {MAX_INPUT} characters of JSON)")
    cmd = ["python", "-c", PRELUDE + body, data]
    # Quotes and backslashes get escaped on a Windows command line, so measure the escaped length.
    if len(subprocess.list2cmdline(cmd)) > MAX_CMDLINE:
        raise HTTPException(413, "code plus input are too large to send to a worker; shorten the input")
    return cmd


def check_script_size(body: str) -> None:
    if len(subprocess.list2cmdline(["python", "-c", PRELUDE + body])) > MAX_CMDLINE - 2_000:
        raise HTTPException(413, "script too large once escaped for the command line; shorten it")


# ---------- routes ----------

def register(app: FastAPI) -> None:
    r = APIRouter(prefix="/plugins", tags=["plugins"])
    user_dep = Depends(auth.current_user)
    conn_dep = Depends(_conn)

    @r.get("")
    def directory(q: str = "", mine: bool = False, installed: bool = False, kind: str | None = None,
                  user=user_dep, conn=conn_dep):
        """Public approved plugins plus the caller's own. Filters: q (text), mine, installed, kind."""
        sql = ("SELECT p.* FROM plugins p WHERE ((p.visibility = 'public' AND p.archived = 0 AND EXISTS"
               " (SELECT 1 FROM plugin_versions v WHERE v.plugin_id = p.id AND v.review = 'approved'))"
               " OR p.owner_user_id = :u)")
        args: dict = {"u": user["id"]}
        if mine:
            sql += " AND p.owner_user_id = :u"
        if installed:
            sql += " AND EXISTS (SELECT 1 FROM plugin_installs i WHERE i.plugin_id = p.id AND i.user_id = :u)"
        if kind in ("prompt", "script"):
            sql += " AND p.kind = :k"
            args["k"] = kind
        if q.strip():
            sql += " AND (p.name LIKE :q OR p.description LIKE :q OR p.slug LIKE :q)"
            args["q"] = f"%{q.strip()}%"
        sql += " ORDER BY p.updated_at DESC LIMIT 200"
        return [_summary(conn, dict(p), user) for p in conn.execute(sql, args)]

    @r.post("")
    def create(body: NewPlugin, user=user_dep, conn=conn_dep):
        slug = _check_slug(conn, body.slug or slugify(body.name))
        t = now()
        with tx(conn):
            cur = conn.execute(
                "INSERT INTO plugins(slug, owner_user_id, name, description, kind, visibility, license, created_at,"
                " updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (slug, user["id"], body.name, body.description, body.kind, body.visibility, body.license, t, t))
            p = dict(conn.execute("SELECT * FROM plugins WHERE id = ?", (cur.lastrowid,)).fetchone())
            _add_version(conn, p, user, 1, body.body, _clean_settings(body.kind, body.settings), "first version")
        return _summary(conn, p, user)

    @r.get("/review/queue")
    def review_queue(user=user_dep, conn=conn_dep):
        if not user["is_admin"]:
            raise HTTPException(403, "admins only")
        rows = conn.execute(
            "SELECT p.slug, p.name, p.kind, u.name AS owner, v.version, v.body, v.settings, v.sha256, v.changelog,"
            " v.created_at FROM plugin_versions v JOIN plugins p ON p.id = v.plugin_id"
            " JOIN users u ON u.id = p.owner_user_id WHERE v.review = 'pending' AND p.archived = 0"
            " ORDER BY v.created_at")
        return [dict(x, settings=json.loads(x["settings"])) for x in rows]

    @r.get("/{slug}")
    def detail(slug: str, user=user_dep, conn=conn_dep):
        p = _get(conn, slug)
        v = _visible(conn, p, user)
        out = _summary(conn, p, user)
        out["version"] = {k: v[k] for k in ("version", "body", "settings", "sha256", "changelog", "review",
                                             "created_at")}
        if out["mine"] or user["is_admin"]:
            out["versions"] = [dict(x) for x in conn.execute(
                "SELECT version, sha256, changelog, review, review_note, created_at FROM plugin_versions"
                " WHERE plugin_id = ? ORDER BY version DESC", (p["id"],))]
        return out

    @r.patch("/{slug}")
    def edit(slug: str, body: EditPlugin, user=user_dep, conn=conn_dep):
        p = _owned(conn, slug, user)
        changes = body.model_dump(exclude_none=True)
        with tx(conn):
            if changes:
                sets = ", ".join(f"{k} = ?" for k in changes)
                conn.execute(f"UPDATE plugins SET {sets}, updated_at = ? WHERE id = ?",
                             (*changes.values(), now(), p["id"]))
            if changes.get("visibility") == "public" and p["visibility"] != "public":
                # going public: the latest version needs review (admins publish directly)
                latest = _version(conn, p["id"], approved_only=False)
                if latest and latest["review"] in ("none", "rejected"):
                    conn.execute("UPDATE plugin_versions SET review = ?, reviewed_by = ? WHERE id = ?",
                                 ("approved" if user["is_admin"] else "pending",
                                  user["id"] if user["is_admin"] else None, latest["id"]))
        return _summary(conn, _get(conn, slug), user)

    @r.post("/{slug}/versions")
    def new_version(slug: str, body: NewVersion, user=user_dep, conn=conn_dep):
        p = _owned(conn, slug, user)
        latest = _version(conn, p["id"], approved_only=False)
        settings = _clean_settings(p["kind"], body.settings) if body.settings else latest["settings"]
        with tx(conn):
            _add_version(conn, p, user, latest["version"] + 1, body.body, settings, body.changelog)
            conn.execute("UPDATE plugins SET updated_at = ? WHERE id = ?", (now(), p["id"]))
        return _summary(conn, _get(conn, slug), user)

    @r.post("/{slug}/versions/{version}/review")
    def review(slug: str, version: int, body: Review, user=user_dep, conn=conn_dep):
        if not user["is_admin"]:
            raise HTTPException(403, "admins only")
        p = _get(conn, slug)
        with tx(conn):
            cur = conn.execute(
                "UPDATE plugin_versions SET review = ?, review_note = ?, reviewed_by = ?"
                " WHERE plugin_id = ? AND version = ? AND review = 'pending'",
                ("approved" if body.decision == "approve" else "rejected", body.note, user["id"], p["id"], version))
        if cur.rowcount == 0:
            raise HTTPException(409, "that version is not waiting for review")
        return _summary(conn, _get(conn, slug), user)

    @r.delete("/{slug}")
    def archive(slug: str, user=user_dep, conn=conn_dep):
        """Archive (hide) rather than delete: past runs and forks keep their history."""
        p = _owned(conn, slug, user)
        with tx(conn):
            conn.execute("UPDATE plugins SET archived = 1, updated_at = ? WHERE id = ?", (now(), p["id"]))
        return {"archived": slug}

    @r.post("/{slug}/install")
    def install(slug: str, user=user_dep, conn=conn_dep):
        p = _get(conn, slug)
        _visible(conn, p, user)
        with tx(conn):
            conn.execute("INSERT OR IGNORE INTO plugin_installs(user_id, plugin_id, created_at) VALUES (?,?,?)",
                         (user["id"], p["id"], now()))
        return _summary(conn, p, user)

    @r.delete("/{slug}/install")
    def uninstall(slug: str, user=user_dep, conn=conn_dep):
        p = _get(conn, slug)
        with tx(conn):
            conn.execute("DELETE FROM plugin_installs WHERE user_id = ? AND plugin_id = ?", (user["id"], p["id"]))
        return _summary(conn, p, user)

    @r.post("/{slug}/fork")
    def fork(slug: str, body: Fork, user=user_dep, conn=conn_dep):
        """Copy a plugin you can see into your own private plugin, to change it for yourself."""
        src = _get(conn, slug)
        v = _visible(conn, src, user)
        new_slug = _check_slug(conn, body.slug or slugify(f"{src['slug']}-{user['name']}"))
        t = now()
        with tx(conn):
            cur = conn.execute(
                "INSERT INTO plugins(slug, owner_user_id, name, description, kind, visibility, license, forked_from,"
                " created_at, updated_at) VALUES (?,?,?,?,?,'private',?,?,?,?)",
                (new_slug, user["id"], body.name or src["name"], src["description"], src["kind"], src["license"],
                 src["id"], t, t))
            p = dict(conn.execute("SELECT * FROM plugins WHERE id = ?", (cur.lastrowid,)).fetchone())
            _add_version(conn, p, user, 1, v["body"], v["settings"], f"forked from {src['slug']} v{v['version']}")
        return _summary(conn, p, user)

    @r.post("/{slug}/run")
    def run(slug: str, body: RunPlugin, user=user_dep, conn=conn_dep):
        p = _get(conn, slug)
        if p["archived"] and p["owner_user_id"] != user["id"]:
            raise HTTPException(404, "plugin not found")
        v = _visible(conn, p, user)
        classification = "public" if body.compute == "community" else "private"
        name = f"plugin:{p['slug']}@v{v['version']}"
        if p["kind"] == "prompt":
            gateway.check_free_quota(conn, user)
            model = worker_model(body.model or v["settings"].get("model")) or config.DEFAULT_CHAT_MODEL
            text = body.input if isinstance(body.input, str) else json.dumps(body.input)
            if not text or len(text) > MAX_INPUT * 4:
                raise HTTPException(422, "input: give some text (max 32,000 characters)")
            messages = [{"role": "system", "content": v["body"]}, {"role": "user", "content": text}]
            job = jobs.create_job(conn, user, "chat", {"model": model, "messages": messages}, {"model": model},
                                  classification, name)
        else:
            s = v["settings"]
            spec = {"image": SCRIPT_IMAGE, "command": script_command(v["body"], body.input),
                    "cpus": s.get("cpus", 1), "memory_mb": s.get("memory_mb", 512), "gpu": s.get("gpu", False)}
            job = jobs.create_job(conn, user, "batch", spec, jobs.batch_requirements(spec), classification, name)
        with tx(conn):
            conn.execute("INSERT INTO plugin_runs(job_id, plugin_id, version, user_id, created_at) VALUES (?,?,?,?,?)",
                         (job["id"], p["id"], v["version"], user["id"], now()))
        return job

    app.include_router(r)


def _owned(conn, slug: str, user: dict) -> dict:
    p = _get(conn, slug)
    if p["owner_user_id"] != user["id"]:
        raise HTTPException(403 if p["visibility"] == "public" else 404, "only the owner can change this plugin")
    return p
