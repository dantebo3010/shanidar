"""Verifying untrusted volunteers' work before their credits become spendable.

Deterministic jobs (batch training with a fixed seed, echo) can be re-run on a trusted worker and
compared exactly. A random sample of each volunteer's jobs is checked:
  pass -> held credit released; after enough passes (and no failures) the volunteer's other
          held credits for unchecked jobs are released too
  fail -> held credit forfeited, reliability halved, failure recorded
Non-deterministic jobs (chat) can't be compared exactly; they are released by the volunteer's
track record on checked jobs.
"""
import hashlib
import json
import random

from shanidar import config
from shanidar.coordinator import ledger
from shanidar.coordinator.db import log_event, now

VERIFIABLE = {"batch", "echo"}
# Fields that legitimately differ between machines/runs and are not part of the answer.
IGNORED_FIELDS = {"normalized_seconds", "wall_seconds", "resumed_from_epoch", "slept", "total_duration_s",
                  "cpu_score"}


def fingerprint(result: dict) -> str:
    core = {k: v for k, v in (result or {}).items() if k not in IGNORED_FIELDS}
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()


def maybe_schedule(conn, job: dict, worker: dict, rate: float | None = None) -> int | None:
    """Called when an untrusted worker completes a job. Maybe queue a trusted re-run. Inside a tx."""
    rate = config.VERIFY_RATE if rate is None else rate
    if worker["trusted"] or job["type"] not in VERIFIABLE or job.get("verifies_job_id"):
        return None
    if random.random() >= rate:
        return None
    admin = conn.execute("SELECT id FROM users WHERE is_admin = 1 ORDER BY id LIMIT 1").fetchone()
    req = {**(job["requirements"] or {}), "trusted_only": True, "exclude_worker": worker["id"]}
    t = now()
    cur = conn.execute(
        "INSERT INTO jobs(user_id, type, spec, requirements, classification, max_attempts, created_at, queued_at,"
        " verifies_job_id) VALUES (?,?,?,?,?,?,?,?,?)",
        (admin["id"], job["type"], json.dumps(job["spec"]), json.dumps(req), job["classification"],
         config.MAX_ATTEMPTS, t, t, job["id"]),
    )
    conn.execute("UPDATE jobs SET verification = 'pending' WHERE id = ?", (job["id"],))
    log_event(conn, "verification_scheduled", job["id"], None, f"re-run as job {cur.lastrowid}")
    return cur.lastrowid


def settle(conn, storage, vjob: dict) -> str | None:
    """A trusted re-run finished: compare with the volunteer's result and settle credits. Inside a tx."""
    orig_id = vjob.get("verifies_job_id")
    if not orig_id:
        return None
    orig = conn.execute("SELECT * FROM jobs WHERE id = ?", (orig_id,)).fetchone()
    vol_id = orig["worker_id"]
    ok = fingerprint(storage.load_result(orig_id)) == fingerprint(storage.load_result(vjob["id"]))
    if ok:
        amount = ledger.release_held(conn, orig_id)
        conn.execute("UPDATE jobs SET verification = 'passed' WHERE id = ?", (orig_id,))
        conn.execute("UPDATE workers SET verified_ok = verified_ok + 1 WHERE id = ?", (vol_id,))
        log_event(conn, "verification_passed", orig_id, vol_id, f"released {amount}")
        _release_by_track_record(conn, vol_id)
        return "passed"
    amount = ledger.forfeit_held(conn, orig_id)
    conn.execute("UPDATE jobs SET verification = 'failed' WHERE id = ?", (orig_id,))
    conn.execute("UPDATE workers SET verified_bad = verified_bad + 1, reliability = reliability * 0.5 WHERE id = ?",
                 (vol_id,))
    log_event(conn, "verification_failed", orig_id, vol_id, f"forfeited {amount}")
    return "failed"


def _release_by_track_record(conn, worker_id: int) -> None:
    w = conn.execute("SELECT verified_ok, verified_bad FROM workers WHERE id = ?", (worker_id,)).fetchone()
    if w["verified_bad"] > 0 or w["verified_ok"] < config.TRUST_AFTER_PASSES:
        return
    unchecked = conn.execute(
        "SELECT l.job_id FROM ledger l JOIN jobs j ON j.id = l.job_id"
        " WHERE l.worker_id = ? AND l.kind = 'held' AND l.delta > 0 AND j.verification IS NULL",
        (worker_id,),
    ).fetchall()
    for r in unchecked:
        if ledger.release_held(conn, r["job_id"]):
            conn.execute("UPDATE jobs SET verification = 'track_record' WHERE id = ?", (r["job_id"],))
            log_event(conn, "released_by_track_record", r["job_id"], worker_id)
