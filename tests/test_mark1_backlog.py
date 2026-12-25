"""Tests for Mark 1+ capabilities:
- Granular filing controls (single-note undo + keep_transcript: false)
- Navigator fan-out across branches
- Full gardener (move_folder, remove_folder, merge_notes, tiny folders, miss log, contradictions)
- Bulk import with cost estimates and resumable batches
- Media extractors (audio/video transcription + optional vision image description)
- Coding conveniences (git commit/push API + automatic code-map refresh threshold)
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

import aibrain.extractors as extractors
import aibrain.gardener as garden
import aibrain.librarian as libmod
from aibrain import misses, review
from aibrain.agents import fanout_ask
from aibrain.bulk import BulkImporter, list_batches
from aibrain.cli import main as cli_main
from aibrain.engines import Result
from aibrain.gardener import Gardener, possible_contradictions, tiny_folders
from aibrain.harness.projects import Projects
from aibrain.harness.server import create_app
from aibrain.librarian import Librarian
from aibrain.settings import Settings
from aibrain.tools import Context, call
from test_harness import make_runtime

SETTINGS = Settings.parse({
    "providers": {
        "anthropic": {"kind": "anthropic", "api_key_env": "K"},
        "local": {"kind": "openai", "base_url": "http://127.0.0.1:11434/v1"},
    },
    "agents": {"default": {"provider": "anthropic", "model": "claude-haiku-4-5"}},
})


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


def _init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.name", "Tester")
    _git(path, "config", "user.email", "tester@example.com")
    (path / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-q", "-m", "Initial commit")
    return path


# ------------------------------------------------ 1. Granular filing & keep_transcript

def test_single_note_undo_leaves_other_filed_notes(vault, monkeypatch):
    with vault.transaction("agent:chat", "save conversation"):
        saved = vault.save_conversation("Architecture review", "## User\nDiscuss A and B\n## Assistant\nDecided A and B.\n")
    name = saved["name"]

    def fake_librarian(role, prompt, vault, settings, provider=None, model=None, import_roots=None, job=""):
        ctx = Context(actor="agent:librarian", job=job)
        call(vault, "write_note", {
            "path": "topics/note-a.md", "title": "Note A", "summary": "Decision A.",
            "body": f"Decision A from [[{name}]].", "sources": [name],
        }, ctx)
        call(vault, "write_note", {
            "path": "topics/note-b.md", "title": "Note B", "summary": "Decision B.",
            "body": f"Decision B from [[{name}]].", "sources": [name],
        }, ctx)
        call(vault, "edit_note", {
            "name": name, "summary": "Reviewed A and B.", "status": "current",
            "find": "Summary pending.", "replace": "Filed into [[note-a]] and [[note-b]].",
        }, ctx)
        return Result("Filed 2 notes.", "done", 2, [], {})

    monkeypatch.setattr(libmod, "run_agent", fake_librarian)
    assert Librarian(vault, SETTINGS).file_source(name).status == "filed"
    assert len(review.changes(vault, name)) == 2

    res = review.undo_note(vault, name, "topics/note-a.md")
    assert res == {"restored": ["topics/note-a.md"], "skipped": []}
    assert not (vault.root / "topics" / "note-a.md").exists()
    assert (vault.root / "topics" / "note-b.md").is_file()
    # Synced source notes reflect only note-b now
    assert vault.entry(vault.resolve(name)).meta["notes"] == ["[[note-b]]"]


def test_keep_transcript_false_removes_transcript_after_filing(vault, monkeypatch):
    cfg = Settings.parse({
        "providers": {"anthropic": {"kind": "anthropic", "api_key_env": "K"}},
        "agents": {"default": {"provider": "anthropic"}},
        "conversations": {"save": "ask", "keep_transcript": False},
    })
    with vault.transaction("agent:chat", "save conversation"):
        saved = vault.save_conversation("Private chat", "## User\nSecret notes\n## Assistant\nDistilled.\n",
                                        keep_transcript=False)
    name = saved["name"]
    folder = vault.abs(vault.parent(saved["path"]))
    assert (folder / "transcript.md").is_file()

    def fake_librarian(role, prompt, vault, settings, provider=None, model=None, import_roots=None, job=""):
        ctx = Context(actor="agent:librarian", job=job)
        call(vault, "write_note", {
            "path": "topics/distilled-fact.md", "title": "Distilled Fact", "summary": "Key fact.",
            "body": f"Fact from [[{name}]].", "sources": [name],
        }, ctx)
        call(vault, "edit_note", {
            "name": name, "summary": "Distilled summary.", "status": "current",
            "find": "Summary pending.", "replace": "Distilled into [[distilled-fact]].",
        }, ctx)
        return Result("Done.", "done", 1, [], {})

    monkeypatch.setattr(libmod, "run_agent", fake_librarian)
    assert Librarian(vault, cfg).file_source(name).status == "filed"
    assert not (folder / "transcript.md").exists()
    meta = vault.entry(vault.resolve(name)).meta
    assert meta["transcript_kept"] is False and meta["extraction"] == "distilled"
    assert (vault.root / "topics" / "distilled-fact.md").is_file()


# ------------------------------------------------ 2. Navigator fan-out

def test_navigator_fanout_probes_branches_and_merges(vault):
    with vault.transaction("agent:test", "seed branches"):
        vault.create_folder("projects/alpha", "Alpha", "Alpha project.")
        vault.write_note("projects/alpha/alpha-auth.md", "Alpha Auth", "OAuth2 in Alpha.", "Uses OAuth2.")
        vault.create_folder("projects/beta", "Beta", "Beta project.")
        vault.write_note("projects/beta/beta-auth.md", "Beta Auth", "JWT in Beta.", "Uses JWT.")

    seen_prompts = []

    def fake_runner(role, prompt, vault, settings, provider=None, model=None):
        assert role == "navigator"
        seen_prompts.append(prompt)
        if "folder 'projects/alpha'" in prompt:
            return Result("Alpha uses OAuth2 ([[alpha-auth]]).", "done", 2, [{"name": "read_note"}], {"input_tokens": 100})
        if "folder 'projects/beta'" in prompt:
            return Result("Beta uses JWT ([[beta-auth]]).", "done", 2, [{"name": "read_note"}], {"input_tokens": 120})
        if "merging findings" in prompt:
            return Result("Alpha uses OAuth2 ([[alpha-auth]]); Beta uses JWT ([[beta-auth]]).", "done", 1, [], {"input_tokens": 80})
        return Result("NOTHING_RELEVANT", "done", 1, [], {"input_tokens": 20})

    res = fanout_ask("How is auth handled across projects?", vault, SETTINGS, runner=fake_runner)
    assert "[[alpha-auth]]" in res.text and "[[beta-auth]]" in res.text
    assert res.usage["input_tokens"] == 300
    assert res.turns == 5
    assert any("merging findings" in p for p in seen_prompts)


# ------------------------------------------------ 3. Full gardener

def test_vault_move_folder_remove_folder_and_merge_notes(vault):
    with vault.transaction("agent:test", "seed"):
        vault.create_folder("topics/sub", "Sub", "Subtopic.")
        vault.write_note("topics/sub/alpha.md", "Alpha", "Alpha note.", "First version.")
        vault.create_folder("topics/dest", "Dest", "Destination.")
        vault.write_note("topics/alpha-dup.md", "Alpha", "Duplicate alpha.", "Extra details.", tags=["extra"])
        vault.write_note("topics/ref.md", "Ref", "References duplicate.", "See [[alpha-dup]] for details.", related=["alpha-dup"])

    # Move folder
    with vault.transaction("agent:gardener", "move sub"):
        moved = vault.move_folder("topics/sub", "topics/dest")
    assert moved == "topics/dest/sub"
    assert (vault.root / "topics" / "dest" / "sub" / "alpha.md").is_file()
    assert not (vault.root / "topics" / "sub").exists()
    assert vault.check() == []

    # Merge duplicate into kept note and rewrite incoming links
    with vault.transaction("agent:gardener", "merge alpha"):
        merged = vault.merge_notes("alpha", "alpha-dup")
    assert merged["kept"] == "topics/dest/sub/alpha.md"
    assert merged["removed"] == "topics/alpha-dup.md"
    assert merged["rewritten"] == ["topics/ref.md"]
    assert "[[alpha]]" in vault.read_text("topics/ref.md")
    assert "Extra details." in vault.read_text("topics/dest/sub/alpha.md")
    assert vault.check() == []

    # Move note out of sub and remove empty folder
    with vault.transaction("agent:gardener", "flatten sub"):
        vault.move_note("alpha", "topics/dest")
        vault.remove_folder("topics/dest/sub")
    assert not (vault.root / "topics" / "dest" / "sub").exists()
    assert vault.check() == []


def test_full_gardener_handles_misses_tiny_folders_and_merges(vault, monkeypatch):
    with vault.transaction("agent:test", "seed"):
        vault.create_folder("topics/tiny", "Tiny", "Only one note.")
        vault.write_note("topics/tiny/lone.md", "Lone", "One lonely note.", "Lone body.")
        vault.write_note("topics/pricing-v1.md", "Pricing Strategy Plan", "Old pricing.", "Price is $10.", tags=["pricing", "plan"])
        vault.write_note("topics/pricing-v2.md", "Pricing Strategy Update", "New pricing.", "Price is $20.", tags=["pricing", "plan"])

    # Record a navigated search miss on lone.md
    misses.record(vault, {"note": "topics/tiny/lone.md", "query": "singleton", "actor": "agent:navigator",
                          "tried": ["index.md", "topics/index.md"]})

    assert len(tiny_folders(vault)) == 1
    assert len(possible_contradictions(vault)) == 1

    merge_settings = Settings.parse({
        "providers": {"anthropic": {"kind": "anthropic", "api_key_env": "K"}},
        "agents": {"default": {"provider": "anthropic"}},
        "gardener": {"allow_merges": True},
    })

    def smart_gardener(role, prompt, vault, settings, provider=None, model=None, import_roots=None, job=""):
        ctx = Context(actor="agent:gardener", job=job)
        assert "[search-miss]" in prompt
        assert "[tiny-folder]" in prompt
        assert "[possible-contradiction]" in prompt
        call(vault, "edit_note", {"name": "lone", "summary": "Singleton lone note."}, ctx)
        call(vault, "move_note", {"name": "lone", "folder": "topics"}, ctx)
        call(vault, "remove_folder", {"folder": "topics/tiny"}, ctx)
        call(vault, "mark_outdated", {"name": "pricing-v1", "superseded_by": "pricing-v2"}, ctx)
        return Result("Fixed miss, flattened tiny folder, marked old pricing outdated.", "done", 2, [], {})

    monkeypatch.setattr(garden, "run_agent", smart_gardener)
    report = Gardener(vault, merge_settings).run_once()
    assert report["status"] == "fixed" and report["left"] == []
    assert misses.summary(vault) == []  # dismissed after fix
    assert vault.entry("topics/pricing-v1.md").meta["status"] == "outdated"
    assert not (vault.root / "topics" / "tiny").exists()


# ------------------------------------------------ 4. Bulk import

def test_bulk_import_estimate_limit_and_resume(vault, tmp_path, monkeypatch):
    src = tmp_path / "corpus"
    src.mkdir()
    (src / "doc1.md").write_text("# Doc 1\nFirst document about combat.\n", encoding="utf-8")
    (src / "doc2.md").write_text("# Doc 2\nSecond document about economy.\n", encoding="utf-8")
    (src / "doc2-copy.md").write_text("# Doc 2\nSecond document about economy.\n", encoding="utf-8")  # duplicate

    importer = BulkImporter(vault, SETTINGS)
    state = importer.plan(src)
    assert state["estimate"]["total_files"] == 3
    assert state["estimate"]["to_import"] == 2
    assert state["estimate"]["duplicates"] == 1
    assert state["estimate"]["cost_usd"] > 0

    def fake_librarian(role, prompt, vault, settings, provider=None, model=None, import_roots=None, job=""):
        ctx = Context(actor="agent:librarian", job=job)
        # Extract source slug from prompt
        slug = prompt.split("[[", 1)[1].split("]]", 1)[0]
        call(vault, "edit_note", {
            "name": slug, "summary": f"Filed {slug}.", "status": "current",
            "find": "Summary pending.", "replace": f"Summary of {slug}.",
        }, ctx)
        return Result("Filed.", "done", 1, [], {})

    monkeypatch.setattr(libmod, "run_agent", fake_librarian)

    # Run with limit=1 (simulating interruption), then resume
    r1 = importer.run(state["id"], limit=1)
    assert r1["processed"] == 1 and not r1["done"] and "limit" in r1["stopped"]
    assert list_batches(vault)[0]["id"] == state["id"]

    r2 = importer.run(state["id"])
    assert r2["processed"] == 1 and r2["done"]
    assert r2["counts"]["filed"] == 2 and r2["counts"]["duplicate"] == 1


# ------------------------------------------------ 5. Media extractors

def test_audio_and_video_transcription_with_whisper_and_ffmpeg(tmp_path, monkeypatch):
    audio = tmp_path / "meeting.mp3"
    audio.write_bytes(b"ID3fake")
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42")

    monkeypatch.setattr(extractors.shutil, "which", lambda name: f"/usr/bin/{name}" if name in ("whisper", "ffmpeg") else None)

    def fake_run(cmd, **kwargs):
        if cmd[0].endswith("ffmpeg"):
            Path(cmd[-1]).write_bytes(b"RIFFfakewav")
            return type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        if cmd[0].endswith("whisper"):
            out_dir = Path(cmd[cmd.index("--output_dir") + 1])
            stem = Path(cmd[1]).stem
            (out_dir / f"{stem}.txt").write_text("Hello from meeting transcript.", encoding="utf-8")
            return type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(extractors.subprocess, "run", fake_run)
    assert extractors.extract_text(audio) == "Hello from meeting transcript.\n"
    assert extractors.extract_text(video) == "Hello from meeting transcript.\n"


def test_optional_vision_description_for_nontext_image(tmp_path, monkeypatch):
    img = tmp_path / "diagram.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    monkeypatch.setattr(extractors.shutil, "which", lambda name: None)  # no tesseract
    monkeypatch.setenv("BRAIN_VISION_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("BRAIN_VISION_MODEL", "qwen2.5vl")

    class FakeResp:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return json.dumps({"choices": [{"message": {"content": "Architecture diagram showing 3 boxes."}}]}).encode()

    monkeypatch.setattr(extractors.urllib.request, "urlopen", lambda req, timeout=60: FakeResp())
    text = extractors.extract_text(img)
    assert "## Image description" in text and "Architecture diagram showing 3 boxes." in text


# ------------------------------------------------ 6. Coding conveniences (commit, push, auto-refresh)

def test_repo_commit_push_and_auto_refresh_api(vault, tmp_path, monkeypatch):
    # Create bare remote + local repo inside workspaces root
    remote = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    ws = tmp_path / "workspaces"
    repo = _init_repo(ws / "demo")
    _git(repo, "remote", "add", "origin", str(remote))

    rt = make_runtime(vault, tmp_path, {"kind": "anthropic", "api_key_env": "K"})
    rt.projects = Projects(vault, ws, tmp_path / "projects.yaml")
    rt._refresh_projects()
    rt.settings.extras["projects"] = {"auto_refresh_commits": 1}

    proj = rt.add_project("Demo", folder="demo")
    assert proj["id"] == "demo"
    # Seed a code map and record mapped commit so auto-refresh triggers after 1 new commit
    with vault.transaction("agent:test", "map"):
        vault.write_note("projects/demo/demo-code-map.md", "Demo code map", "Demo repo.", "Mapped.")
    rt.projects.record_map("demo", "t0")

    refreshed_calls = []
    monkeypatch.setattr(rt, "map_project", lambda pid: (refreshed_calls.append(pid) or {"thread": "t1", "run": "r1"}))

    client = TestClient(create_app(rt, token="t"))
    h = {"Authorization": "Bearer t"}
    (repo / "hello.txt").write_text("hello world\n", encoding="utf-8")

    # Commit via API -> creates commit and triggers auto map refresh
    r_commit = client.post("/api/projects/demo/commit", json={"message": "Add hello.txt"}, headers=h)
    assert r_commit.status_code == 200
    body = r_commit.json()
    assert body["subject"] == "Add hello.txt" and body["commit"]
    assert body["map_refresh"] == {"thread": "t1", "run": "r1"}
    assert refreshed_calls == ["demo"]
    # Verify no co-author or signoff trailers were added
    assert "Co-Authored-By" not in _git(repo, "log", "-1", "--format=%B")

    # Push via API -> pushes to bare remote
    r_push = client.post("/api/projects/demo/push", json={}, headers=h)
    assert r_push.status_code == 200
    assert r_push.json()["branch"] == "main"
    assert _git(remote, "rev-parse", "refs/heads/main") == _git(repo, "rev-parse", "HEAD")


def test_cli_import_estimate(vault, tmp_path, capsys):
    src = tmp_path / "docs"
    src.mkdir()
    (src / "a.txt").write_text("hello world\n", encoding="utf-8")
    cfg = tmp_path / "config.yaml"
    cfg.write_text("providers: {local: {kind: openai, base_url: http://127.0.0.1:11434/v1}}\nagents: {default: {provider: local, model: qwen3}}\n")
    rc = cli_main(["import", str(src), "--vault", str(vault.root), "--config", str(cfg), "--estimate"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "1 files (1 to import, 0 duplicates)" in out
