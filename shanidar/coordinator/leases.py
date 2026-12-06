"""Job leases: a worker holds a job only while it keeps renewing the lease (via heartbeat).
If a worker vanishes, its lease expires and the job goes back to the queue for another worker.
All functions take `t` (current time) so tests can control the clock."""
from shanidar import config
from shanidar.coordinator import ledger, scheduler, verify
from shanidar.coordinator.db import log_event, row, tx

IDLE_POLL_WINDOW_S = 3.0  # a worker that polled this recently and holds no lease counts as idle


def try_grant(conn, me: dict, t: float) -> dict | None:
    """Worker `me` asks for work. Returns the job it now holds (with lease_id), or None."""
    with tx(conn):
        conn.execute("UPDATE workers SET last_poll = ?, last_seen = ? WHERE id = ?", (t, t, me["id"]))
        if me["state"] != "online":
            return None
        if conn.execute("SELECT 1 FROM leases WHERE worker_id = ? AND status = 'active'", (me["id"],)).fetchone():
            return None  # one job at a time per worker for now

        idle = [
            row(r) for r in conn.execute(
                "SELECT * FROM workers w WHERE state = 'online' AND id != ? AND last_poll >= ?"
                " AND NOT EXISTS (SELECT 1 FROM leases l WHERE l.worker_id = w.id AND l.status = 'active')",
                (me["id"], t - IDLE_POLL_WINDOW_S),
            )
        ]
        for jr in conn.execute("SELECT * FROM jobs WHERE state = 'queued' ORDER BY queued_at, id LIMIT 100"):
            job = row(jr)
            if not scheduler.should_take(job, me, idle, t - job["queued_at"], config.PREFER_WINDOW_S):
                continue
            conn.execute(
                "UPDATE jobs SET state = 'leased', attempts = attempts + 1, worker_id = ? WHERE id = ?",
                (me["id"], job["id"]),
            )
            cur = conn.execute(
                "INSERT INTO leases(job_id, worker_id, granted_at, expires_at) VALUES (?,?,?,?)",
                (job["id"], me["id"], t, t + config.LEASE_TTL_S),
            )
            log_event(conn, "leased", job["id"], me["id"], f"attempt {job['attempts'] + 1}")
            job.update(state="leased", attempts=job["attempts"] + 1, worker_id=me["id"], lease_id=cur.lastrowid)
            return job
    return None


def renew(conn, worker_id: int, t: float) -> list[int]:
    """Heartbeat: extend this worker's active leases. Returns job ids it still legitimately holds."""
    with tx(conn):
        conn.execute("UPDATE workers SET last_seen = ? WHERE id = ?", (t, worker_id))
        conn.execute(
            "UPDATE leases SET expires_at = ? WHERE worker_id = ? AND status = 'active'",
            (t + config.LEASE_TTL_S, worker_id),
        )
        return [r["job_id"] for r in conn.execute(
            "SELECT job_id FROM leases WHERE worker_id = ? AND status = 'active'", (worker_id,))]


def _requeue_or_fail(conn, job_id: int, t: float, reason: str) -> str:
    j = conn.execute("SELECT attempts, max_attempts FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if j["attempts"] >= j["max_attempts"]:
        conn.execute(
            "UPDATE jobs SET state = 'failed', error = ?, finished_at = ? WHERE id = ?", (reason, t, job_id))
        log_event(conn, "failed", job_id, None, reason)
        return "failed"
    # keep the original queued_at so a retried job stays at the front of the queue
    conn.execute("UPDATE jobs SET state = 'queued', worker_id = NULL WHERE id = ?", (job_id,))
    log_event(conn, "requeued", job_id, None, reason)
    return "queued"


def expire(conn, t: float) -> list[int]:
    """Background sweep: requeue jobs whose worker stopped renewing. Returns affected job ids."""
    with tx(conn):
        stale = conn.execute(
            "SELECT id, job_id, worker_id FROM leases WHERE status = 'active' AND expires_at < ?", (t,)
        ).fetchall()
        for lease in stale:
            conn.execute("UPDATE leases SET status = 'expired' WHERE id = ?", (lease["id"],))
            conn.execute(
                "UPDATE workers SET reliability = MAX(0, reliability * 0.8), state = 'offline' WHERE id = ?",
                (lease["worker_id"],),
            )
            log_event(conn, "lease_expired", lease["job_id"], lease["worker_id"])
            _requeue_or_fail(conn, lease["job_id"], t, "worker lease expired")
        # workers silent for a while are marked offline even without a lease
        conn.execute(
            "UPDATE workers SET state = 'offline' WHERE state = 'online' AND last_seen < ?",
            (t - 3 * config.LEASE_TTL_S,),
        )
    return [lease["job_id"] for lease in stale]


def _active_lease(conn, job_id: int, worker_id: int):
    return conn.execute(
        "SELECT id FROM leases WHERE job_id = ? AND worker_id = ? AND status = 'active'", (job_id, worker_id)
    ).fetchone()


def complete(conn, worker: dict, job_id: int, result: dict, t: float, storage=None) -> dict | None:
    """Accept a result only from the worker that currently holds the lease. A worker whose lease
    already expired (job handed to someone else) is rejected, so nobody is paid twice.
    Also triggers verification: volunteers' results may be queued for a trusted re-run, and a
    finished re-run settles the volunteer's held credit. `storage` must already hold the result."""
    with tx(conn):
        lease = _active_lease(conn, job_id, worker["id"])
        if lease is None:
            return None
        conn.execute("UPDATE leases SET status = 'completed' WHERE id = ?", (lease["id"],))
        conn.execute(
            "UPDATE jobs SET state = 'succeeded', finished_at = ?, error = NULL WHERE id = ?", (t, job_id))
        conn.execute(
            "UPDATE workers SET reliability = MIN(1, reliability + 0.02) WHERE id = ?", (worker["id"],))
        job = row(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())
        credit = ledger.reward(conn, job, worker, result)
        log_event(conn, "succeeded", job_id, worker["id"], f"credit {credit}")
        out = {"job": job, "credit": credit}
        if not worker["trusted"]:
            out["verification_job"] = verify.maybe_schedule(conn, job, worker)
        if job.get("verifies_job_id") and storage is not None:
            out["verification"] = verify.settle(conn, storage, job)
        return out


def release(conn, worker: dict, job_id: int, reason: str, t: float) -> bool:
    """Worker hands a job back voluntarily (owner needs the PC) after checkpointing.
    Not the job's fault and not the worker's: the attempt is not counted and reliability is unchanged."""
    with tx(conn):
        lease = _active_lease(conn, job_id, worker["id"])
        if lease is None:
            return False
        conn.execute("UPDATE leases SET status = 'released' WHERE id = ?", (lease["id"],))
        conn.execute(
            "UPDATE jobs SET state = 'queued', worker_id = NULL, attempts = MAX(0, attempts - 1) WHERE id = ?",
            (job_id,))
        log_event(conn, "released", job_id, worker["id"], reason[:200])
        return True


def fail(conn, worker: dict, job_id: int, error: str, t: float) -> str | None:
    """Worker reports the job errored. Retry elsewhere until max_attempts, then mark failed."""
    with tx(conn):
        lease = _active_lease(conn, job_id, worker["id"])
        if lease is None:
            return None
        conn.execute("UPDATE leases SET status = 'released' WHERE id = ?", (lease["id"],))
        log_event(conn, "worker_error", job_id, worker["id"], error[:500])
        return _requeue_or_fail(conn, job_id, t, error[:500])
