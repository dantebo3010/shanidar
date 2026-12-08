"""Credit ledger: append-only rows, balance is a sum. Credits are never spent automatically."""
from shanidar import config
from shanidar.coordinator.db import now

SPENDABLE = ("earn", "release", "spend", "adjust")


def work_units(job_type: str, result: dict) -> tuple[float, str]:
    """Measured useful work for a finished job — never time merely connected."""
    if job_type == "chat":
        return float(result.get("eval_count", 0)), "chat_token"
    if job_type == "embed":
        return float(result.get("prompt_eval_count", 0)), "embed_token"
    if job_type == "batch":
        return float(result.get("normalized_seconds", 0)), "batch_second"
    return 0.0, job_type


def reward(conn, job: dict, worker: dict, result: dict) -> dict | None:
    """Record the contributor's reward for a job. Trusted workers' results count as verified;
    untrusted ones are 'held' until a verification step (spot-check re-runs, later) releases them.
    Must be called inside the same transaction that completes the job."""
    if worker["owner_user_id"] == job["user_id"]:
        return None  # your own PC serving your own request: free, and no credits (or it could be farmed)
    units, unit = work_units(job["type"], result)
    rate = config.RATES[config.RATE_VERSION].get(unit, 0.0)
    amount = round(units * rate, 6)
    if amount <= 0:
        return None
    kind = "earn" if worker["trusted"] else "held"
    conn.execute(
        "INSERT INTO ledger(user_id, delta, kind, job_id, worker_id, work_units, unit, rate_version, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (worker["owner_user_id"], amount, kind, job["id"], worker["id"], units, unit, config.RATE_VERSION, now()),
    )
    return {"amount": amount, "kind": kind, "units": units, "unit": unit}


def _held_row(conn, job_id: int):
    """The outstanding (not yet cleared) hold for a job, if any."""
    return conn.execute(
        "SELECT * FROM ledger WHERE job_id = ? AND kind = 'held' AND delta > 0"
        " AND NOT EXISTS (SELECT 1 FROM ledger c WHERE c.job_id = ledger.job_id AND c.kind = 'held' AND c.delta < 0)",
        (job_id,),
    ).fetchone()


def release_held(conn, job_id: int) -> float:
    """Verification passed: clear the hold and make the reward spendable. Returns amount released."""
    h = _held_row(conn, job_id)
    if h is None:
        return 0.0
    for kind, delta in (("held", -h["delta"]), ("release", h["delta"])):
        conn.execute(
            "INSERT INTO ledger(user_id, delta, kind, job_id, worker_id, work_units, unit, rate_version, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (h["user_id"], delta, kind, job_id, h["worker_id"], h["work_units"], h["unit"], h["rate_version"], now()),
        )
    return h["delta"]


def forfeit_held(conn, job_id: int) -> float:
    """Verification failed: clear the hold without paying. Returns amount forfeited."""
    h = _held_row(conn, job_id)
    if h is None:
        return 0.0
    conn.execute(
        "INSERT INTO ledger(user_id, delta, kind, job_id, worker_id, work_units, unit, rate_version, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (h["user_id"], -h["delta"], "held", job_id, h["worker_id"], h["work_units"], h["unit"], h["rate_version"], now()),
    )
    return h["delta"]


def balance(conn, user_id: int) -> dict:
    r = conn.execute(
        "SELECT"
        " COALESCE(SUM(CASE WHEN kind IN ('earn','release','spend','adjust') THEN delta END), 0) AS available,"
        " COALESCE(SUM(CASE WHEN kind = 'held' THEN delta END), 0) AS held"
        " FROM ledger WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return {"available": round(r["available"], 6), "held": round(r["held"], 6)}


def entries(conn, user_id: int, limit: int = 50) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM ledger WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit)
    ).fetchall()
    return [dict(r) for r in rows]
