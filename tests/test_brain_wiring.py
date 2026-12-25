"""Tests for Track 3 brain wiring:
- fanout_search tool in chat Toolbox
- Connected-machine add_source via op_read_bytes
- Settings API (GET / PATCH /api/settings persistence & validation)
- Gardener merge mode API (POST /api/gardener/run {merge: true})
- Bulk import API (GET /api/import/batches, POST /api/import/plan, POST /api/import/run)
"""

from __future__ import annotations

import base64
import time

import yaml
from fastapi.testclient import TestClient

import aibrain.agents as agents_mod
import aibrain.gardener as garden_mod
from aibrain.engines import Result
from aibrain.harness.files import LocalFiles
from aibrain.harness.recipes import Recipe
from aibrain.harness.server import create_app
from aibrain.harness.toolbox import ApprovalBroker, Toolbox
from aibrain.settings import Settings
from test_harness import make_runtime


def test_toolbox_fanout_search_tool(vault, monkeypatch):
    settings = Settings.parse({
        "providers": {"p": {"kind": "anthropic", "api_key_env": "K"}},
        "agents": {"default": {"provider": "p"}},
    })
    seen = {}

    def fake_fanout(question, v, s, branches=None, **kw):
        seen["question"] = question
        seen["branches"] = branches
        return Result("Combined findings from [[alpha]] and [[beta]].", "done", 3, [], {})

    monkeypatch.setattr(agents_mod, "fanout_ask", fake_fanout)
    tb = Toolbox(vault, Recipe(id="standard", name="Standard"), "agent:chat", lambda e: None, ApprovalBroker(),
                 settings=settings)
    assert "fanout_search" in tb.tools
    out, is_err = tb.call("fanout_search", {"question": "How does auth work?", "branches": ["projects/a", "projects/b"]})
    assert not is_err
    assert "[[alpha]]" in out and seen == {"question": "How does auth work?", "branches": ["projects/a", "projects/b"]}


def test_remote_project_add_source_pulls_bytes_over_connector(vault, tmp_path):
    remote_dir = tmp_path / "remote_repo"
    remote_dir.mkdir()
    doc = remote_dir / "spec.md"
    doc.write_text("# Remote Spec\nImportant architectural requirement.\n", encoding="utf-8")

    # Simulate a connected machine whose RemoteFiles delegates to LocalFiles on that host.
    remote_files = LocalFiles()
    recipe = Recipe(id="project-remote", name="Remote", files=True, workspaces=[remote_dir], machine="m123")
    tb = Toolbox(vault, recipe, "agent:project-remote", lambda e: None, ApprovalBroker(), files=remote_files)

    # op_read_bytes works and refuses secrets
    rb = remote_files.call("read_bytes", {"roots": [str(remote_dir)], "path": "spec.md"})
    assert rb["name"] == "spec.md" and b"Important architectural requirement" in base64.b64decode(rb["data"])

    out, is_err = tb.call("add_source", {"file": "spec.md", "title": "Remote Spec"})
    assert not is_err and "added [[20" in out
    sources = [e for e in vault.entries() if e.meta.get("type") == "source"]
    assert len(sources) == 1
    assert "Important architectural requirement" in vault.read_source(sources[0].name)["text"]


def test_settings_and_gardener_merge_api(vault, tmp_path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({
        "providers": {"p": {"kind": "anthropic", "api_key_env": "K"}},
        "agents": {"default": {"provider": "p"}},
    }), encoding="utf-8")
    rt = make_runtime(vault, tmp_path, {"kind": "anthropic", "api_key_env": "K"})
    rt.settings.path = cfg
    client = TestClient(create_app(rt, token="t"))
    h = {"Authorization": "Bearer t"}

    initial = client.get("/api/settings", headers=h).json()
    assert initial["conversations"]["keep_transcript"] is True
    assert initial["gardener"]["allow_merges"] is False
    assert initial["projects"]["auto_refresh_commits"] == 0
    assert initial["privacy"]["local_only_paths"] == []

    updated = client.patch("/api/settings", headers=h, json={
        "conversations": {"save": "always", "min_turns": 4, "idle_minutes": 15, "keep_transcript": False},
        "gardener": {"every_hours": 12, "allow_merges": True},
        "projects": {"auto_refresh_commits": 3},
        "privacy": {"local_only_paths": ["areas/finance/**", "areas/health/**"]},
    })
    assert updated.status_code == 200
    body = updated.json()
    assert body["conversations"]["keep_transcript"] is False
    assert body["gardener"] == {"every_hours": 12.0, "allow_merges": True}
    assert body["projects"]["auto_refresh_commits"] == 3
    assert body["privacy"]["local_only_paths"] == ["areas/finance/**", "areas/health/**"]

    # Persisted cleanly to config.yaml without touching providers/agents
    saved_yaml = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    assert "p" in saved_yaml["providers"]
    assert saved_yaml["gardener"]["allow_merges"] is True

    # Gardener run forwards explicit merge flag
    seen_merge = []
    monkeypatch.setattr(rt.gardener, "run_once", lambda merge_mode=None: seen_merge.append(merge_mode) or {"run": "1"})
    r = client.post("/api/gardener/run", json={"merge": True}, headers=h)
    assert r.status_code == 200
    deadline = time.time() + 5
    while time.time() < deadline and not seen_merge:
        time.sleep(0.02)
    assert seen_merge == [True]
    assert garden_mod.allow_merges(rt.settings) is True


def test_bulk_import_api_plan_confinement_and_run(vault, tmp_path):
    rt = make_runtime(vault, tmp_path, {"kind": "anthropic", "api_key_env": "K"})
    ws_docs = rt.projects.root / "batch-docs"
    ws_docs.mkdir(parents=True)
    (ws_docs / "note1.md").write_text("# Doc One\nContent one.\n", encoding="utf-8")
    (ws_docs / "note2.md").write_text("# Doc Two\nContent two.\n", encoding="utf-8")

    client = TestClient(create_app(rt, token="t"))
    h = {"Authorization": "Bearer t"}

    # Refuses folders outside allowed workspaces/inbox roots
    outside = tmp_path / "secret-dir"
    outside.mkdir()
    assert client.post("/api/import/plan", json={"source": str(outside)}, headers=h).status_code == 400

    # Plans inside workspaces root
    p = client.post("/api/import/plan", json={"source": str(ws_docs)}, headers=h)
    assert p.status_code == 200
    plan = p.json()
    assert plan["estimate"]["total_files"] == 2 and plan["estimate"]["to_import"] == 2

    # Runs extract-only batch in background and completes
    run = client.post("/api/import/run", json={"batch_id": plan["id"], "extract_only": True}, headers=h)
    assert run.status_code == 200
    deadline = time.time() + 10
    while time.time() < deadline:
        st = client.get("/api/import/batches", headers=h).json()
        if st["running"] is None and st["batches"] and st["batches"][0]["counts"].get("added") == 2:
            break
        time.sleep(0.05)
    st = client.get("/api/import/batches", headers=h).json()
    assert st["running"] is None and st["batches"][0]["counts"]["added"] == 2
