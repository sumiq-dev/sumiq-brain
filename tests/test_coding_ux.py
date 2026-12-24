"""Tests for Priority 3 Coding UX:
- Live streaming command output & command cancellation (local and over the connector)
- Faster connector reconnect backoff
- Per-thread / pattern approval rules
- Repository diff & revert API (local and connected machines)
"""

import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aibrain.connector import VERSION, ConnectError, Connector
from aibrain.harness.files import FilesError, LocalFiles
from aibrain.harness.projects import Projects
from aibrain.harness.recipes import Recipe
from aibrain.harness.runtime import Runtime
from aibrain.harness.server import create_app
from aibrain.harness.store import Store
from aibrain.harness.toolbox import ApprovalBroker, Toolbox, approval_suggestion, command_prefix
from aibrain.settings import Settings


def _init_git_repo(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(folder), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(folder), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(folder), "config", "user.email", "test@example.com"], check=True)
    (folder / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(folder), "add", "app.py"], check=True)
    subprocess.run(["git", "-C", str(folder), "commit", "-q", "-m", "init"], check=True)


def test_local_run_streams_output_and_can_cancel(tmp_path):
    files = LocalFiles()
    chunks: list[str] = []
    out = files.call(
        "run",
        {"roots": [str(tmp_path)], "command": "python3 -c 'import sys,time; print(\"step1\", flush=True); time.sleep(0.2); print(\"step2\", flush=True)'"},
        on_output=chunks.append,
    )
    assert "exit code 0" in out and "step1" in out and "step2" in out
    assert "step1" in "".join(chunks) and "step2" in "".join(chunks)

    # Cancelling stops a long command quickly instead of waiting for its timeout.
    cancel = threading.Event()
    started = time.monotonic()

    def trigger():
        time.sleep(0.25)
        cancel.set()

    threading.Thread(target=trigger, daemon=True).start()
    res = files.call(
        "run",
        {"roots": [str(tmp_path)], "command": "python3 -c 'import time; print(\"boot\", flush=True); time.sleep(30)'", "timeout": 30},
        cancel=cancel,
    )
    elapsed = time.monotonic() - started
    assert res.startswith("cancelled")
    assert elapsed < 5.0


def test_connector_streams_output_and_cancels_remote_command(vault, tmp_path):
    settings = Settings.parse({"providers": {"p": {"kind": "anthropic", "api_key_env": "K"}},
                               "agents": {"default": {"provider": "p"}}})
    projects = Projects(vault, tmp_path / "ws", tmp_path / "projects.yaml")
    rt = Runtime(vault, settings, {"standard": Recipe("standard", "Standard", web=False)},
                 Store(tmp_path / "h.db"), tmp_path / "harness", projects=projects)
    client = TestClient(create_app(rt, token="tok"))
    h = {"Authorization": "Bearer tok"}

    code = client.post("/api/connectors/code", headers=h).json()["code"]
    paired = client.post("/api/connector/pair", json={"code": code, "name": "Laptop", "version": VERSION}).json()
    cid, ctok = paired["id"], paired["token"]

    def fake_send(_url, path, body, token=None, timeout=60.0):
        resp = client.post(path, json=body, headers={"Authorization": f"Bearer {token}"} if token else {})
        if resp.status_code >= 400:
            err = ConnectError(resp.text)
            err.status = resp.status_code
            raise err
        return resp.json()

    remote_root = tmp_path / "remote-repo"
    remote_root.mkdir()
    conn = Connector("http://app", ctok, LocalFiles([remote_root]), send=fake_send, log=lambda m: None)

    def poll_loop():
        while not conn.stop.is_set():
            try:
                conn.step(wait=0.2)
            except ConnectError:
                time.sleep(0.05)

    worker = threading.Thread(target=poll_loop, daemon=True)
    worker.start()
    try:
        # Wait until connector registers online.
        for _ in range(50):
            if projects.connectors.online(cid):
                break
            time.sleep(0.05)
        assert projects.connectors.online(cid)

        # 1. Live output streaming over the connector.
        chunks: list[str] = []
        rfiles = projects.connectors.files(cid)
        out = rfiles.call(
            "run",
            {"roots": [str(remote_root)], "command": "python3 -c 'import time; print(\"hi-remote\", flush=True); time.sleep(0.2); print(\"done-remote\", flush=True)'"},
            on_output=chunks.append,
        )
        assert "exit code 0" in out and "hi-remote" in out and "done-remote" in out
        assert "hi-remote" in "".join(chunks)

        # 2. Cancelling a long-running command over the connector.
        cancel = threading.Event()
        started = time.monotonic()

        def stop_soon():
            time.sleep(0.35)
            cancel.set()

        threading.Thread(target=stop_soon, daemon=True).start()
        res = rfiles.call(
            "run",
            {"roots": [str(remote_root)], "command": "python3 -c 'import time; time.sleep(30)'", "timeout": 30},
            cancel=cancel,
        )
        assert res.startswith("cancelled")
        assert time.monotonic() - started < 6.0
    finally:
        conn.stop.set()
        worker.join(timeout=2.0)


def test_connector_fast_reconnect_backoff():
    waits: list[float] = []
    attempts = [0]

    def flaky(_url, _path, _body, _token=None, timeout=60.0):
        attempts[0] += 1
        if attempts[0] <= 5:
            raise ConnectError("connection refused")
        conn.stop.set()
        return {"jobs": []}

    conn = Connector("http://app", "tok", LocalFiles(), send=flaky, log=lambda m: None)
    orig_wait = conn.stop.wait

    def record_wait(delay=None):
        if delay is not None:
            waits.append(delay)
        return orig_wait(0.001)

    conn.stop.wait = record_wait  # type: ignore[method-assign]
    assert conn.run() == 0
    # Starts at 0.5s and caps at 5.0s instead of 30s.
    assert waits == [0.5, 1.0, 2.0, 4.0, 5.0]


def test_command_prefix_and_per_thread_approvals(vault, tmp_path):
    assert command_prefix("pytest -q tests/test_a.py") == "pytest"
    assert command_prefix("git commit -m 'hi'") == "git commit"
    assert command_prefix("docker compose up -d") == "docker compose up"
    assert command_prefix("python -m pytest -q") == "python -m pytest"
    assert command_prefix("pytest && rm -rf /") is None
    assert approval_suggestion("fs_edit", {"path": "a.py"})["kind"] == "writes"
    assert approval_suggestion("run_command", {"command": "pytest -q"})["prefix"] == "pytest"
    assert approval_suggestion("run_command", {"command": "pytest; echo hi"}) is None

    events: list[dict] = []
    broker = ApprovalBroker()
    remembered: dict = {}
    rec = Recipe("dev", "Dev", files=True, shell=True, workspaces=[tmp_path], approve_writes=True, shell_allow=[])

    def emit(ev: dict):
        events.append(ev)
        if ev["type"] == "approval_request":
            # Approve and remember every first-time approval request.
            threading.Thread(target=broker.resolve, args=(ev["approval_id"], True, True)).start()

    tb = Toolbox(vault, rec, "agent:test", emit, broker, thread_approvals=remembered)

    # First write prompts once and remembers writes for the thread.
    _, err = tb.call("fs_write", {"path": "a.txt", "content": "one"})
    assert not err and remembered.get("writes") is True
    # Second write and edit run with no approval prompt.
    _, err = tb.call("fs_write", {"path": "b.txt", "content": "two"})
    assert not err
    _, err = tb.call("fs_edit", {"path": "a.txt", "find": "one", "replace": "ONE"})
    assert not err
    assert sum(1 for e in events if e["type"] == "approval_request") == 1

    # First `echo` prompts once and remembers `echo` prefix.
    _, err = tb.call("run_command", {"command": "echo first"})
    assert not err and "echo" in remembered.get("commands", [])
    # Second `echo` runs without prompting.
    _, err = tb.call("run_command", {"command": "echo second"})
    assert not err
    assert sum(1 for e in events if e["type"] == "approval_request") == 2

    # Shell metacharacters STILL require approval even when `echo` is remembered.
    _, err = tb.call("run_command", {"command": "echo hi && echo bye"})
    assert not err
    assert sum(1 for e in events if e["type"] == "approval_request") == 3


def test_repo_changes_diff_and_revert_api(vault, tmp_path):
    ws = tmp_path / "ws"
    repo = ws / "demo"
    _init_git_repo(repo)

    settings = Settings.parse({"providers": {"p": {"kind": "anthropic", "api_key_env": "K"}},
                               "agents": {"default": {"provider": "p"}}})
    projects = Projects(vault, ws, tmp_path / "projects.yaml")
    rt = Runtime(vault, settings, {"standard": Recipe("standard", "Standard", web=False)},
                 Store(tmp_path / "h.db"), tmp_path / "harness", projects=projects)
    rt.add_project("Demo", folder="demo")
    client = TestClient(create_app(rt, token="tok"))
    h = {"Authorization": "Bearer tok"}

    # Clean repo initially.
    clean = client.get("/api/projects/demo/changes", headers=h).json()
    assert clean == {"git": True, "branch": clean["branch"], "files": []}

    # Modify tracked file and add untracked file.
    (repo / "app.py").write_text("x = 2\ny = 3\n", encoding="utf-8")
    (repo / "new.txt").write_text("hello\nworld\n", encoding="utf-8")

    changed = client.get("/api/projects/demo/changes", headers=h).json()
    by_path = {f["path"]: f for f in changed["files"]}
    assert set(by_path) == {"app.py", "new.txt"}
    assert by_path["app.py"]["status"] == "modified" and by_path["app.py"]["added"] == 2
    assert by_path["new.txt"]["status"] == "untracked" and by_path["new.txt"]["added"] == 2

    # Diffs for modified and untracked files.
    diff_app = client.get("/api/projects/demo/diff", params={"path": "app.py"}, headers=h).json()["diff"]
    assert "-x = 1" in diff_app and "+x = 2" in diff_app
    diff_new = client.get("/api/projects/demo/diff", params={"path": "new.txt"}, headers=h).json()["diff"]
    assert "+hello" in diff_new and "+world" in diff_new

    # Secrets and path escapes are refused.
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    assert client.get("/api/projects/demo/diff", params={"path": ".env"}, headers=h).status_code == 400
    assert client.get("/api/projects/demo/diff", params={"path": "../escape"}, headers=h).status_code == 400
    (repo / ".env").unlink()

    # Revert a single untracked file.
    rev1 = client.post("/api/projects/demo/revert", json={"path": "new.txt"}, headers=h).json()
    assert rev1["reverted"] == ["new.txt"] and not (repo / "new.txt").exists()
    assert (repo / "app.py").read_text(encoding="utf-8") == "x = 2\ny = 3\n"

    # Revert all remaining changes.
    rev2 = client.post("/api/projects/demo/revert", json={}, headers=h).json()
    assert rev2["reverted"] == ["app.py"]
    assert (repo / "app.py").read_text(encoding="utf-8") == "x = 1\n"
    assert client.get("/api/projects/demo/changes", headers=h).json()["files"] == []

    # LocalFiles refuses revert on non-git folder.
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(FilesError, match="not a git repository"):
        LocalFiles().call("repo_revert", {"folder": str(plain)})
