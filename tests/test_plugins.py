"""Community plugins: private vs public, review gating, versions, fork, install, and running them as jobs."""
import json
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from shanidar.coordinator import plugins
from shanidar.coordinator.app import create_app

WORDS = "words = INPUT['text'].split()\noutput({'words': len(words)})\n"


@pytest.fixture
def env(tmp_path):
    with TestClient(create_app(tmp_path, sweep=False)) as c:
        admin = {"Authorization": f"Bearer {(tmp_path / 'admin.key').read_text()}"}

        def user(name):
            return {"Authorization": f"Bearer {c.post('/users', json={'name': name}, headers=admin).json()['api_key']}"}

        yield c, admin, user("alice"), user("bob")


def make(c, who, **kw):
    body = {"name": "Word counter", "kind": "script", "body": WORDS, **kw}
    r = c.post("/plugins", json=body, headers=who)
    assert r.status_code == 200, r.text
    return r.json()


def slugs(c, who, **params):
    return [p["slug"] for p in c.get("/plugins", params=params, headers=who).json()]


def test_private_plugin_is_only_for_its_owner(env):
    c, admin, alice, bob = env
    p = make(c, alice, slug="my-research-tool")
    assert p["visibility"] == "private" and p["mine"]
    assert slugs(c, alice) == ["my-research-tool"]
    assert slugs(c, bob) == []
    assert c.get("/plugins/my-research-tool", headers=bob).status_code == 404
    assert c.post("/plugins/my-research-tool/run", json={"input": {"text": "a b"}}, headers=bob).status_code == 404
    assert c.post("/plugins/my-research-tool/fork", json={}, headers=bob).status_code == 404
    assert c.post("/plugins/my-research-tool/run", json={"input": {"text": "a b"}}, headers=alice).status_code == 200


def test_public_needs_review_and_new_versions_are_reviewed_again(env):
    c, admin, alice, bob = env
    p = make(c, alice, slug="counter", visibility="public")
    assert p["review"] == "pending"
    assert slugs(c, bob) == []                                   # not listed until approved
    assert [q["slug"] for q in c.get("/plugins/review/queue", headers=admin).json()] == ["counter"]
    assert c.get("/plugins/review/queue", headers=bob).status_code == 403
    assert c.post("/plugins/counter/versions/1/review", json={"decision": "approve"}, headers=bob).status_code == 403

    c.post("/plugins/counter/versions/1/review", json={"decision": "approve"}, headers=admin)
    assert slugs(c, bob) == ["counter"]

    # v2 goes back to review; bob keeps getting v1, alice (owner) gets v2
    c.post("/plugins/counter/versions", json={"body": "output({'v': 2})", "changelog": "rewrite"}, headers=alice)
    assert c.get("/plugins/counter", headers=bob).json()["version"]["version"] == 1
    assert c.get("/plugins/counter", headers=alice).json()["version"]["version"] == 2
    job = c.post("/plugins/counter/run", json={"input": {"text": "x"}}, headers=bob).json()
    assert job["name"] == "plugin:counter@v1"
    assert "output({'v': 2})" not in job["spec"]["command"][2]

    c.post("/plugins/counter/versions/2/review", json={"decision": "reject", "note": "explain why"}, headers=admin)
    assert c.get("/plugins/counter", headers=alice).json()["review_note"] == "explain why"
    assert c.get("/plugins/counter", headers=bob).json()["version"]["version"] == 1
    # only the owner may change it
    assert c.post("/plugins/counter/versions", json={"body": "x"}, headers=bob).status_code == 403
    assert c.patch("/plugins/counter", json={"name": "Mine now"}, headers=bob).status_code == 403


def test_admin_publishes_directly_and_making_public_later_sends_to_review(env):
    c, admin, alice, bob = env
    assert make(c, admin, slug="official", visibility="public")["review"] == "approved"
    make(c, alice, slug="later")
    assert c.patch("/plugins/later", json={"visibility": "public"}, headers=alice).json()["review"] == "pending"
    assert slugs(c, bob) == ["official"]


def test_fork_install_and_archive(env):
    c, admin, alice, bob = env
    make(c, admin, slug="official", visibility="public")
    f = c.post("/plugins/official/fork", json={}, headers=bob).json()
    assert f["slug"] == "official-bob" and f["visibility"] == "private" and f["forked_from"] == "official"
    assert c.post("/plugins/official/fork", json={}, headers=bob).status_code == 409   # slug taken

    assert c.post("/plugins/official/install", headers=alice).json()["installed"] is True
    assert slugs(c, alice, installed=True) == ["official"]
    assert c.get("/plugins/official", headers=bob).json()["installs"] == 1
    c.delete("/plugins/official/install", headers=alice)
    assert slugs(c, alice, installed=True) == []

    c.delete("/plugins/official", headers=admin)
    assert "official" not in slugs(c, alice)
    assert c.post("/plugins/official/run", json={"input": {"text": "a"}}, headers=alice).status_code == 404


def test_script_run_is_a_sandboxed_batch_job_private_by_default(env):
    c, admin, alice, bob = env
    make(c, alice, slug="wcount", settings={"cpus": 2, "memory_mb": 256})
    job = c.post("/plugins/wcount/run", json={"input": {"text": "one two three"}}, headers=alice).json()
    assert job["type"] == "batch" and job["classification"] == "private"
    assert job["spec"]["image"] == plugins.SCRIPT_IMAGE
    assert job["spec"]["cpus"] == 2 and job["spec"]["memory_mb"] == 256
    community = c.post("/plugins/wcount/run", json={"input": {"text": "x"}, "compute": "community"}, headers=alice).json()
    assert community["classification"] == "public"
    assert c.get("/plugins/wcount", headers=alice).json()["runs"] == 2


def test_prompt_plugin_runs_as_chat_with_its_instruction(env):
    c, admin, alice, bob = env
    c.post("/plugins", headers=alice, json={"name": "Summarizer", "kind": "prompt", "body": "Summarize in 3 bullets.",
                                            "settings": {"model": "gemma3:4b"}})
    job = c.post("/plugins/summarizer/run", json={"input": "long text here"}, headers=alice).json()
    assert job["type"] == "chat" and job["spec"]["model"] == "gemma3:4b"
    assert job["spec"]["messages"][0] == {"role": "system", "content": "Summarize in 3 bullets."}
    assert job["spec"]["messages"][1]["content"] == "long text here"


def test_prompt_model_accepts_gateway_ids_but_not_local_or_provider(env):
    c, admin, alice, bob = env
    c.post("/plugins", headers=alice, json={"name": "Summ two", "kind": "prompt", "body": "Summarize.",
                                            "settings": {"model": "community/gemma3:4b"}})
    assert c.get("/plugins/summ-two", headers=alice).json()["version"]["settings"] == {"model": "gemma3:4b"}
    job = c.post("/plugins/summ-two/run", json={"input": "x", "model": "community/llama3.1:8b"}, headers=alice).json()
    assert job["spec"]["model"] == "llama3.1:8b"
    for bad in ("local/gemma3:4b", "openai/gpt-4o"):
        assert c.post("/plugins/summ-two/run", json={"input": "x", "model": bad}, headers=alice).status_code == 422
    assert c.post("/plugins/summ-two/run", json={"input": "x", "model": "hf.co/org/m:q4"},
                  headers=alice).json()["spec"]["model"] == "hf.co/org/m:q4"


def test_bad_slug_and_too_large_input(env):
    c, admin, alice, bob = env
    assert c.post("/plugins", headers=alice, json={"name": "X y", "slug": "Bad Slug!", "kind": "script",
                                                   "body": "pass"}).status_code == 422
    make(c, alice, slug="wcount")
    big = {"text": "a" * (plugins.MAX_INPUT + 10)}
    assert c.post("/plugins/wcount/run", json={"input": big}, headers=alice).status_code == 413


def test_escaped_command_line_stays_under_windows_limit(env):
    c, admin, alice, bob = env
    quotes = "x = " + repr('"' * 9000) + "\n"            # ~18k once escaped
    assert c.post("/plugins", headers=alice, json={"name": "Quotes", "kind": "script",
                                                   "body": quotes * 2}).status_code == 413
    c.post("/plugins", headers=alice, json={"name": "Quotes", "kind": "script", "body": quotes})
    r = c.post("/plugins/quotes/run", json={"input": {"t": '"' * 3900}}, headers=alice)
    assert r.status_code == 413


def test_script_prelude_really_produces_output(tmp_path):
    """Run the exact command a worker would run, with local Python instead of the container."""
    cmd = plugins.script_command(WORDS, {"text": "one two three four"})
    out = tmp_path / "result.json"
    code = cmd[2].replace("/out/result.json", out.as_posix())
    subprocess.run([sys.executable, "-c", code, cmd[3]], check=True)
    assert json.loads(out.read_text()) == {"words": 4}
