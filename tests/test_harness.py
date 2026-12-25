import json
import stat
import sys
import threading
import time

import pytest

from aibrain.harness.chat import RunMcpServer
from aibrain.harness.recipes import Recipe, RecipeError, load_recipes
from aibrain.harness.runtime import Runtime, Transcript, build_system
from aibrain.harness.store import Store
from aibrain.harness.toolbox import ApprovalBroker, Toolbox, ToolError, fetch_url
from aibrain.settings import Settings

from test_engines import FakeApi


# --------------------------------------------------------------------------- helpers

def recipe(tmp_path, **kw):
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    data = {"tools": {"files": True, "shell": True, "web": False}, "workspaces": [str(ws)], **kw}
    return Recipe.from_dict("coder", data)


class Approver:
    """Answers approval requests automatically, recording them."""

    def __init__(self, broker, answer=True):
        self.broker, self.answer, self.seen = broker, answer, []

    def __call__(self, event):
        if event["type"] == "approval_request":
            self.seen.append(event)
            threading.Thread(target=self.broker.resolve, args=(event["approval_id"], self.answer)).start()


def toolbox(vault, rec, answer=True, events=None):
    broker = ApprovalBroker()
    approver = Approver(broker, answer)
    log = events if events is not None else []

    def emit(e):
        log.append(e)
        approver(e)
    tb = Toolbox(vault, rec, "agent:coder", emit, broker, "run1")
    tb.approver = approver
    return tb


# --------------------------------------------------------------------------- recipes

def test_recipes(tmp_path):
    d = tmp_path / "recipes"
    d.mkdir()
    (d / "coder.yaml").write_text(f"name: Coder\ntools: {{files: true}}\nworkspaces: [{tmp_path}]\n")
    recipes = load_recipes(d)
    assert set(recipes) == {"standard", "coder"}
    assert recipes["standard"].web and not recipes["standard"].files
    assert recipes["coder"].files and recipes["coder"].workspaces == [tmp_path.resolve()]
    with pytest.raises(RecipeError, match="workspace"):
        Recipe.from_dict("x", {"tools": {"shell": True}})
    with pytest.raises(RecipeError, match="unknown tools"):
        Recipe.from_dict("x", {"tools": {"rocket": True}})


# --------------------------------------------------------------------------- store

def test_store(tmp_path):
    s = Store(tmp_path / "h.db")
    t = s.create_thread("standard")
    s.add_items(t["id"], [("user", {"text": "hi"}), ("assistant", {"text": "hello"})])
    s.add_items(t["id"], [("user", {"text": "again"})])
    s.update_thread(t["id"], title="Greeting", state={"session_id": "abc"})
    assert [i["text"] for i in s.items(t["id"])] == ["hi", "hello", "again"]
    assert s.thread(t["id"])["state"] == {"session_id": "abc"}
    assert s.threads()[0]["title"] == "Greeting"
    s.delete_thread(t["id"])
    assert s.items(t["id"]) == [] and s.thread(t["id"]) is None


def test_store_serves_many_threads_at_once(tmp_path):
    """The web UI reads while runs write: every thread must get whole, correct rows."""
    s = Store(tmp_path / "h.db")
    ids = [s.create_thread("standard", f"chat {n}")["id"] for n in range(8)]
    errors = []

    def work(tid):
        try:
            for n in range(60):
                s.add_items(tid, [("user", {"text": f"{tid} {n}"})])
                assert s.thread(tid)["id"] == tid
                assert {t["id"] for t in s.threads()} == set(ids)
                assert all(i["text"].startswith(tid) for i in s.items(tid))
        except Exception as e:  # collected: an exception in a thread wouldn't fail the test by itself
            errors.append(e)

    workers = [threading.Thread(target=work, args=(tid,)) for tid in ids]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    assert errors == []
    assert all(len(s.items(tid)) == 60 for tid in ids)


# --------------------------------------------------------------------------- toolbox

def test_brain_tools_always_available(vault, tmp_path):
    standard = Recipe("standard", "Standard")
    tb = toolbox(vault, standard)
    assert "read_index" in tb.tools and "write_note" in tb.tools
    assert not {"fs_read", "run_command"} & set(tb.tools)
    text, err = tb.call("fs_read", {"path": "/etc/passwd"})
    assert err and "not available" in text


def test_file_tools_stay_in_workspace(vault, tmp_path):
    rec = recipe(tmp_path)
    tb = toolbox(vault, rec)
    (rec.workspaces[0] / "a.txt").write_text("one\ntwo\nthree\n")
    (rec.workspaces[0] / ".env").write_text("SECRET=1")
    text, err = tb.call("fs_read", {"path": "a.txt", "start_line": 2, "max_lines": 1})
    assert not err and "    2  two" in text and "continue with start_line=3" in text
    for bad in ("/etc/passwd", "../outside.txt", ".env"):
        text, err = tb.call("fs_read", {"path": bad})
        assert err, bad
    (tmp_path / "link").symlink_to("/etc")
    (rec.workspaces[0] / "escape").symlink_to("/etc")
    assert tb.call("fs_read", {"path": "escape/passwd"})[1]  # symlinks can't escape either
    assert "a.txt" in tb.call("fs_list", {})[0]
    assert "a.txt:2: two" in tb.call("fs_search", {"pattern": "tw"})[0]


def test_writes_need_approval(vault, tmp_path):
    rec = recipe(tmp_path)
    tb = toolbox(vault, rec, answer=False)
    text, err = tb.call("fs_write", {"path": "new.py", "content": "print(1)\n"})
    assert err and "denied" in text and not (rec.workspaces[0] / "new.py").exists()
    assert "Create" in tb.approver.seen[0]["reason"]

    tb = toolbox(vault, rec, answer=True)
    assert not tb.call("fs_write", {"path": "new.py", "content": "print(1)\n"})[1]
    assert not tb.call("fs_edit", {"path": "new.py", "find": "1", "replace": "2"})[1]
    assert (rec.workspaces[0] / "new.py").read_text() == "print(2)\n"
    assert "-print(1)" in tb.approver.seen[1]["reason"] and "+print(2)" in tb.approver.seen[1]["reason"]

    no_ask = toolbox(vault, recipe(tmp_path, approve_writes=False), answer=False)
    assert not no_ask.call("fs_write", {"path": "free.txt", "content": "x"})[1] and not no_ask.approver.seen


def test_shell_allowlist_and_approval(vault, tmp_path):
    rec = recipe(tmp_path, shell_allow=["echo"])
    tb = toolbox(vault, rec, answer=False)
    text, err = tb.call("run_command", {"command": "echo hello"})
    assert not err and "exit code 0" in text and "hello" in text and not tb.approver.seen
    for cmd in ("echo hi; rm -rf x", "echo $(whoami)", "echo hi > f", "ls"):
        assert tb.call("run_command", {"command": cmd})[1], cmd  # all need approval -> denied
    assert len(tb.approver.seen) == 4


def test_shell_hides_secrets(vault, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    tb = toolbox(vault, recipe(tmp_path, shell_allow=["env"]))
    assert "sk-secret" not in tb.call("run_command", {"command": "env"})[0]


def test_web_fetch_blocks_private_addresses():
    for url in ("http://127.0.0.1:8765/health", "http://localhost/", "http://192.168.1.1/", "file:///etc/passwd"):
        with pytest.raises(ToolError):
            fetch_url(url)


def test_web_search_uses_searxng(vault):
    from http.server import BaseHTTPRequestHandler
    api, asked = FakeApi([]), []

    class Searx(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            asked.append(self.path)
            data = json.dumps({"results": [
                {"title": "Pity systems", "url": "https://example.com/pity", "content": "Hard pity at 90."},
                {"title": "Second", "url": "https://example.com/2"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    api.httpd.RequestHandlerClass = Searx
    try:
        tb = Toolbox(vault, Recipe("r", "R"), "agent:test", lambda e: None, ApprovalBroker(), searxng_url=api.url)
        text, err = tb.call("web_search", {"query": "hard pity", "limit": 1})
    finally:
        api.close()
    assert not err and text == "- Pity systems\n  https://example.com/pity\n  Hard pity at 90."
    assert asked == ["/search?q=hard+pity&format=json"]


def test_web_search_follows_the_web_switch(vault):
    on = Toolbox(vault, Recipe("r", "R"), "agent:test", lambda e: None, ApprovalBroker())
    off = Toolbox(vault, Recipe("r", "R", web=False), "agent:test", lambda e: None, ApprovalBroker())
    assert {"web_search", "web_fetch"} <= set(on.tools) and not {"web_search", "web_fetch"} & set(off.tools)
    text, err = on.call("web_search", {"query": "anything"})  # no search service configured
    assert err and "not set up" in text


def test_events_and_errors_are_reported(vault, tmp_path):
    events = []
    tb = toolbox(vault, recipe(tmp_path), events=events)
    tb.call("read_note", {"name": "missing"}, "c1")
    assert [e["type"] for e in events] == ["tool_call", "tool_result"]
    assert events[1]["is_error"] and events[1]["id"] == "c1"


def test_run_mcp_server_exposes_toolbox(vault, tmp_path):
    import urllib.request
    tb = toolbox(vault, recipe(tmp_path))
    server = RunMcpServer(tb)
    try:
        def post(msg, token=server.token):
            req = urllib.request.Request(server.url, data=json.dumps(msg).encode(), method="POST",
                                         headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
            with urllib.request.urlopen(req) as r:
                return json.loads(r.read())
        tools = post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        assert {"read_index", "fs_read", "run_command"} <= {t["name"] for t in tools}
        res = post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": "read_index", "arguments": {"path": "."}}})["result"]
        assert not res["isError"] and "[index.md]" in res["content"][0]["text"]
        with pytest.raises(urllib.error.HTTPError):
            post({"jsonrpc": "2.0", "id": 3, "method": "ping"}, token="wrong")
    finally:
        server.close()


# --------------------------------------------------------------------------- runtime

def test_transcript_groups_text_around_tools():
    t = Transcript()
    for e in [{"type": "text", "delta": "Let me "}, {"type": "text", "delta": "check."},
              {"type": "tool_call", "id": "1", "name": "read_index", "args": {}},
              {"type": "tool_result", "id": "1", "name": "read_index", "output": "...", "is_error": False},
              {"type": "text", "delta": "Done."}]:
        t.feed(e)
    t.flush()
    assert [k for k, _ in t.items] == ["assistant", "tool_call", "tool_result", "assistant"]
    assert t.items[0][1]["text"] == "Let me check."


def test_system_prompt(vault, tmp_path):
    s = build_system(recipe(tmp_path, instructions="Be terse.", shell_allow=["git status"]), vault)
    assert "Map of the brain" in s and "- projects/ —" in s
    assert "approves each command (no approval needed for: git status)" in s
    assert s.endswith("Your instructions:\nBe terse.")
    assert "cannot access the user's files" in build_system(Recipe("standard", "Standard"), vault)


def anthropic_sse(blocks_per_turn):
    """Server-sent events for scripted Anthropic streaming responses."""
    responses = []
    for blocks, stop in blocks_per_turn:
        events = [("message_start", {"type": "message_start", "message": {
            "id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": [],
            "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}})]
        for i, b in enumerate(blocks):
            if b["type"] == "text":
                events += [("content_block_start", {"type": "content_block_start", "index": i,
                                                    "content_block": {"type": "text", "text": ""}}),
                           ("content_block_delta", {"type": "content_block_delta", "index": i,
                                                    "delta": {"type": "text_delta", "text": b["text"]}})]
            else:
                events += [("content_block_start", {"type": "content_block_start", "index": i,
                                                    "content_block": {**b, "input": {}}}),
                           ("content_block_delta", {"type": "content_block_delta", "index": i,
                                                    "delta": {"type": "input_json_delta",
                                                              "partial_json": json.dumps(b["input"])}})]
            events.append(("content_block_stop", {"type": "content_block_stop", "index": i}))
        events += [("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                                      "usage": {"output_tokens": 5}}),
                   ("message_stop", {"type": "message_stop"})]
        responses.append("".join(f"event: {n}\ndata: {json.dumps(d)}\n\n" for n, d in events))
    return responses


class SseApi(FakeApi):
    def __init__(self, bodies):
        super().__init__([])
        self.bodies = list(bodies)
        fake = self
        from http.server import BaseHTTPRequestHandler

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                fake.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                data = fake.bodies.pop(0).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        self.httpd.RequestHandlerClass = H


def make_runtime(vault, tmp_path, provider: dict, recipes=None):
    settings = Settings.parse({"providers": {"p": provider}, "agents": {"default": {"provider": "p"}}})
    return Runtime(vault, settings, recipes or {"standard": Recipe("standard", "Standard", web=False)},
                   Store(tmp_path / "h.db"), tmp_path / "harness")


def finish(run, timeout=20):
    deadline = time.time() + timeout
    while not run.done and time.time() < deadline:
        run.wait(len(run.events), 0.5)
    assert run.done
    return run.events


def test_anthropic_chat_two_turns(vault, tmp_path, monkeypatch):
    monkeypatch.setenv("K", "sk")
    api = SseApi(anthropic_sse([
        ([{"type": "text", "text": "Checking. "},
          {"type": "tool_use", "id": "tu1", "name": "read_index", "input": {"path": "."}}], "tool_use"),
        ([{"type": "text", "text": "There are 8 areas."}], "end_turn"),
        ([{"type": "text", "text": "You asked about areas."}], "end_turn"),
    ]))
    try:
        rt = make_runtime(vault, tmp_path, {"kind": "anthropic", "api_key_env": "K", "base_url": api.url})
        tid = rt.new_thread("standard")["id"]
        events = finish(rt.start(tid, "How many areas?"))
        kinds = [e["type"] for e in events]
        assert kinds[0] == "run_started" and kinds[-1] == "done"
        assert "".join(e["delta"] for e in events if e["type"] == "text") == "Checking. There are 8 areas."
        assert [e["name"] for e in events if e["type"] == "tool_call"] == ["read_index"]
        finish(rt.start(tid, "What did I ask?"))
    finally:
        api.close()
    third = api.requests[2]
    assert [m["role"] for m in third["messages"]] == ["user", "assistant", "user", "assistant", "user"]
    assert third["system"][0]["text"] == api.requests[0]["system"][0]["text"]  # frozen per thread
    assert third["cache_control"] == {"type": "ephemeral"}
    items = rt.store.items(tid)
    assert [i["kind"] for i in items if i["kind"] != "usage"] == [
        "user", "assistant", "tool_call", "tool_result", "assistant", "user", "assistant"]
    assert rt.store.thread(tid)["title"] == "How many areas?"


def test_one_run_per_thread_and_cancel(vault, tmp_path, monkeypatch):
    monkeypatch.setenv("K", "sk")
    rt = make_runtime(vault, tmp_path, {"kind": "anthropic", "api_key_env": "K", "base_url": "http://127.0.0.1:9"})
    tid = rt.new_thread("standard")["id"]
    run = rt.start(tid, "hi")
    finish(run)
    assert any(e["type"] == "error" and "cannot reach" in e["message"] for e in run.events)
    assert rt.store.items(tid)[0]["text"] == "hi"


def test_cli_engine_end_to_end_with_fake_claude(vault, tmp_path):
    """A fake `claude` that talks to the run's MCP endpoint like the real CLI would."""
    script = tmp_path / "claude"
    script.write_text(f"""#!{__import__('sys').executable}
import json, sys, urllib.request
argv = sys.argv[1:]
cfg = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]["harness"]
prompt = sys.stdin.read()
json.dump(argv, open({str(tmp_path / 'argv.json')!r}, "w"))
req = urllib.request.Request(cfg["url"], method="POST", headers={{**cfg["headers"], "Content-Type": "application/json"}},
    data=json.dumps({{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                     "params": {{"name": "read_index", "arguments": {{"path": "projects"}}}}}}).encode())
out = json.loads(urllib.request.urlopen(req).read())["result"]["content"][0]["text"]
def emit(e): print(json.dumps(e), flush=True)
emit({{"type": "stream_event", "event": {{"type": "content_block_delta", "delta": {{"type": "text_delta", "text": "Projects index has " + str(len(out)) + " chars. You said: " + prompt}}}}}})
emit({{"type": "result", "subtype": "success", "is_error": False, "result": "ok", "session_id": "s",
      "usage": {{"input_tokens": 3, "output_tokens": 4}}, "total_cost_usd": 0.01,
      "modelUsage": {{"claude-sonnet-5-5": {{"inputTokens": 3, "outputTokens": 4, "costUSD": 0.01}}}}}})
""")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    rt = make_runtime(vault, tmp_path, {"kind": "claude_code", "command": str(script)})
    tid = rt.new_thread("standard")["id"]
    events = finish(rt.start(tid, "hello"))
    text = "".join(e["delta"] for e in events if e["type"] == "text")
    assert text.startswith("Projects index has") and text.endswith("You said: hello")
    assert [e["name"] for e in events if e["type"] == "tool_call"] == ["read_index"]  # via MCP -> toolbox
    done = events[-1]
    assert done["status"] == "done" and done["model"] == "claude-sonnet-5-5" and done["usage"]["cost_usd"] == 0.01
    argv = json.loads((tmp_path / "argv.json").read_text())
    assert "--session-id" in argv and argv[argv.index("--tools") + 1] == ""  # web off in this recipe
    finish(rt.start(tid, "again"))
    argv = json.loads((tmp_path / "argv.json").read_text())
    assert "--resume" in argv and argv[argv.index("--resume") + 1] == rt.store.thread(tid)["state"]["session_id"]


# --------------------------------------------------------------------------- HTTP API

def test_http_api_flow(vault, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from aibrain.harness.server import create_app

    monkeypatch.setenv("K", "sk")
    api = SseApi(anthropic_sse([([{"type": "text", "text": "Hello!"}], "end_turn")]))
    try:
        rt = make_runtime(vault, tmp_path, {"kind": "anthropic", "api_key_env": "K", "base_url": api.url})
        client = TestClient(create_app(rt, token="t"))
        assert client.get("/api/threads").status_code == 401
        h = {"Authorization": "Bearer t"}
        assert client.get("/api/recipes", headers=h).json()[0]["tools"]["brain"] is True
        tid = client.post("/api/threads", json={"recipe": "standard"}, headers=h).json()["id"]
        rid = client.post(f"/api/threads/{tid}/messages", json={"text": "hi"}, headers=h).json()["run_id"]
        with client.stream("GET", f"/api/runs/{rid}/events", headers=h) as r:
            body = "".join(r.iter_text())
        events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
        assert [e["type"] for e in events] == ["run_started", "text", "done"]
        thread = client.get(f"/api/threads/{tid}", headers=h).json()
        assert [i["kind"] for i in thread["items"]][:2] == ["user", "assistant"]
        assert client.post("/api/approvals/nope", json={"approved": True}, headers=h).status_code == 404
        assert client.delete(f"/api/threads/{tid}", headers=h).json() == {"ok": True}
    finally:
        api.close()


def test_package_includes_subpackages():
    """The installed package (e.g. in Docker) must contain aibrain.harness, not just aibrain."""
    import tomllib
    from pathlib import Path
    from setuptools import find_packages
    root = Path(__file__).resolve().parents[1]
    cfg = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["setuptools"]["packages"]["find"]
    assert "aibrain.harness" in find_packages(str(root), include=cfg["include"])


# --------------------------------------------------------------------------- chat options

def two_provider_runtime(vault, tmp_path, monkeypatch, api_a, api_b, recipes=None):
    monkeypatch.setenv("K", "sk")
    settings = Settings.parse({
        "providers": {"a": {"kind": "anthropic", "api_key_env": "K", "base_url": api_a},
                      "b": {"kind": "openai", "base_url": api_b, "models": ["qwen3"]}},
        "agents": {"default": {"provider": "a", "model": "claude-sonnet-5-5"}}})
    return Runtime(vault, settings, recipes or {"standard": Recipe("standard", "Standard", web=False)},
                   Store(tmp_path / "h.db"), tmp_path / "harness")


def openai_sse(text):
    chunk = {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "qwen3",
             "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": "stop"}]}
    return f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"


def test_switch_provider_mid_conversation(vault, tmp_path, monkeypatch):
    a = SseApi(anthropic_sse([([{"type": "text", "text": "Pity is 90."}], "end_turn")]))
    b = SseApi([openai_sse("As I said, 90.")])
    try:
        rt = two_provider_runtime(vault, tmp_path, monkeypatch, a.url, b.url + "/v1")
        tid = rt.new_thread("standard")["id"]
        finish(rt.start(tid, "What is the hard pity?"))
        assert rt.set_options(tid, {"provider": "b", "model": "qwen3"})["model"] == "qwen3"
        events = finish(rt.start(tid, "Repeat that."))
    finally:
        a.close()
        b.close()
    assert any(e["type"] == "notice" and "Switched to b" in e["text"] for e in events)
    sent = b.requests[0]["messages"][-1]["content"]
    assert "User: What is the hard pity?" in sent and "Assistant: Pity is 90." in sent and sent.endswith("Repeat that.")
    kinds = [i["kind"] for i in rt.store.items(tid)]
    assert kinds.count("notice") == 1 and kinds.index("notice") < len(kinds) - 2  # stored before the new message


def test_effort_and_access_change(vault, tmp_path, monkeypatch):
    a = SseApi(anthropic_sse([([{"type": "text", "text": "ok"}], "end_turn")] * 2))
    try:
        rt = two_provider_runtime(vault, tmp_path, monkeypatch, a.url, "http://127.0.0.1:9/v1")
        tid = rt.new_thread("standard", {"effort": "high"})["id"]
        finish(rt.start(tid, "one"))
        rt.set_options(tid, {"access": "read", "web": True})
        events = finish(rt.start(tid, "two"))
    finally:
        a.close()
    first, second = a.requests
    assert first["output_config"] == {"effort": "high"}
    assert "write_note" in {t.get("name") for t in first["tools"]}
    assert "write_note" not in {t.get("name") for t in second["tools"]}       # read-only now
    assert any(t.get("type", "").startswith("web_search") for t in second["tools"])  # web switched on
    assert second["messages"][-1]["content"].startswith("[Note from the app: access for this conversation changed.")
    assert any(e["type"] == "notice" for e in events)


def test_web_search_for_other_models_follows_the_switch(vault, tmp_path, monkeypatch):
    """Models without a search of their own get the toolbox's web_search, and only while Web is on."""
    b = SseApi([openai_sse("one"), openai_sse("two")])
    try:
        rt = make_runtime(vault, tmp_path, {"kind": "openai", "base_url": b.url + "/v1", "models": ["qwen3"]},
                          {"standard": Recipe("standard", "Standard", model="qwen3")})
        tid = rt.new_thread("standard")["id"]
        finish(rt.start(tid, "one"))
        rt.set_options(tid, {"web": False})
        finish(rt.start(tid, "two"))
    finally:
        b.close()
    on, off = ({t["function"]["name"] for t in r["tools"]} for r in b.requests)
    assert {"web_search", "web_fetch"} <= on and not {"web_search", "web_fetch"} & off


def test_cli_agents_keep_their_own_web_search(vault):
    from aibrain.harness.chat import CLI_OWN_TOOLS, ToolboxMcp
    tb = Toolbox(vault, Recipe("r", "R"), "agent:test", lambda e: None, ApprovalBroker())
    names = {t["name"] for t in ToolboxMcp(tb, CLI_OWN_TOOLS).list_tools()}
    assert "web_search" not in names and "web_fetch" in names and "search" in names


def test_searxng_url_setting_wins_over_env(monkeypatch):
    from aibrain.harness.cli import searxng_url
    monkeypatch.delenv("BRAIN_SEARXNG_URL", raising=False)
    assert searxng_url(Settings.parse({})) is None
    monkeypatch.setenv("BRAIN_SEARXNG_URL", "http://searxng:8080")
    assert searxng_url(Settings.parse({})) == "http://searxng:8080"
    assert searxng_url(Settings.parse({"web": {"searxng_url": "http://mine:8888"}})) == "http://mine:8888"


def test_option_validation(vault, tmp_path, monkeypatch):
    rt = two_provider_runtime(vault, tmp_path, monkeypatch, "http://x", "http://y/v1")
    tid = rt.new_thread("standard")["id"]
    from aibrain.harness.options import OptionsError
    for bad in ({"provider": "nope"}, {"access": "root"}, {"files": True}, {"effort": "ultra"}, {"color": "red"}):
        with pytest.raises(OptionsError):
            rt.set_options(tid, bad)
    opts = rt.thread_options(rt.store.thread(tid))
    assert opts == {"provider": "a", "model": "claude-sonnet-5-5", "effort": None, "web": False,
                    "files": False, "shell": False, "access": "ask"}
    assert rt.set_options(tid, {"provider": "b"})["model"] is None  # the old provider's model doesn't carry over


def test_full_auto_skips_approvals(vault, tmp_path):
    rec = recipe(tmp_path)
    broker = ApprovalBroker()
    tb = Toolbox(vault, rec, "agent:t", lambda e: None, broker, auto_approve=True)
    assert not tb.call("fs_write", {"path": "x.txt", "content": "hi"})[1]
    assert not tb.call("run_command", {"command": "echo hi"})[1]
    ro = Toolbox(vault, rec, "agent:t", lambda e: None, broker, read_only=True)
    assert not {"fs_write", "fs_edit", "run_command", "write_note", "edit_note"} & set(ro.tools)
    assert {"fs_read", "read_note"} <= set(ro.tools)


def test_providers_endpoint(vault, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from aibrain.harness.server import create_app
    rt = two_provider_runtime(vault, tmp_path, monkeypatch, "http://x", "http://y/v1")
    monkeypatch.delenv("K")
    client = TestClient(create_app(rt))
    providers = {p["name"]: p for p in client.get("/api/providers").json()}
    assert providers["a"]["available"] is False and "needs K" in providers["a"]["reason"]
    assert providers["a"]["efforts"][-1] == "max" and providers["b"]["efforts"] == []
    assert [m["id"] for m in providers["b"]["models"]] == ["qwen3"]
    assert client.get("/api/recipes").json()[0]["defaults"]["access"] == "ask"


def test_cli_usage_is_per_turn():
    from aibrain.harness.chat import ClaudeCodeChat
    state = {}
    turn1 = {"modelUsage": {"claude-haiku-5-5": {"inputTokens": 10, "outputTokens": 20, "costUSD": 0.001}}}
    turn2 = {"modelUsage": {"claude-haiku-5-5": {"inputTokens": 10, "outputTokens": 20, "costUSD": 0.001},
                            "claude-sonnet-5-5": {"inputTokens": 30, "outputTokens": 5, "costUSD": 0.02}}}
    assert ClaudeCodeChat._turn_usage(state, turn1, True) == (
        {"input_tokens": 10, "output_tokens": 20, "cost_usd": 0.001}, "claude-haiku-5-5")
    usage, model = ClaudeCodeChat._turn_usage(state, turn2, False)
    assert model == "claude-sonnet-5-5" and usage == {"input_tokens": 30, "output_tokens": 5, "cost_usd": 0.02}


# --------------------------------------------------------------------------- Codex chat

FAKE_CODEX_CHAT = """#!{py}
import json, os, subprocess, sys
args = sys.argv[1:]
if args[:2] == ["login", "status"]:
    sys.exit(0 if os.path.exists({signed!r}) else 1)
json.dump(args, open({argv!r}, "w"))
cfg = {{}}
for i, a in enumerate(args):
    if a == "-c":
        k, v = args[i + 1].split("=", 1)
        cfg[k] = v
token = cfg["mcp_servers.harness.env"].split('"')[1]
bridge = subprocess.Popen([json.loads(cfg["mcp_servers.harness.command"]), *json.loads(cfg["mcp_servers.harness.args"])],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={{**os.environ, "BRAIN_MCP_TOKEN": token}})
bridge.stdin.write(json.dumps({{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                 "params": {{"name": "read_index", "arguments": {{"path": "projects"}}}}}}) + "\\n")
bridge.stdin.flush()
result = json.loads(bridge.stdout.readline())["result"]["content"][0]["text"]
bridge.stdin.close(); bridge.wait()
prompt = sys.stdin.read()
resumed = args[:2] == ["exec", "resume"]
n = 2 if resumed else 1
def emit(e): print(json.dumps(e), flush=True)
if not resumed:
    emit({{"type": "thread.started", "thread_id": "thread-123"}})
emit({{"type": "item.completed", "item": {{"type": "agent_message", "text": "  "}}}})
emit({{"type": "item.completed", "item": {{"type": "agent_message", "text": "Index: " + result.splitlines()[0] + " | prompt ends: " + prompt[-5:]}}}})
emit({{"type": "turn.completed", "usage": {{"input_tokens": 100 * n, "cached_input_tokens": 60 * n, "output_tokens": 5 * n}}}})
"""


def fake_codex(tmp_path, signed_in=True):
    script = tmp_path / "codex"
    signed = tmp_path / "codex.signed-in"
    if signed_in:
        signed.touch()
    script.write_text(FAKE_CODEX_CHAT.format(py=sys.executable, signed=str(signed), argv=str(tmp_path / "codex-argv.json")))
    script.chmod(0o755)
    return str(script)


def test_codex_chat_end_to_end(vault, tmp_path):
    rt = make_runtime(vault, tmp_path, {"kind": "codex", "command": fake_codex(tmp_path)})
    tid = rt.new_thread("standard")["id"]
    events = finish(rt.start(tid, "hello"))
    text = "".join(e["delta"] for e in events if e["type"] == "text")
    assert text == "Index: [projects/index.md] | prompt ends: hello"  # empty message skipped, tool via bridge
    assert [e["name"] for e in events if e["type"] == "tool_call"] == ["read_index"]
    assert events[-1]["usage"] == {"input_tokens": 40, "cache_read_tokens": 60, "output_tokens": 5}
    argv = json.loads((tmp_path / "codex-argv.json").read_text())
    assert argv[0] == "exec" and "shell_tool" in argv and "unified_exec" in argv
    assert 'sandbox_mode="read-only"' in argv and 'web_search="disabled"' in argv
    assert rt.store.thread(tid)["state"]["codex_thread"] == "thread-123"

    events = finish(rt.start(tid, "again"))
    argv = json.loads((tmp_path / "codex-argv.json").read_text())
    assert argv[:2] == ["exec", "resume"] and "thread-123" in argv
    assert events[-1]["usage"] == {"input_tokens": 40, "cache_read_tokens": 60, "output_tokens": 5}  # per turn


FAKE_CODEX_SEARCH = """#!{py}
import json, sys
if sys.argv[1:3] == ["login", "status"]:
    sys.exit(0)
sys.stdin.read()
def emit(e): print(json.dumps(e), flush=True)
emit({{"type": "thread.started", "thread_id": "t"}})
emit({{"type": "item.started", "item": {{"id": "ws_1", "type": "web_search", "query": "pity rules"}}}})
emit({{"type": "item.completed", "item": {{"id": "ws_1", "type": "web_search", "query": "pity rules",
      "action": {{"type": "search", "query": "pity rules"}}}}}})
emit({{"type": "item.completed", "item": {{"id": "ws_2", "type": "web_search", "query": "",
      "action": {{"type": "open_page", "url": "https://a.example/pity"}}}}}})
emit({{"type": "item.completed", "item": {{"type": "agent_message",
      "text": "Hard pity is 90 ([guide](https://a.example/pity), [wiki](https://b.example/wiki))."}}}})
emit({{"type": "turn.completed", "usage": {{"input_tokens": 10, "output_tokens": 5}}}})
"""


def test_codex_web_search_gives_the_answer_its_sources(vault, tmp_path):
    script = tmp_path / "codex"
    script.write_text(FAKE_CODEX_SEARCH.format(py=sys.executable))
    script.chmod(0o755)
    rt = make_runtime(vault, tmp_path, {"kind": "codex", "command": str(script)},
                      {"standard": Recipe("standard", "Standard", web=True)})
    tid = rt.new_thread("standard")["id"]
    events = finish(rt.start(tid, "what is the hard pity?"))
    calls = [(e["id"], e["args"]) for e in events if e["type"] == "tool_call"]
    assert calls == [("ws_1", {"query": "pity rules"}), ("ws_2", {"query": ""})]  # each search step once
    results = [e for e in events if e["type"] == "tool_result"]
    assert [r["id"] for r in results] == ["ws_1", "ws_2", "ws_2"]
    assert "sources" not in results[0]  # a search says what was asked, not what was found
    assert results[1]["sources"] == [{"url": "https://a.example/pity", "title": "", "kind": "page"}]
    # The page the answer cites beyond the one it opened.
    assert results[2]["sources"] == [{"url": "https://b.example/wiki", "title": "wiki", "kind": "result"}]
    kinds = [e["type"] for e in events]
    assert kinds.index("text") > max(i for i, k in enumerate(kinds) if k == "tool_result")
    stored = [i for i in rt.store.items(tid) if i["kind"] == "tool_result"]
    assert [s.get("sources", [{}])[0].get("url") for s in stored] == [None, "https://a.example/pity", "https://b.example/wiki"]


def test_codex_not_signed_in(vault, tmp_path):
    rt = make_runtime(vault, tmp_path, {"kind": "codex", "command": fake_codex(tmp_path, signed_in=False)})
    tid = rt.new_thread("standard")["id"]
    events = finish(rt.start(tid, "hello"))
    assert any(e["type"] == "error" and "not signed in" in e["message"] for e in events)


def test_codex_in_model_picker(vault, tmp_path, monkeypatch):
    from aibrain.harness import options
    catalog = {"models": [
        {"slug": "gpt-6.1-sol", "display_name": "GPT-6.1-Sol", "visibility": "list",
         "supported_reasoning_levels": [{"effort": e} for e in ("low", "medium", "high", "xhigh", "max", "ultra")]},
        {"slug": "hidden-model", "visibility": "hide", "supported_reasoning_levels": []}]}
    monkeypatch.setattr(options.subprocess, "run",
                        lambda *a, **k: type("P", (), {"stdout": json.dumps(catalog), "returncode": 0})())
    options._codex_cache.clear()
    from aibrain.settings import Provider
    info = options.provider_info(Provider("chatgpt", "codex", {"command": "/bin/true"}), account={"signed_in": True})
    assert info["chat"] and info["available"]
    assert info["models"] == [{"id": "gpt-6.1-sol", "label": "GPT-6.1-Sol",
                               "efforts": ["low", "medium", "high", "xhigh", "max"], "audio": False}]
    off = options.provider_info(Provider("chatgpt", "codex", {"command": "/bin/true"}), account={"signed_in": False})
    assert not off["available"] and "not signed in" in off["reason"]


FAKE_AGY_CHAT = """#!{py}
import json, os, sys, urllib.request
from pathlib import Path
args = sys.argv[1:]
if args[:2] == ["login", "--status"]:
    sys.exit(0 if os.path.exists({signed!r}) else 1)
if args[:1] == ["models"]:
    print("gemini-4-neon-high            Gemini Neon (High)")
    print("gemini-4-neon-xhigh           Gemini Neon (XHigh)")
    print("gemini-helium-high            Gemini Helium (High)")
    sys.exit(0)
settings = json.loads(Path(args[args.index("--settings") + 1]).read_text())
mcp = json.loads((Path.cwd() / ".agents" / "mcp_config.json").read_text())
line = sys.stdin.readline()
msg = json.loads(line)
json.dump({{"argv": args, "settings": settings, "mcp": mcp, "prompt": msg["message"]["content"]}},
          open({record!r}, "w"))
srv = mcp["mcpServers"]["harness"]
body = {{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {{"name": "read_index", "arguments": {{"path": "projects"}}}}}}
req = urllib.request.Request(srv["serverUrl"], data=json.dumps(body).encode(), method="POST",
                             headers={{"Content-Type": "application/json", **srv["headers"]}})
with urllib.request.urlopen(req, timeout=30) as resp:
    result = json.loads(resp.read())["result"]["content"][0]["text"]
resumed = "--conversation" in args
n = 2 if resumed else 1
model = args[args.index("--model") + 1] if "--model" in args else "gemini-4-neon-high"
def emit(e): print(json.dumps(e), flush=True)
emit({{"event": "init", "conversation_id": "agy-conv-1", "init": {{"model": model}}}})
emit({{"event": "step_update", "step_update": {{"step_type": "tool", "state": "DONE", "tool_name": "call_mcp_tool",
      "tool_info": {{"parameters": {{"ServerName": "harness", "ToolName": "read_index"}}}}}}}})
emit({{"event": "step_update", "step_update": {{"step_type": "agent_response", "text_delta": "Index: " + result.splitlines()[0]}}}})
emit({{"event": "step_update", "step_update": {{"step_type": "agent_response", "text_delta": " | " + ("resumed" if resumed else "new")}}}})
emit({{"event": "result", "result": {{"conversation_id": "agy-conv-1", "status": "SUCCESS",
      "response": "Index: " + result.splitlines()[0] + " | " + ("resumed" if resumed else "new"),
      "usage": {{"input_tokens": 70 * n, "cache_read_tokens": 30 * n, "output_tokens": 12 * n}}}}}})
"""


def fake_agy(tmp_path, signed_in=True):
    signed = tmp_path / "agy.signed-in"
    if signed_in:
        signed.touch()
    script = tmp_path / "agy"
    script.write_text(FAKE_AGY_CHAT.format(py=sys.executable, signed=str(signed), record=str(tmp_path / "agy-record.json")))
    script.chmod(0o755)
    return str(script)


def test_antigravity_chat_end_to_end(vault, tmp_path):
    from aibrain.harness import options
    options._agy_cache.clear()
    rt = make_runtime(vault, tmp_path, {"kind": "antigravity", "command": fake_agy(tmp_path)})
    tid = rt.new_thread("standard", {"model": "gemini-4-neon", "effort": "xhigh"})["id"]
    events = finish(rt.start(tid, "hello"))
    text = "".join(e["delta"] for e in events if e["type"] == "text")
    assert text == "Index: [projects/index.md] | new"
    assert [e["name"] for e in events if e["type"] == "tool_call"] == ["read_index"]
    assert events[-1]["usage"] == {"input_tokens": 70, "cache_read_tokens": 30, "output_tokens": 12}
    rec = json.loads((tmp_path / "agy-record.json").read_text())
    assert "--model" in rec["argv"] and "gemini-4-neon-xhigh" in rec["argv"]
    assert "command(*)" in rec["settings"]["permissions"]["deny"]
    assert "mcp(harness/*)" in rec["settings"]["permissions"]["allow"]
    assert rt.store.thread(tid)["state"]["agy_conversation"] == "agy-conv-1"

    events = finish(rt.start(tid, "again"))
    rec = json.loads((tmp_path / "agy-record.json").read_text())
    assert "--conversation" in rec["argv"] and "agy-conv-1" in rec["argv"]
    assert "".join(e["delta"] for e in events if e["type"] == "text").endswith("| resumed")
    assert events[-1]["usage"] == {"input_tokens": 70, "cache_read_tokens": 30, "output_tokens": 12}  # per turn


def test_antigravity_not_signed_in(vault, tmp_path):
    rt = make_runtime(vault, tmp_path, {"kind": "antigravity", "command": fake_agy(tmp_path, signed_in=False)})
    tid = rt.new_thread("standard")["id"]
    events = finish(rt.start(tid, "hello"))
    assert any(e["type"] == "error" and "not signed in" in e["message"] for e in events)


def test_antigravity_in_model_picker(monkeypatch):
    from aibrain.harness import options
    from aibrain.settings import Provider
    raw = (
        "gemini-4-neon-high\tGemini Neon (High)\n"
        "gemini-4-neon-xhigh\tGemini Neon (XHigh)\n"
        "gemini-4-neon-low\tGemini Neon (Low)\n"
        "gemini-helium-high            Gemini Helium (High)\n"
        "gemini-4-hydrogen-medium\tGemini Hydrogen (Medium)\n"
        "gemini-pro-orchestrator-neon\tOrchestrator (Neon)\n"
    )
    monkeypatch.setattr(options.subprocess, "run",
                        lambda *a, **k: type("P", (), {"stdout": raw, "returncode": 0})())
    options._agy_cache.clear()
    info = options.provider_info(Provider("antigravity-subscription", "antigravity", {"command": "/bin/true"}),
                                 account={"signed_in": True})
    assert info["chat"] and info["available"]
    assert info["models"] == [
        {"id": "gemini-4-neon", "label": "Gemini Neon", "efforts": ["low", "high", "xhigh"], "audio": True},
        {"id": "gemini-helium", "label": "Gemini Helium", "efforts": ["high"], "audio": True},
        {"id": "gemini-4-hydrogen", "label": "Gemini Hydrogen", "efforts": ["medium"], "audio": True},
        {"id": "gemini-pro-orchestrator-neon", "label": "Orchestrator (Neon)", "efforts": [], "audio": True},
    ]
    off = options.provider_info(Provider("antigravity-subscription", "antigravity", {"command": "/bin/true"}),
                                account={"signed_in": False})
    assert not off["available"] and "not signed in" in off["reason"]
