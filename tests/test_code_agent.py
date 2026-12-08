"""`shanidar code`: tool sandboxing, exact-match edits, approval prompts, and a scripted model loop."""
import io
import json
import os
import sys

import httpx
import pytest

from shanidar.cli import code


def ui(answers: str = ""):
    return code.UI(out=io.StringIO(), inp=io.StringIO(answers))


@pytest.fixture
def proj(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "app.py").write_text("def add(a, b):\n    return a - b\n\nprint(add(2, 3))\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "util.py").write_text("X = 1\nX = 1\n", encoding="utf-8")
    (root / ".env").write_text("TOKEN=secret\n")
    (root / "server.key").write_text("KEY\n")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("[core]\n")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "x.js").write_text("x\n")
    (tmp_path / "outside.txt").write_text("private\n")
    return root


# ---- sandboxing -------------------------------------------------------------------------------------------------

def test_paths_outside_the_folder_are_refused(proj):
    ws = code.Workspace(proj, ui())
    for p in ("../outside.txt", str(proj.parent / "outside.txt"), "src/../../outside.txt"):
        assert ws.call("read_file", {"path": p}).startswith("refused:")
    assert ws.call("list_files", {"path": ".."}).startswith("refused:")
    assert ws.call("write_file", {"path": "../evil.py", "content": "x"}).startswith("refused:")
    assert not (proj.parent / "evil.py").exists()


def test_symlinks_out_of_the_folder_are_not_followed(proj):
    try:
        os.symlink(proj.parent / "outside.txt", proj / "link.txt")
        os.symlink(proj.parent, proj / "linkdir", target_is_directory=True)
    except OSError:
        pytest.skip("this OS/user cannot create symlinks")
    ws = code.Workspace(proj, ui())
    assert ws.call("read_file", {"path": "link.txt"}).startswith("refused:")
    assert ws.call("read_file", {"path": "linkdir/outside.txt"}).startswith("refused:")
    listing = ws.call("list_files", {})
    assert "link.txt" not in listing and "linkdir" not in listing
    assert "private" not in ws.call("search", {"pattern": "private"})


def test_secret_and_tool_folders_are_hidden_unless_named(proj):
    ws = code.Workspace(proj, ui())
    listing = ws.call("list_files", {})
    assert "app.py" in listing and "src/util.py" in listing
    for hidden in (".env", "server.key", ".git/config", "node_modules/x.js"):
        assert hidden not in listing
    assert ws.call("read_file", {"path": ".env"}).startswith("refused:")
    assert ws.call("read_file", {"path": "server.key"}).startswith("refused:")
    assert ws.call("read_file", {"path": ".git/config"}).startswith("refused:")
    assert "secret" not in ws.call("search", {"pattern": "secret|KEY"})
    ws.named = "please check my .env file"
    assert "TOKEN=secret" in ws.call("read_file", {"path": ".env"})
    assert ws.call("read_file", {"path": "server.key"}).startswith("refused:")  # not named


def test_read_and_search(proj):
    ws = code.Workspace(proj, ui())
    assert "    2      return a - b" in ws.call("read_file", {"path": "app.py"})
    assert ws.call("read_file", {"path": "app.py", "offset": 4, "limit": 1}).strip() == "4  print(add(2, 3))"
    assert ws.call("search", {"pattern": r"return a", "glob": "*.py"}) == "app.py:2:     return a - b"
    assert ws.call("search", {"pattern": "("}).startswith("refused: bad regular")


# ---- edits and approvals ----------------------------------------------------------------------------------------

def test_edit_file_needs_an_exact_unique_match(proj):
    ws = code.Workspace(proj, ui("y\n"))
    assert "not found" in ws.call("edit_file", {"path": "app.py", "old_string": "return a-b", "new_string": "x"})
    assert "appears 2 times" in ws.call("edit_file", {"path": "src/util.py", "old_string": "X = 1",
                                                        "new_string": "X = 2"})
    assert ws.call("edit_file", {"path": "app.py", "old_string": "return a - b",
                                 "new_string": "return a + b"}) == "edited app.py"
    assert "return a + b" in (proj / "app.py").read_text()
    assert "-    return a - b" in ws.ui.out.getvalue() and "+    return a + b" in ws.ui.out.getvalue()


def test_rejected_change_and_command_do_nothing(proj):
    ws = code.Workspace(proj, ui("n\n\nno\n"))
    r = ws.call("edit_file", {"path": "app.py", "old_string": "a - b", "new_string": "a + b"})
    assert r.startswith("refused:") and "a - b" in (proj / "app.py").read_text()
    assert ws.call("write_file", {"path": "new.py", "content": "x"}).startswith("refused:")  # empty answer = no
    assert not (proj / "new.py").exists()
    r = ws.call("run_command", {"command": "echo hacked > pwned.txt"})
    assert r.startswith("refused:") and not (proj / "pwned.txt").exists()
    # end of input also means no
    assert ws.call("run_command", {"command": "echo hi"}).startswith("refused:")


def test_run_command_with_approval_timeout_and_truncation(proj, monkeypatch):
    ws = code.Workspace(proj, ui("y\ny\ny\n"))
    r = ws.call("run_command", {"command": f'"{sys.executable}" app.py'})
    assert r.startswith("exit code: 0") and "-1" in r
    r = ws.call("run_command", {"command": f'"{sys.executable}" -c "import time; time.sleep(5)"', "timeout": 1})
    assert "timed out after 1s" in r
    monkeypatch.setattr(code, "MAX_OUTPUT", 200)
    r = ws.call("run_command", {"command": f'"{sys.executable}" -c "print(\'x\' * 5000)"'})
    assert "characters cut" in r and len(r) < 400


def test_offpc_model_needs_one_confirmation_and_read_approval(proj):
    u = ui("n\n")
    with pytest.raises(SystemExit):
        code.Session(None, "community/llama3.1:8b", proj, u)
    assert "WARNING" in u.out.getvalue()
    s = code.Session(None, "openai/gpt-4o-mini", proj, ui("y\nn\ny\n"))   # confirm once, then per read
    assert s.ws.confirm_reads
    assert s.ws.call("read_file", {"path": "app.py"}).startswith("refused:")
    assert "return a - b" in s.ws.call("read_file", {"path": "app.py"})
    assert s.set_model("community/x")       # already confirmed this session: no second question
    s2 = code.Session(None, "openai/gpt-4o-mini", proj, ui("y\n"), yes_reads=True)
    assert "return a - b" in s2.ws.call("read_file", {"path": "app.py"})
    s3 = code.Session(None, "local/qwen2.5-coder:7b", proj, ui(""))       # local: no questions at all
    assert not s3.ws.confirm_reads and "WARNING" not in s3.ui.out.getvalue()


# ---- scripted model: read -> edit -> run -> done -----------------------------------------------------------------

def sse(*chunks):
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


def tool_chunk(i, name, args, split=False):
    a = json.dumps(args)
    parts = [a[:5], a[5:]] if split else [a]   # arguments may arrive in pieces
    out = [{"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": f"call_{i}", "type": "function",
                                                               "function": {"name": name, "arguments": parts[0]}}]}}]}]
    out += [{"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": p}}]}}]}
            for p in parts[1:]]
    out.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
    return out


def test_scripted_model_reads_edits_runs_and_finishes(proj):
    script = [
        tool_chunk(1, "read_file", {"path": "app.py"}, split=True),
        tool_chunk(2, "edit_file", {"path": "app.py", "old_string": "return a - b", "new_string": "return a + b"}),
        tool_chunk(3, "run_command", {"command": f'"{sys.executable}" app.py'}),
        [{"choices": [{"index": 0, "delta": {"content": "Fixed: add() "}}]},
         {"choices": [{"index": 0, "delta": {"content": "now adds."}, "finish_reason": "stop"}]}],
    ]
    seen = []

    def model(request: httpx.Request):
        body = json.loads(request.content)
        seen.append(body)
        assert body["stream"] and body["model"] == "local/qwen2.5-coder:7b"
        assert {t["function"]["name"] for t in body["tools"]} >= {"read_file", "edit_file", "run_command"}
        return sse(*script[len(seen) - 1])

    http = httpx.Client(base_url="http://coord", transport=httpx.MockTransport(model))
    u = ui("y\ny\n")   # approve the edit, approve the command
    code.run(http, "local/qwen2.5-coder:7b", "app.py prints the wrong answer, fix it", root=proj, ui=u)
    assert "return a + b" in (proj / "app.py").read_text()
    out = u.out.getvalue()
    assert "Fixed: add() now adds." in out and "(exit 0)" in out
    msgs = seen[-1]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "tool", "assistant", "tool",
                                         "assistant", "tool"]
    assert "return a - b" in msgs[3]["content"] and msgs[3]["tool_call_id"] == "call_1"
    assert msgs[5]["content"] == "edited app.py"
    assert msgs[7]["content"].startswith("exit code: 0") and "5" in msgs[7]["content"]


def test_gateway_error_is_shown_not_raised(proj):
    http = httpx.Client(base_url="http://coord", transport=httpx.MockTransport(
        lambda r: httpx.Response(404, json={"error": {"message": "model 'nope' is not on any of your PCs"}})))
    u = ui()
    code.run(http, "local/nope", "hi", root=proj, ui=u)
    assert "error: 404: model 'nope' is not on any of your PCs" in u.out.getvalue()


def test_repl_commands(proj):
    http = httpx.Client(base_url="http://coord", transport=httpx.MockTransport(
        lambda r: sse({"choices": [{"index": 0, "delta": {"content": "hello"}, "finish_reason": "stop"}]})))
    u = ui("hi\n/model local/gemma3:4b\n/clear\n/exit\nnot reached\n")
    s = code.Session(http, "local/qwen2.5-coder:7b", proj, u)
    s.repl()
    out = u.out.getvalue()
    assert "hello" in out and "model: local/gemma3:4b" in out and "conversation cleared" in out
    assert s.model == "local/gemma3:4b" and len(s.messages) == 1


def test_cli_wiring(proj, monkeypatch):
    from shanidar.cli import main as cli
    got = {}
    monkeypatch.setattr(code, "run", lambda http, model, prompt, yes_reads: got.update(
        model=model, prompt=prompt, yes_reads=yes_reads))
    cli.main(["--key", "k", "code", "--model", "local/x", "-p", "fix it", "--yes-reads"])
    assert got == {"model": "local/x", "prompt": "fix it", "yes_reads": True}


def test_tool_call_written_as_json_text_is_accepted():
    assert code.text_tool_calls('{"name": "read_file", "arguments": {"path": "a.py"}}') == [
        {"name": "read_file", "arguments": '{"path": "a.py"}'}]
    two = '```json\n{"name": "list_files", "arguments": {}}\n{"name": "search", "parameters": {"pattern": "x"}}\n```'
    assert [c["name"] for c in code.text_tool_calls(two)] == ["list_files", "search"]
    assert code.text_tool_calls('{"name": "rm_rf", "arguments": {}}') == []          # not one of our tools
    assert code.text_tool_calls('Use {"name": "read_file"} like this') == []        # prose stays prose
    assert code.text_tool_calls('{"name": "read_file", "arguments": {}} and then') == []


def test_batch_mixing_reads_and_changes_runs_only_the_reads(proj):
    """read + edit + run in one step: the model hasn't seen the file yet, so only the read runs."""
    batch = {"choices": [{"index": 0, "delta": {"tool_calls": [
        {"index": i, "id": f"c{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
        for i, (n, a) in enumerate([("read_file", {"path": "app.py"}),
                                    ("edit_file", {"path": "app.py", "old_string": "a - b", "new_string": "a + b"}),
                                    ("run_command", {"command": "echo hi"})])]}, "finish_reason": "tool_calls"}]}
    bad_edit_then_run = {"choices": [{"index": 0, "delta": {"tool_calls": [
        {"index": i, "id": f"d{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
        for i, (n, a) in enumerate([("edit_file", {"path": "app.py", "old_string": "nope", "new_string": "x"}),
                                    ("run_command", {"command": "echo hi"})])]}, "finish_reason": "tool_calls"}]}
    script = [[batch], [bad_edit_then_run], [{"choices": [{"index": 0, "delta": {"content": "ok"}}]}]]
    seen = []

    def model(request):
        seen.append(json.loads(request.content))
        return sse(*script[len(seen) - 1])

    u = ui("y\ny\n")
    code.run(httpx.Client(base_url="http://c", transport=httpx.MockTransport(model)), "local/m", "fix", root=proj, ui=u)
    tools = [m["content"] for m in seen[-1]["messages"] if m["role"] == "tool"]
    assert "return a - b" in tools[0] and tools[1].startswith("skipped: look at") and tools[2].startswith("skipped:")
    assert tools[3].startswith("refused: old_string was not found") and "earlier call" in tools[4]
    assert "a - b" in (proj / "app.py").read_text() and "run it?" not in u.out.getvalue()


def test_explanation_then_json_tool_call_at_the_end():
    prose, calls = code.split_text_tool_calls(
        'The bug is on line 5.\n\nI\'ll fix it.\n\n{"name": "edit_file", "arguments": {"path": "a.py", '
        '"old_string": "x", "new_string": "y"}}')
    assert prose == "The bug is on line 5.\n\nI'll fix it." and calls[0]["name"] == "edit_file"
    prose, calls = code.split_text_tool_calls('Example:\n{"name": "read_file"}\nthat is how.')
    assert calls == [] and prose.startswith("Example")      # JSON in the middle of prose is not a call


def test_stray_closing_bracket_after_json_call_is_tolerated():
    prose, calls = code.split_text_tool_calls(
        'Fix:\n```json\n{"name": "edit_file", "arguments": {"path": "s.py", "old_string": "a", "new_string": "b"}}}\n```')
    assert prose == "Fix:" and calls[0]["name"] == "edit_file"
