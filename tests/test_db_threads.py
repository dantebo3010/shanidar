"""Regression: GET /jobs/94 -> 500 "InterfaceError: bad parameter or other API misuse", heartbeat 500s
"cannot start a transaction within a transaction", and a false 404 for an existing job. Cause: one sqlite3
connection used by two threads at once (FastAPI resolves a sync dependency in one thread-pool thread and runs
the endpoint in another). db.conn is now a proxy that always uses the calling thread's own connection."""
import threading

from fastapi.testclient import TestClient

from shanidar.coordinator import db
from shanidar.coordinator.app import create_app

CAPS = {"job_types": ["echo"], "models": [], "ram_gb": 16}


def test_conn_passed_between_threads_uses_each_threads_own_connection(tmp_path):
    d = db.Database(tmp_path / "t.db")
    conn = d.conn                                   # fetched here, used in other threads below
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, n INTEGER)")
    seen, errors = set(), []

    def work(k):
        try:
            seen.add(id(d.thread_conn()))
            for i in range(200):
                with db.tx(conn):                    # BEGIN IMMEDIATE ... COMMIT on this thread's connection
                    conn.execute("INSERT INTO t (n) VALUES (?)", (k * 1000 + i,))
                assert conn.execute("SELECT n FROM t WHERE n = ?", (k * 1000 + i,)).fetchone()["n"] == k * 1000 + i
        except Exception as e:                       # noqa: BLE001 - collected and asserted below
            errors.append(repr(e))

    ts = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert errors == []
    assert len(seen) == 8                            # every thread had its own connection
    assert conn.execute("SELECT COUNT(*) AS c FROM t").fetchone()["c"] == 1600


def test_parallel_job_reads_and_heartbeats_never_500_or_false_404(tmp_path):
    """The browser's parallel Labs refresh + worker heartbeats, hammered from several threads."""
    app = create_app(tmp_path, sweep=False)
    with TestClient(app) as c:
        admin = {"Authorization": f"Bearer {(tmp_path / 'admin.key').read_text()}"}
        ids = [c.post("/jobs", json={"type": "echo", "spec": {"message": str(i)}}, headers=admin).json()["id"]
               for i in range(5)]
        w = c.post("/workers/register", json={"name": "pc", "caps": CAPS}, headers=admin).json()
        wh = {"Authorization": f"Bearer {w['token']}"}
        bad = []

        def reader(k):
            for i in range(40):
                jid = ids[(k + i) % len(ids)]
                for path in (f"/jobs/{jid}", "/jobs?limit=200", "/groups"):
                    r = c.get(path, headers=admin)
                    if r.status_code != 200:
                        bad.append((path, r.status_code, r.text[:120]))

        def beater():
            for _ in range(60):
                r = c.post("/worker/heartbeat", json={"caps": CAPS}, headers=wh)
                if r.status_code != 200:
                    bad.append(("heartbeat", r.status_code, r.text[:120]))

        ts = [threading.Thread(target=reader, args=(k,)) for k in range(6)] + \
             [threading.Thread(target=beater) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert bad == []
