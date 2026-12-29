"""The connector: a user's machine does the file and command work for projects that lie on it."""

import json
import os
import platform
import stat
import subprocess
import threading
import time
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

import aibrain.connector as connector_module
from aibrain.connector import ConnectError, Connector
from aibrain.harness import connectors as connectors_module
from aibrain.harness.connectors import ConnectorError, Connectors
from aibrain.harness.files import FilesError, LocalFiles
from aibrain.harness.projects import ProjectError
from aibrain.harness.server import create_app
from test_harness import SseApi, anthropic_sse, finish, make_runtime

H = {"Authorization": "Bearer app-token"}


def write(folder, files):
    for path, text in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text)


@pytest.fixture
def app(vault, tmp_path, monkeypatch):
    monkeypatch.setenv("K", "sk")
    rt = make_runtime(vault, tmp_path, {"kind": "anthropic", "api_key_env": "K"})
    client = TestClient(create_app(rt, token="app-token"))
    client.rt = rt
    return client


def sender(client):
    """What the connector uses to reach the app, here without a network."""
    def send(url, path, body, token=None, timeout=60.0):
        answer = client.post(path, json=body, headers={"Authorization": f"Bearer {token}"} if token else {})
        if answer.status_code != 200:
            error = ConnectError(str(answer.json().get("detail")))
            error.status = answer.status_code
            raise error
        return answer.json()
    return send


@contextmanager
def machine(client, name="laptop", only=None):
    """A paired connector that works until the block ends. Yields its id in the app."""
    code = client.post("/api/connectors/code", headers=H).json()["code"]
    paired = sender(client)("", "/api/connector/pair", {"code": code, "name": name, "system": "TestOS", "version": 1})
    connector = Connector("http://app", paired["token"], LocalFiles(only), send=sender(client), log=lambda m: None)

    def loop():
        while not connector.stop.is_set():
            try:
                connector.step(wait=0.1)
            except ConnectError:
                return
    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    deadline = time.time() + 5
    while not client.rt.projects.connectors.online(paired["id"]) and time.time() < deadline:
        time.sleep(0.02)
    try:
        yield paired["id"]
    finally:
        connector.stop.set()
        thread.join(timeout=3)


# ------------------------------------------------------------------------ pairing

def test_pairing(tmp_path, monkeypatch):
    connectors = Connectors(tmp_path / "connectors.json")
    code = connectors.new_code()
    assert code["minutes"] == 10 and len(code["code"]) == 9 and code["code"][4] == "-"
    with pytest.raises(ConnectorError, match="wrong or has expired"):
        connectors.pair("AAAA-AAAA", "laptop")
    first = connectors.pair(code["code"].lower(), "  My   laptop ", "Linux")
    assert first["name"] == "My laptop" and len(first["token"]) > 30
    with pytest.raises(ConnectorError):
        connectors.pair(code["code"], "again")  # a code works once
    second = connectors.pair(connectors.new_code()["code"], "My laptop")
    assert second["name"] == "My laptop (2)"

    stored = json.loads((tmp_path / "connectors.json").read_text())
    assert first["token"] not in json.dumps(stored)  # only a hash is kept
    assert connectors.authenticate(first["token"]) == first["id"]
    assert connectors.authenticate("nope") is None and connectors.authenticate("") is None
    assert [(c["name"], c["system"], c["online"]) for c in connectors.list()] == [
        ("My laptop", "Linux", False), ("My laptop (2)", "", False)]
    connectors.remove(first["id"])
    assert connectors.authenticate(first["token"]) is None
    with pytest.raises(KeyError):
        connectors.remove(first["id"])

    clock = [1000.0]
    monkeypatch.setattr(connectors_module.time, "monotonic", lambda: clock[0])
    late = connectors.new_code()["code"]
    clock[0] += connectors_module.CODE_TTL + 1
    with pytest.raises(ConnectorError):
        connectors.pair(late, "late")
    open_code = connectors.new_code()["code"]
    for _ in range(connectors_module.MAX_WRONG_CODES):  # guessing withdraws every open code
        with pytest.raises(ConnectorError):
            connectors.pair("ZZZZ-ZZZZ", "guess")
    with pytest.raises(ConnectorError):
        connectors.pair(open_code, "too late")


def test_the_connector_routes_have_their_own_key(app):
    assert app.post("/api/connectors/code").status_code == 401  # asking for a code needs the app's token
    code = app.post("/api/connectors/code", headers=H).json()["code"]
    assert app.post("/api/connector/pair", json={"code": code, "name": "old", "version": 0}).status_code == 426
    assert app.post("/api/connector/pair", json={"code": "AAAA-AAAA", "name": "x", "version": 1}).status_code == 400
    paired = app.post("/api/connector/pair", json={"code": code, "name": "laptop", "version": 1}).json()
    own = {"Authorization": f"Bearer {paired['token']}"}
    assert app.post("/api/connector/poll", json={"version": 1, "wait": 0}, headers=H).status_code == 401
    assert app.post("/api/connector/poll", json={"version": 1, "wait": 0}).status_code == 401
    assert app.post("/api/connector/poll", json={"version": 1, "wait": 0}, headers=own).json() == {"jobs": []}
    assert app.get("/api/projects", headers=own).status_code == 401  # and opens nothing else in the app
    machines = app.get("/api/projects", headers=H).json()["machines"]
    assert [(m["name"], m["online"]) for m in machines] == [("laptop", True)]
    assert app.delete(f"/api/connectors/{paired['id']}", headers=H).json() == {"removed": True}
    assert app.post("/api/connector/poll", json={"version": 1, "wait": 0}, headers=own).status_code == 401
    assert app.delete(f"/api/connectors/{paired['id']}", headers=H).status_code == 404


# ------------------------------------------------------------- work on the machine

def test_file_and_command_work_is_done_on_the_machine(app, tmp_path):
    repo = tmp_path / "laptop-home" / "shop"
    write(repo, {"README.md": "# Shop\n", "src/cart.py": "TOTAL = 1\n", ".env": "SECRET=1\n"})
    with machine(app) as cid:
        files = app.rt.projects.connectors.files(cid)
        roots = [str(repo)]
        assert "README.md" in files.call("list", {"roots": roots}) and "src/" in files.call("list", {"roots": roots})
        assert "    1  TOTAL = 1" in files.call("read", {"roots": roots, "path": "src/cart.py"})
        assert "TOTAL = 2" in files.call("edit_preview", {"roots": roots, "path": "src/cart.py", "find": "1", "replace": "2"})
        assert files.call("edit", {"roots": roots, "path": "src/cart.py", "find": "1", "replace": "2"}).startswith("edited")
        assert (repo / "src" / "cart.py").read_text() == "TOTAL = 2\n"
        assert files.call("write", {"roots": roots, "path": "notes/new.txt", "content": "hi"}).startswith("created")
        assert "cart.py:1: TOTAL = 2" in files.call("search", {"roots": roots, "pattern": "TOTAL"})
        ran = files.call("run", {"roots": roots, "command": "echo from-$(basename $PWD)", "cwd": "src"})
        assert ran == "exit code 0\nfrom-src"
        for args, message in (({"roots": roots, "path": ".env"}, "looks like a secret"),
                              ({"roots": roots, "path": "../other"}, "outside the workspace folders"),
                              ({"roots": roots, "path": "nope.txt"}, "is not a file")):
            with pytest.raises(FilesError, match=message):
                files.call("read", args)
        with pytest.raises(FilesError, match="unknown operation"):
            files.call("format_disk", {})
        assert app.rt.projects.connectors.machine(cid)["system"]
    time.sleep(0.05)
    connectors = app.rt.projects.connectors
    connectors._seen[cid] -= connectors_module.ONLINE_WITHIN + 1  # as if it had been gone for a while
    with pytest.raises(FilesError, match="laptop is not connected: start `brain connect` on it"):
        connectors.files(cid).call("list", {"roots": [str(repo)]})


def test_only_limits_what_the_app_can_reach(app, tmp_path):
    shared, private = tmp_path / "shared", tmp_path / "private"
    write(shared / "app", {"a.txt": "a"})
    write(private, {"b.txt": "b"})
    with machine(app, only=[shared]) as cid:
        files = app.rt.projects.connectors.files(cid)
        assert "a.txt" in files.call("list", {"roots": [str(shared / "app")]})
        with pytest.raises(FilesError, match="outside the folders this machine shares"):
            files.call("list", {"roots": [str(private)]})
        with pytest.raises(FilesError, match="outside the folders this machine shares"):
            files.call("repo", {"folder": str(private)})
        top = files.call("browse", {})
        assert [f["path"] for f in top["folders"]] == [str(shared)]
        with pytest.raises(FilesError):
            files.call("browse", {"path": str(private)})


def test_a_slow_machine_times_out_and_late_answers_are_dropped(tmp_path):
    connectors = Connectors(tmp_path / "c.json")
    cid = connectors.pair(connectors.new_code()["code"], "laptop")["id"]
    connectors.poll(cid, wait=0)
    with pytest.raises(FilesError, match="laptop did not answer in 0s"):
        connectors.call(cid, "list", {}, timeout=0.05)
    assert connectors.poll(cid, wait=0) == []  # the abandoned job is not handed out
    connectors.result(cid, "gone", True, "late")  # nothing waits for it: ignored


# ----------------------------------------------------------- a project on a machine

def test_browsing_a_machine(app, tmp_path, monkeypatch):
    home = tmp_path / "home"
    write(home / "repos" / "kr_game", {"main.py": "x"})
    (home / "repos" / "kr_game" / ".git").mkdir()
    (home / ".cache").mkdir()
    stick = tmp_path / "usb-stick"
    write(stick / "school", {"essay.txt": "x"})
    monkeypatch.setattr("aibrain.harness.files.places", lambda: [home, stick])  # a USB stick is plugged in
    with machine(app) as cid:
        top = app.get("/api/projects/browse", params={"machine": cid}, headers=H).json()
        assert [f["path"] for f in top["folders"]] == [str(home), str(stick)] and top["path"] is None
        here = app.get("/api/projects/browse", params={"machine": cid, "path": str(home / "repos")}, headers=H).json()
        assert (here["parent"], here["can_add"]) == (str(home), True)
        assert [(f["name"], f["git"], f["project"]) for f in here["folders"]] == [("kr_game", True, None)]
        on_stick = app.get("/api/projects/browse", params={"machine": cid, "path": str(stick)}, headers=H).json()
        assert on_stick["parent"] is None and [f["name"] for f in on_stick["folders"]] == ["school"]
        gone = app.get("/api/projects/browse", params={"machine": cid, "path": str(tmp_path / "x")}, headers=H)
        assert gone.status_code == 400
    assert app.get("/api/projects/browse", params={"machine": "nope"}, headers=H).status_code == 400


def coder(project):
    return anthropic_sse([
        ([{"type": "tool_use", "id": "t1", "name": "fs_read", "input": {"path": "README.md"}},
          {"type": "tool_use", "id": "t2", "name": "fs_write", "input": {"path": "CHANGES.md", "content": "v2\n"}},
          {"type": "tool_use", "id": "t3", "name": "run_command", "input": {"command": "git status --short"}}],
         "tool_use"),
        ([{"type": "text", "text": "Wrote CHANGES.md."}], "end_turn"),
    ])


def test_a_project_on_a_connected_machine(app, tmp_path):
    repo = tmp_path / "laptop" / "shop"
    write(repo, {"README.md": "# Shop on the laptop\n"})
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "git@github.com:me/shop.git"], check=True)
    rt = app.rt
    with machine(app, name="work-laptop") as cid:
        for body, message in (({"name": "Shop", "machine": cid}, "pick the folder"),
                              ({"name": "Shop", "machine": cid, "folder": str(tmp_path / "nope")}, "is not a folder on work-laptop"),
                              ({"name": "Shop", "machine": "nope", "folder": str(repo)}, "is not connected to the app")):
            answer = app.post("/api/projects", json=body, headers=H)
            assert answer.status_code == 400 and message in answer.json()["detail"]
        made = app.post("/api/projects", json={"name": "Shop", "machine": cid, "folder": str(repo)}, headers=H).json()
        assert (made["machine"], made["machine_name"], made["offline"], made["git"]) == (cid, "work-laptop", False, True)
        assert made["remote"] == "git@github.com:me/shop.git" and made["folder"] == str(repo)
        assert app.post("/api/projects", json={"name": "Shop 2", "machine": cid, "folder": str(repo)},
                        headers=H).status_code == 400  # the same folder twice
        recipe = rt.recipes["project-shop"]
        assert recipe.machine == cid and "on work-laptop" in recipe.description

        api = SseApi(coder(repo))
        try:
            rt.settings.providers["p"].options["base_url"] = api.url
            tid = rt.new_thread("project-shop", {"access": "auto"})["id"]
            events = finish(rt.start(tid, "Add a changelog"))
        finally:
            api.close()
        results = {e["name"]: e for e in events if e["type"] == "tool_result"}
        assert "# Shop on the laptop" in results["fs_read"]["output"]
        assert not results["fs_write"]["is_error"] and (repo / "CHANGES.md").read_text() == "v2\n"
        assert "?? CHANGES.md" in results["run_command"]["output"]
        system = api.requests[0]["system"][0]["text"]
        assert f'on the user\'s computer "work-laptop", which runs {platform.system()}' in system
        assert "Commands run there in " in system
        assert "with the remote git@github.com:me/shop.git" in system
        assert "Git there uses that computer's own sign-in" in system and "GitHub is" not in system

        prompt = rt.projects.map_prompt(rt.projects.get("shop"))
        assert "2 files" in prompt or "1 files" in prompt

    # The machine goes away: the project stays, says so, and tools fail with a clear message.
    rt.projects.connectors._seen[cid] -= connectors_module.ONLINE_WITHIN + 1
    listed = app.get("/api/projects", headers=H).json()
    assert listed["projects"][0]["offline"] and not listed["machines"][0]["online"]
    with pytest.raises(ProjectError, match="work-laptop is not connected"):
        rt.map_project("shop")
    api = SseApi(coder(repo))
    try:
        rt.settings.providers["p"].options["base_url"] = api.url
        tid = rt.new_thread("project-shop", {"access": "auto"})["id"]
        events = finish(rt.start(tid, "Again"))
    finally:
        api.close()
    failed = [e for e in events if e["type"] == "tool_result"]
    assert all(e["is_error"] and "work-laptop is not connected" in e["output"] for e in failed) and len(failed) == 3


# ----------------------------------------------------------------- the program

def test_connect_command(app, tmp_path, monkeypatch, capsys):
    config = tmp_path / "cfg" / "connector.json"
    monkeypatch.setenv("BRAIN_CONNECTOR_CONFIG", str(config))
    monkeypatch.setattr(connector_module, "post", sender(app))
    ran = []
    monkeypatch.setattr(Connector, "run", lambda self: ran.append((self.url, self.token, self.files.only)) or 0)
    service = {"on": False}
    monkeypatch.setattr(connector_module, "status", lambda: "active" if service["on"] else None)
    monkeypatch.setattr(connector_module, "enable", lambda: service.update(on=True) or "the journal shows what it says")

    def disable():
        was_on, service["on"] = service["on"], False
        return was_on
    monkeypatch.setattr(connector_module, "disable", disable)

    assert connector_module.main(None, None, None, []) == 1
    assert "isn't connected to that app yet" in capsys.readouterr().err
    assert connector_module.main(None, "AAAA-AAAA", None, []) == 1
    assert "give the app's address" in capsys.readouterr().err
    assert connector_module.main("http://localhost:3000", "AAAA-AAAA", None, []) == 1
    assert "wrong or has expired" in capsys.readouterr().err

    code = app.post("/api/connectors/code", headers=H).json()["code"]
    assert connector_module.main("http://localhost:3000/", code, "desk", [tmp_path]) == 0
    err = capsys.readouterr().err
    assert 'paired as "desk"' in err and f"sharing {tmp_path} with the app" in err and "not encrypted" not in err
    saved = json.loads(config.read_text())
    assert saved["url"] == "http://localhost:3000" and saved["name"] == "desk"
    if os.name != "nt":
        assert stat.S_IMODE(config.stat().st_mode) == 0o600
    assert ran == [("http://localhost:3000", saved["token"], [tmp_path.resolve()])]

    assert connector_module.main(None, None, None, []) == 0  # later: with what was saved, the shared folder too
    assert f"sharing {tmp_path} with the app" in capsys.readouterr().err
    assert ran[-1][2] == [tmp_path.resolve()] and len(ran) == 2

    # In the background: set up with the system, and this command returns instead of staying connected.
    assert connector_module.main(None, None, None, [], background=True) == 0
    err = capsys.readouterr().err
    assert "connected in the background" in err and "End it with: brain connect --stop" in err and len(ran) == 2
    assert connector_module.main(None, None, None, []) == 0  # a second one beside it is not started
    assert "already running" in capsys.readouterr().err and len(ran) == 2
    assert connector_module.main(None, None, None, [], stop=True) == 0
    assert "is stopped and no longer starts at login" in capsys.readouterr().out
    assert connector_module.main(None, None, None, [], stop=True) == 0
    assert "no background connector was set up" in capsys.readouterr().out

    def unsupported():
        raise connector_module.AutostartError("this system has no systemd")
    monkeypatch.setattr(connector_module, "enable", unsupported)
    assert connector_module.main(None, None, None, [], background=True) == 0
    assert "Staying connected in this terminal instead." in capsys.readouterr().err and len(ran) == 3
    assert connector_module.main("http://elsewhere:3000", None, None, []) == 1  # another app: not paired there
    capsys.readouterr()
    assert connector_module.main(None, None, None, [tmp_path / "nope"]) == 1
    assert "--only" in capsys.readouterr().err
    assert connector_module.main(None, None, None, [], forget=True) == 0 and not config.exists()


def test_the_connector_gives_up_when_it_was_removed(app):
    code = app.post("/api/connectors/code", headers=H).json()["code"]
    paired = sender(app)("", "/api/connector/pair", {"code": code, "name": "laptop", "version": 1})
    said = []
    connector = Connector("http://app", paired["token"], send=sender(app), log=said.append)
    assert connector.step(wait=0) == 0
    app.rt.projects.connectors.remove(paired["id"])
    assert connector.run() == 3  # the code a background connector is not started again after
    assert "no longer paired" in said[-1]


def test_background_service_files(tmp_path, monkeypatch):
    import sys

    from aibrain import autostart
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("BRAIN_CONNECTOR_CONFIG", str(tmp_path / "my config" / "connector.json"))
    monkeypatch.setattr(autostart.platform, "system", lambda: "Linux")
    calls = []

    def run(*cmd):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "active\n", "")
    monkeypatch.setattr(autostart, "_run", run)
    monkeypatch.setattr(autostart.shutil, "which", lambda name: "/usr/bin/systemctl")
    assert autostart.status() is None
    assert "journalctl --user -u ai-brain-connector" in autostart.enable()
    unit = tmp_path / "config" / "systemd" / "user" / "ai-brain-connector.service"
    text = unit.read_text()
    exe = sys.executable.replace("\\", "\\\\")
    cfg = str(tmp_path / "my config" / "connector.json").replace("\\", "\\\\")
    assert f'ExecStart="{exe}" "-m" "aibrain.connector"' in text
    assert f'Environment="BRAIN_CONNECTOR_CONFIG={cfg}"' in text
    assert "Restart=always" in text and "RestartPreventExitStatus=3" in text and "WantedBy=default.target" in text
    assert calls == [("systemctl", "--user", "daemon-reload"),
                     ("systemctl", "--user", "enable", "--now", "ai-brain-connector.service"),
                     ("systemctl", "--user", "restart", "ai-brain-connector.service")]
    assert autostart.status() == "active"
    assert autostart.disable() and not unit.exists() and not autostart.disable()

    monkeypatch.setattr(autostart.shutil, "which", lambda name: None)
    with pytest.raises(autostart.AutostartError, match="no systemd"):
        autostart.enable()
    monkeypatch.setattr(autostart.platform, "system", lambda: "Plan9")
    with pytest.raises(autostart.AutostartError, match="isn't supported on Plan9"):
        autostart.enable()
    assert autostart.status() is None and autostart.disable() is False

    plist = autostart.plist_text("ai-brain-connector")  # macOS: well-formed, with the same command
    import xml.dom.minidom
    xml.dom.minidom.parseString(plist)
    assert "<string>aibrain.connector</string>" in plist and "<key>RunAtLoad</key><true/>" in plist


def test_local_files_places_and_repo(tmp_path):
    files = LocalFiles()
    assert files.call("machine")["home"] and files.call("browse", {})["folders"]
    assert files.call("repo", {"folder": str(tmp_path / "nope")}) == {"missing": True, "git": False}
    plain = files.call("repo", {"folder": str(tmp_path)})
    assert (plain["missing"], plain["git"], plain["commit"], plain["branch"]) == (False, False, None, None)
    assert files.call("changed_since", {"folder": str(tmp_path), "since": "; rm -rf /"}) == ""
    with pytest.raises(FilesError, match="bad arguments"):
        files.call("read", {"nonsense": 1})


def test_one_click_browser_pairing_and_downloads(app, tmp_path, monkeypatch, capsys):
    import sys

    from aibrain import autostart
    from aibrain.connector import pair_browser
    from aibrain.connector_app import run_standalone

    # 1. Request -> list pending -> approve -> claim once -> second claim fails.
    opened: list[str] = []
    config_file = tmp_path / "connector.json"
    monkeypatch.setenv("BRAIN_CONNECTOR_CONFIG", str(config_file))

    def approve_when_opened(url: str):
        opened.append(url)
        rid = url.split("?pair=")[1]
        pending = app.get("/api/connectors/requests", headers=H).json()
        assert [r["id"] for r in pending] == [rid] and "secret" not in pending[0]
        assert app.post(f"/api/connectors/requests/{rid}/approve", headers=H).status_code == 200

    cfg = pair_browser("http://app", "Work Laptop", send=sender(app),
                       open_browser=approve_when_opened, poll_interval=0.01, log=lambda m: None)
    assert cfg["name"] == "Work Laptop" and cfg["token"] and config_file.is_file()
    assert len(opened) == 1 and "/?pair=" in opened[0]
    assert app.get("/api/connectors/requests", headers=H).json() == []

    # Wrong secret and deny flow.
    req = app.post("/api/connector/request", json={"name": "Guest", "system": "Windows", "version": 1}).json()
    assert app.post("/api/connector/claim", json={"request_id": req["request_id"], "secret": "wrong"}).status_code == 400
    assert app.post(f"/api/connectors/requests/{req['request_id']}/deny", headers=H).status_code == 200
    assert app.post("/api/connector/claim", json={"request_id": req["request_id"], "secret": req["secret"]}).json() == {"status": "denied"}

    # 2. Downloads endpoint (remote GitHub Releases default + local bundled file override + traversal blocked).
    dls = app.get("/api/connectors/downloads", headers=H).json()["items"]
    assert {d["os"] for d in dls} == {"linux", "macos", "macos-intel", "windows"}
    assert all(not d["local"] for d in dls)

    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir()
    (dl_dir / "sumiq-brain-connector-linux").write_bytes(b"ELF-TEST")
    monkeypatch.setenv("BRAIN_DOWNLOADS_DIR", str(dl_dir))
    dls2 = {d["os"]: d for d in app.get("/api/connectors/downloads", headers=H).json()["items"]}
    assert dls2["linux"]["local"] is True and dls2["linux"]["url"] == "/api/connectors/download/sumiq-brain-connector-linux"
    assert app.get(dls2["linux"]["url"], headers=H).content == b"ELF-TEST"
    assert app.get("/api/connectors/download/not-allowed.bin", headers=H).status_code == 404

    # 3. Standalone binary entrypoint & frozen autostart command.
    assert run_standalone(["--version"]) == 0
    assert "protocol v1" in capsys.readouterr().out
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert autostart._command() == [sys.executable]

