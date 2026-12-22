"""python -m pytest desktop/helper   (not part of the main suite; no internet, model or window needed)"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import helper  # noqa: E402


@pytest.mark.parametrize("typed, address", [
    ("lab.example.org", "https://lab.example.org"), (" https://Lab.example.org/ ", "https://lab.example.org"),
    ("http://10.0.0.5:8000/#chat", "http://10.0.0.5:8000"), ("https://lab.example.org:443", "https://lab.example.org"),
    ("http://[::1]:8000", "http://[::1]:8000")])
def test_addresses_people_type(typed, address):
    assert helper.group_url(typed) == (address, None)


@pytest.mark.parametrize("typed", ["", "ftp://x", "file:///c:/x", "javascript:alert(1)", "https://user:pw@x.org", "http://x:99999", "a b"])
def test_bad_addresses(typed):
    url, problem = helper.group_url(typed)
    assert url is None and problem


class App:
    """What the Rust side does: one process, one line per command."""

    def __init__(self, home, env=None):
        path = os.pathsep.join([str(Path(helper.__file__).parents[2]), os.environ.get("PYTHONPATH", "")])
        self.p = subprocess.Popen([sys.executable, str(HERE / "helper.py"), str(home)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, env={**os.environ, "PYTHONPATH": path, **(env or {})})

    def call(self, cmd, **args):
        self.p.stdin.write(json.dumps({"id": 7, "cmd": cmd, "args": args}).encode() + b"\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())

    def leave(self):
        self.p.stdin.close()
        return self.p.wait(10)


def get(url, key=None):
    r = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"} if key else {})
    return urllib.request.urlopen(r, timeout=10)


def test_this_pc_from_start_to_finish(tmp_path):
    other = tmp_path / "somebody-elses-gateway"
    app = App(tmp_path / "app", {"SHANIDAR_DATA": str(other), "SHANIDAR_URL": "http://127.0.0.1:8000"})
    try:
        r = app.call("start_local")["ok"]
        assert r["url"].startswith("http://127.0.0.1:") and not r["url"].endswith(":8000") and r["can_chat"] is False
        assert app.call("start_local")["ok"]["url"] == r["url"]             # a second time changes nothing
        page = get(r["url"])
        assert "connect-src 'self'" in page.headers["Content-Security-Policy"]
        assert json.load(get(r["url"] + "/me", r["key"]))["is_admin"]
        with pytest.raises(urllib.error.HTTPError):                          # other people on this PC can't make accounts
            urllib.request.urlopen(urllib.request.Request(
                r["url"] + "/auth/signup", json.dumps({"name": "someone", "password": "long-enough"}).encode(),
                {"Content-Type": "application/json"}), timeout=10)
        s = app.call("state")["ok"]
        assert len(s["models"]) > 3 and all(m["size"] and m["license"] for m in s["models"])
        assert app.call("download", name="../evil")["ok"]["error"]
        assert not other.exists()                                            # a terminal's settings can't redirect the app
        log = (tmp_path / "app" / "helper.log").read_text(encoding="utf-8")
        assert r["key"] not in log
    finally:
        assert app.leave() == 0
    with pytest.raises(OSError):
        get(r["url"] + "/health")


def test_only_public_commands(tmp_path):
    app = App(tmp_path)
    for cmd in ("_need_shanidar", "__init__", "__class__", "nope"):
        assert "error" in app.call(cmd)
    assert app.call("model_page", name="https://evil.example")["ok"] is None
    assert app.leave() == 0


def test_sharing_needs_a_join_code_and_is_off_at_first(tmp_path):
    app = App(tmp_path)
    assert app.call("state", url="http://127.0.0.1:1")["ok"]["pc"] is None
    assert "join code" in app.call("share", url="http://127.0.0.1:1", key="k")["ok"]["error"]
    assert app.call("state", url="http://127.0.0.1:1")["ok"]["pc"] is None
    assert app.leave() == 0
