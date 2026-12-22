"""Pilot kit: invite codes that tag accounts with a pilot, and aggregate numbers with no content and no names."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from shanidar import config
from shanidar.cli import main as cli
from shanidar.coordinator import pilot
from shanidar.coordinator.app import create_app
from shanidar.coordinator.db import now

SECRET = "my bank PIN is 4471 and my diagnosis is"          # stands in for anything private in a message
CAPS = {"job_types": ["chat", "echo"], "models": ["gemma3:4b"], "isolation": "vm",
        "sandbox_engine": {"backend": "cpu", "models": ["gemma3:4b"]}}


@pytest.fixture
def env(tmp_path):
    app = create_app(tmp_path, sweep=False)
    with TestClient(app) as c:
        admin = {"Authorization": f"Bearer {(tmp_path / 'admin.key').read_text()}"}
        yield c, app, admin


def invites(c, admin, n=3, pilot_name="Uni Lab 1"):
    r = c.post("/admin/invites", json={"count": n, "pilot": pilot_name}, headers=admin)
    assert r.status_code == 200, r.text
    return r.json()["codes"]


def signup(c, name, invite=None):
    return c.post("/auth/signup", json={"name": name, "password": "correct horse", **({"invite": invite} if invite else {})})


# ---- invites ----------------------------------------------------------------------------------------------------------

def test_invites_tag_accounts_and_work_once(env):
    c, app, admin = env
    codes = invites(c, admin)
    assert len(codes) == 3 and len(set(codes)) == 3
    r = signup(c, "student1", codes[0].lower())                     # people retype codes
    assert r.status_code == 200 and r.json()["pilot"] == "Uni Lab 1"
    assert app.state.db.conn.execute("SELECT pilot FROM users WHERE name = 'student1'").fetchone()[0] == "Uni Lab 1"
    r = signup(c, "student2", codes[0])                             # same code again
    assert r.status_code == 403 and "not valid" in r.json()["detail"]
    assert app.state.db.conn.execute("SELECT 1 FROM users WHERE name = 'student2'").fetchone() is None  # rolled back
    assert signup(c, "student2", "WRNG-CODE-XXXX").status_code == 403
    assert signup(c, "plain").json().get("pilot") is None          # open sign-up without a code still works
    listed = c.get("/admin/invites", headers=admin).json()
    assert listed == [{"pilot": "Uni Lab 1", "made": 3, "used": 1, "open": 2}]   # never the codes themselves


def test_invite_works_when_open_signup_is_closed_and_expires(env, monkeypatch):
    c, app, admin = env
    code = invites(c, admin, 2)
    monkeypatch.setattr(config, "OPEN_SIGNUP", False)
    assert signup(c, "nocode").status_code == 403
    assert signup(c, "withcode", code[0]).status_code == 200
    app.state.db.conn.execute("UPDATE pilot_invites SET expires_at = 0")
    assert signup(c, "late", code[1]).status_code == 403


def test_only_admins(env):
    c, app, admin = env
    bob = {"Authorization": f"Bearer {signup(c, 'bobby').json()['api_key']}"}
    assert c.post("/admin/invites", json={"count": 1, "pilot": "x"}, headers=bob).status_code == 403
    assert c.get("/admin/stats", headers=bob).status_code == 403
    assert c.post("/admin/invites", json={"count": 0, "pilot": "x"}, headers=admin).status_code == 422
    assert c.get("/admin/stats", params={"since": "last tuesday"}, headers=admin).status_code == 422


# ---- the numbers ------------------------------------------------------------------------------------------------------

def seed(c, app, admin):
    """A small pilot: two students, an outsider, the admin, one volunteer PC, some AI use, a failure and a pause."""
    conn = app.state.db.conn
    codes = invites(c, admin, 2)
    s1 = {"Authorization": f"Bearer {signup(c, 'student-alpha', codes[0]).json()['api_key']}"}
    s2 = {"Authorization": f"Bearer {signup(c, 'student-beta', codes[1]).json()['api_key']}"}
    outsider = {"Authorization": f"Bearer {signup(c, 'outsider-gamma').json()['api_key']}"}
    jc = c.post("/admin/join-codes", json={"uses": 1, "pilot": "Uni Lab 1"}, headers=admin).json()["code"]
    vol = c.post("/workers/join", json={"code": jc, "name": "lab-pc-7", "caps": CAPS}).json()
    vh = {"Authorization": f"Bearer {vol['token']}"}
    c.post("/worker/heartbeat", json={}, headers=vh)
    conn.execute("INSERT OR IGNORE INTO worker_hours(worker_id, hour) VALUES (?, ?)",
                 (vol["worker_id"], int(now() // 3600) - 1))                  # online the hour before too

    def chat(who, text):
        return c.post("/chat", headers=who, json={"messages": [{"role": "user", "content": text}],
                                                 "model": "gemma3:4b"}).json()["id"]

    # student 1: a community chat that the volunteer answers, after another PC "disappeared" mid-job
    j1 = chat(s1, SECRET + " what should I do?")
    assert c.post("/worker/lease", params={"wait": 0}, headers=vh).json()["id"] == j1
    conn.execute("UPDATE leases SET expires_at = 0 WHERE job_id = ?", (j1,))
    from shanidar.coordinator import leases
    leases.expire(conn, now())                                                 # requeued: "moved after a failure"
    c.post("/worker/heartbeat", json={}, headers=vh)
    assert c.post("/worker/lease", params={"wait": 0}, headers=vh).json()["id"] == j1
    c.post(f"/worker/jobs/{j1}/complete", headers=vh,
           json={"result": {"message": {"role": "assistant", "content": "the answer mentions " + SECRET}}})
    # student 2: one chat handed back by the PC's owner (paused), one provider request, one agent run
    j2 = chat(s2, "second question")
    c.post("/worker/lease", params={"wait": 0}, headers=vh)
    c.post(f"/worker/jobs/{j2}/release", json={"error": "owner is back"}, headers=vh)
    u2 = conn.execute("SELECT id FROM users WHERE name = 'student-beta'").fetchone()[0]
    conn.execute("INSERT INTO usage(user_id, route, provider, model, status, created_at) VALUES (?,?,?,?,?,?)",
                 (u2, "provider", "openai", "gpt-4o-mini", 200, now()))
    from shanidar.coordinator import agents
    agents._ready(app.state)
    conn.execute("INSERT INTO agent_runs(user_id, goal, model, tools, max_steps, max_seconds, state, created_at, "
                 "updated_at) VALUES (?, ?, 'local/gemma3:4b', '[]', 5, 60, 'succeeded', ?, ?)", (u2, SECRET, now(), now()))
    # a local chat by student 2 (own PC), an outsider chat and the admin's own testing
    conn.execute("UPDATE jobs SET requirements = json_set(requirements, '$.owner_only', ?) WHERE id = ?", (u2, chat(s2, "local q")))
    chat(outsider, "outside the pilot")
    chat(admin, "admin testing")
    return vol


def test_stats_for_a_pilot(env):
    c, app, admin = env
    seed(c, app, admin)
    s = c.get("/admin/stats", params={"pilot": "Uni Lab 1"}, headers=admin).json()
    # two students + the volunteer PC's own account (it joined with the pilot's join code); two used AI
    assert s["people"] == {"accounts": 3, "new_accounts": 3, "active_users": 2}
    assert s["ai"]["ai_requests"] == 3 + 1                 # three chat jobs + one provider request
    assert s["ai"]["chats_answered"] == 1 and s["ai"]["agent_runs"] == 1 and s["ai"]["agent_runs_succeeded"] == 1
    assert s["ai"]["where"] == {"local": 1, "community": 2, "provider": 1}
    assert s["ai"]["where_percent"] == {"local": 25.0, "community": 50.0, "provider": 25.0}
    assert s["volunteers"] == {"pcs": 1, "pcs_joined": 1, "pcs_online_now": 1, "pcs_with_ai_sandbox": 1, "pcs_only_for_their_owner": 0, "pcs_waiting_for_approval": 0,
                               "online_hours": 2}
    r = s["reliability"]
    assert r["jobs_moved_after_pc_failure"] == 1 and r["of_which_succeeded"] == 1
    assert r["jobs_handed_back_by_owner"] == 1 and r["of_which_succeeded_elsewhere"] == 0
    assert set(s["definitions"]) >= {"active_users", "online_hours", "jobs_moved_after_pc_failure", "scope"}


def test_everyone_and_the_admin_switch(env):
    c, app, admin = env
    seed(c, app, admin)
    everyone = c.get("/admin/stats", headers=admin).json()
    assert everyone["pilot"] is None and everyone["people"]["accounts"] == 4          # admin left out
    assert everyone["ai"]["ai_requests"] == 5
    with_admin = c.get("/admin/stats", params={"include_admin": "true"}, headers=admin).json()
    assert with_admin["people"]["accounts"] == 5 and with_admin["ai"]["ai_requests"] == 6
    later = c.get("/admin/stats", params={"since": str(now() + 3600)}, headers=admin).json()
    assert later["ai"]["ai_requests"] == 0 and later["ai"]["where_percent"]["local"] is None   # no divide by zero
    assert c.get("/admin/stats", params={"pilot": "No Such Pilot"}, headers=admin).json()["people"]["accounts"] == 0


def test_stats_contain_no_message_text_and_no_names(env, capsys):
    c, app, admin = env
    seed(c, app, admin)
    blobs = [json.dumps(c.get("/admin/stats", params=p, headers=admin).json())
             for p in ({}, {"pilot": "Uni Lab 1"}, {"include_admin": "true"})]

    class Admin:
        def request(self, method, path, **kw):
            return c.request(method, path, headers=admin, **kw)
    for args in (["admin", "stats"], ["admin", "stats", "--json"], ["admin", "stats", "--pilot", "Uni Lab 1"]):
        cli.main(args, client=Admin())
        blobs.append(capsys.readouterr().out)
    # every account name, except the bootstrap "admin" account, whose name is also an ordinary word in the output
    names = [r[0] for r in app.state.db.conn.execute("SELECT name FROM users WHERE name != 'admin'")] + ["lab-pc-7"]
    for blob in blobs:
        assert SECRET not in blob and "4471" not in blob and "what should I do" not in blob
        assert "second question" not in blob and "admin testing" not in blob
        for n in names:
            assert n not in blob, f"a name leaked into the stats: {n}"


def test_cli_invite_and_join_code(env, capsys):
    c, app, admin = env

    class Admin:
        def request(self, method, path, **kw):
            return c.request(method, path, headers=admin, **kw)
    cli.main(["admin", "invite", "--count", "4", "--pilot", "Class 9B"], client=Admin())
    out = capsys.readouterr().out
    codes = [l.split()[0] for l in out.splitlines() if "/?invite=" in l]
    assert len(codes) == 4 and "Class 9B" in out
    assert signup(c, "pupil", codes[2]).json()["pilot"] == "Class 9B"
    cli.main(["admin", "join-code", "--uses", "5", "--pilot", "Class 9B"], client=Admin())
    out = capsys.readouterr().out
    assert "5 PC(s)" in out and "Class 9B" in out and "/install/guide.md" in out


def test_online_hours_are_counted_once_per_hour(env):
    c, app, admin = env
    code = c.post("/admin/join-codes", json={"uses": 1}, headers=admin).json()["code"]
    w = c.post("/workers/join", json={"code": code, "name": "pc", "caps": CAPS}).json()
    for _ in range(5):
        c.post("/worker/heartbeat", json={}, headers={"Authorization": f"Bearer {w['token']}"})
    assert app.state.db.conn.execute("SELECT COUNT(*) FROM worker_hours").fetchone()[0] == 1


def test_since_accepts_dates():
    assert abs(pilot.parse_since("2026-12-01") - time.mktime((2026, 12, 1, 0, 0, 0, 0, 0, -1))) < 1
    assert pilot.parse_since("1797000000") == 1797000000.0


@pytest.mark.parametrize("caps,expected", [
    ({"isolation_ai": "os-sandbox", "ai_sandbox": {"kind": "os-sandbox", "models": ["gemma3:4b"]}}, True),
    ({"isolation_ai": "vm", "sandbox_engine": {"backend": "cpu", "models": ["gemma3:4b"]}}, True),
    ({"sandbox_engine": {"backend": "cpu", "models": ["gemma3:4b"]}}, True),       # a worker from before isolation_ai
    ({"isolation_ai": "none"}, False),
    ({"isolation": "vm"}, False),                                                   # a VM for code, but no AI sandbox
    ({}, False),
])
def test_pcs_with_ai_sandbox_counts_both_kinds(caps, expected):
    assert pilot.has_ai_sandbox(caps) is expected


def test_lazy_migrations_survive_two_requests_at_once(tmp_path):
    """Two first requests can run the same lazy ALTER TABLE at once (seen in CI): the loser must not crash."""
    import sqlite3
    from shanidar.coordinator import db, onboarding
    conn = sqlite3.connect(tmp_path / "t.db")
    conn.row_factory = sqlite3.Row
    db.init(conn)
    onboarding.init(conn)
    conn.execute("ALTER TABLE users ADD COLUMN racer TEXT")          # another request got there first ...
    real = conn.execute
    db.add_column(conn, "users", "racer", "TEXT")                     # ... we simply find it there
    seen = iter([[], []])

    class Stale:                                                      # ... or we saw it missing a moment before
        def execute(self, sql, *a):
            return next(seen) if sql.startswith("PRAGMA") else real(sql, *a)
    db.add_column(Stale(), "users", "racer", "TEXT")
    onboarding.init(conn)
    pilot.init(conn)                                                  # repeated init is harmless
