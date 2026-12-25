"""The gardener: refreshes indexes, has an agent fix what the check finds, proposes instead of merging,
and every run can be looked over and taken back."""

import datetime as dt
import subprocess

import pytest

import aibrain.gardener as garden
from aibrain.engines import EngineError, Result
from aibrain.gardener import Gardener, possible_duplicates, schedule_hours
from aibrain.settings import Settings, SettingsError
from aibrain.tools import Context, call
from aibrain.vault import VaultError

SETTINGS = Settings.parse({"providers": {"p": {"kind": "anthropic", "api_key_env": "K"}},
                           "agents": {"default": {"provider": "p"}}})


def note(vault, path, title, body="Body.", summary=None):
    with vault.transaction("agent:test", f"write {path}"):
        vault.write_note(path, title, summary or f"{title} in one line.", body)


def no_agent(*a, **k):
    pytest.fail("the agent must not run")


def commits(vault):
    return subprocess.run(["git", "log", "--format=%s"], cwd=vault.root, capture_output=True,
                          text=True).stdout.splitlines()


def tidy_agent(calls=None):
    """Does what the gardener is asked: groups the notes of topics/ and repairs the link in rates."""
    def agent(role, prompt, vault, settings, provider=None, model=None, import_roots=None, job=""):
        assert role == "gardener" and job.startswith("gardening ")
        if calls is not None:
            calls.append(prompt)
        ctx = Context(actor="agent:gardener", job=job)
        if "[oversized-index] topics/index.md" in prompt:
            call(vault, "create_folder", {"path": "topics/gacha", "title": "Gacha", "summary": "The gacha system."}, ctx)
            for name in ("pity", "rates", "banners"):
                call(vault, "move_note", {"name": name, "folder": "topics/gacha"}, ctx)
        if "[broken-link]" in prompt:
            call(vault, "edit_note", {"name": "rates", "find": "[[piti]]", "replace": "[[pity]]"}, ctx)
        return Result("Grouped the gacha notes and repaired one link.", "done", 3, [], {"input_tokens": 10})
    return agent


def limit(vault, entries):
    """Lower the number of entries an index may list, in the vault's own settings."""
    from aibrain.config import CONFIG_FILE
    vault.config.limits.index_max_entries = entries
    (vault.root / CONFIG_FILE).write_text(vault.config.dump(), encoding="utf-8")


@pytest.fixture
def messy(vault):
    """topics/ holds more notes than an index may list (limit 8 here), and one link leads nowhere."""
    limit(vault, 8)
    note(vault, "topics/pity.md", "Pity", "Hard pity is 90.")
    note(vault, "topics/banners.md", "Banners", "Monthly.")
    for n in range(1, 8):
        note(vault, f"topics/other-{n}.md", f"Other {n}")
    with vault.transaction("agent:test", "a note with a misspelled link"):
        vault.write_note("topics/rates.md", "Rates", "Pull rates.", "See [[pity]].")
        text = vault.read_text("topics/rates.md").replace("[[pity]]", "[[piti]]")
        vault._write("topics/rates.md", text)
    assert sorted(i["kind"] for i in vault.check()) == ["broken-link", "oversized-index"]
    return vault


def test_a_tidy_vault_costs_nothing(vault, monkeypatch):
    monkeypatch.setattr(garden, "run_agent", no_agent)
    note(vault, "topics/pity.md", "Pity")
    before = commits(vault)
    report = Gardener(vault, SETTINGS).run_once()
    assert report["status"] == "tidy" and report["found"] == 0 and not report["changed"]
    assert commits(vault) == before  # nothing written into the vault's history
    assert Gardener(vault, SETTINGS).reports()[0]["run"] == report["run"]  # kept beside it


def test_indexes_that_are_out_of_date_are_refreshed_without_a_model(vault, monkeypatch):
    monkeypatch.setattr(garden, "run_agent", no_agent)
    note(vault, "topics/pity.md", "Pity")
    (vault.root / "topics" / "by-hand.md").write_text(vault.read_text("topics/pity.md").replace("Pity", "By hand"))
    assert [i["kind"] for i in vault.check()] == ["stale-index"]
    report = Gardener(vault, SETTINGS).run_once()
    assert report["status"] == "fixed" and report["fixed"] == 1 and vault.check() == []
    assert "by-hand" in vault.read_text("topics/index.md")
    assert commits(vault)[0] == f"agent:gardener: refresh indexes [gardening {report['run']}]"


def test_the_agent_fixes_what_the_check_finds_and_the_run_can_be_looked_over(messy, monkeypatch):
    prompts = []
    monkeypatch.setattr(garden, "run_agent", tidy_agent(prompts))
    gardener = Gardener(messy, SETTINGS)
    report = gardener.run_once()
    assert report["status"] == "fixed" and report["fixed"] == 2 and report["left"] == [] and report["changed"]
    assert report["detail"] == "Grouped the gacha notes and repaired one link."
    assert messy.check() == []
    assert "[oversized-index] topics/index.md" in prompts[0] and "[broken-link] topics/rates.md" in prompts[0]

    rows = {r["path"]: r for r in gardener.changes(report["run"])}
    assert set(rows) == {"topics/gacha/pity.md", "topics/gacha/banners.md", "topics/gacha/rates.md"}
    assert rows["topics/gacha/pity.md"]["change"] == "moved" and rows["topics/gacha/pity.md"]["from"] == "topics/pity.md"
    assert (rows["topics/gacha/pity.md"]["added"], rows["topics/gacha/pity.md"]["removed"]) == (0, 0)
    # Moved and repaired: one row, and its difference is the repair, not the whole note.
    moved = rows["topics/gacha/rates.md"]
    assert moved["change"] == "moved" and (moved["added"], moved["removed"]) == (1, 1)
    diff = gardener.diff(report["run"], "topics/gacha/rates.md")
    assert "-See [[piti]]." in diff and "+See [[pity]]." in diff and "title:" not in diff
    assert all(s.endswith(f"[gardening {report['run']}]") for s in commits(messy)[:6] if "start" not in s)


def test_a_run_can_be_taken_back_and_is_not_repeated(messy, monkeypatch):
    calls = []
    monkeypatch.setattr(garden, "run_agent", tidy_agent(calls))
    gardener = Gardener(messy, SETTINGS)
    run = gardener.run_once()["run"]
    result = gardener.undo(run)
    assert len(result["restored"]) == 6 and result["skipped"] == []  # three notes: gone there, back here
    assert not (messy.root / "topics" / "gacha").exists()
    assert "[[piti]]" in messy.read_text("topics/rates.md") and messy.resolve("pity") == "topics/pity.md"
    assert {i["kind"] for i in messy.check()} == {"oversized-index", "broken-link"}
    assert gardener.reports()[0]["undone"]
    with pytest.raises(VaultError):
        gardener.undo(run)
    with pytest.raises(KeyError):
        gardener.undo("no-such-run")

    # The problems are back, but the user didn't want that fix: the next run leaves them alone.
    survey = gardener.survey()
    assert survey["work"] == [] and {i["reason"] for i in survey["left"]} == {
        "tried before without success, or you took the fix back"}
    monkeypatch.setattr(garden, "run_agent", no_agent)
    assert gardener.run_once()["status"] == "tidy"


def test_a_note_changed_since_is_left_alone_by_undo(messy, monkeypatch):
    monkeypatch.setattr(garden, "run_agent", tidy_agent())
    gardener = Gardener(messy, SETTINGS)
    run = gardener.run_once()["run"]
    with messy.transaction("agent:test", "later work"):
        messy.edit_note("banners", append="Limited banners twice a year.")
    assert {r["path"]: r["changed_since"] for r in gardener.changes(run)}["topics/gacha/banners.md"]
    result = gardener.undo(run)
    assert result["skipped"] == ["topics/gacha/banners.md"]
    assert "twice a year" in messy.read_text("topics/gacha/banners.md")  # still there, with its folder
    assert messy.resolve("pity") == "topics/pity.md"


def test_a_problem_the_agent_cannot_fix_is_given_up_after_two_runs(messy, monkeypatch):
    calls = []

    def lazy(role, prompt, *a, **k):
        calls.append(prompt)
        return Result("I could not decide.", "done", 1, [], {})
    monkeypatch.setattr(garden, "run_agent", lazy)
    gardener = Gardener(messy, SETTINGS)
    first, second, third = gardener.run_once(), gardener.run_once(), gardener.run_once()
    assert first["status"] == second["status"] == "partly" and first["fixed"] == 0 and not first["changed"]
    assert len(calls) == 2 and third["status"] == "tidy"  # the third run asks nobody
    assert len(third["left"]) == 2


def test_a_model_that_is_not_available_fails_the_run_not_the_gardener(messy, monkeypatch):
    def unavailable(*a, **k):
        raise EngineError("not signed in")
    monkeypatch.setattr(garden, "run_agent", unavailable)
    report = Gardener(messy, SETTINGS).run_once()
    assert report["status"] == "failed" and report["detail"] == "failed: not signed in"


def test_an_index_of_folders_can_be_split_with_move_folder(vault, monkeypatch):
    limit(vault, 8)
    with vault.transaction("agent:test", "many folders"):
        for name in "abcdefghi":
            vault.create_folder(f"projects/{name}", name.upper(), f"Project {name}.")

    def folder_splitter(role, prompt, vault, settings, provider=None, model=None, import_roots=None, job=""):
        ctx = Context(actor="agent:gardener", job=job)
        call(vault, "create_folder", {"path": "projects/archive", "title": "Archive", "summary": "Archived projects."}, ctx)
        for name in "defghi":
            call(vault, "move_folder", {"folder": f"projects/{name}", "dest_parent": "projects/archive"}, ctx)
        return Result("Grouped archived projects.", "done", 2, [], {})

    monkeypatch.setattr(garden, "run_agent", folder_splitter)
    report = Gardener(vault, SETTINGS).run_once()
    assert report["status"] == "fixed" and report["left"] == []
    assert (vault.root / "projects" / "archive" / "d" / "index.md").is_file()
    assert vault.check() == []


def test_notes_with_the_same_title_are_proposed_not_merged(vault, monkeypatch):
    monkeypatch.setattr(garden, "run_agent", no_agent)
    note(vault, "topics/pity-rules.md", "Pity rules")
    note(vault, "projects/rules-pity.md", "Rules: pity!")
    note(vault, "topics/rates.md", "Rates")
    assert possible_duplicates(vault) == [{"kind": "possible-duplicate", "message": '2 notes are titled "Rules: pity!"',
                                           "notes": ["projects/rules-pity.md", "topics/pity-rules.md"]}]
    report = Gardener(vault, SETTINGS).run_once()
    assert report["status"] == "tidy" and len(report["proposals"]) == 1
    assert vault.resolve_link("pity-rules") and vault.resolve_link("rules-pity")


def test_schedule(vault, monkeypatch):
    monkeypatch.setattr(garden, "run_agent", no_agent)
    assert schedule_hours(Settings.parse({})) == 24
    assert schedule_hours(Settings.parse({"gardener": {"every_hours": 0}})) == 0
    with pytest.raises(SettingsError):
        schedule_hours(Settings.parse({"gardener": {"every_hours": "nightly"}}))
    gardener = Gardener(vault, SETTINGS)
    assert gardener.due(24) and not gardener.due(0)
    started = dt.datetime.fromisoformat(gardener.run_once()["started"])
    assert not gardener.due(24, started + dt.timedelta(hours=23))
    assert gardener.due(24, started + dt.timedelta(hours=25))
    assert Gardener(vault, SETTINGS).due(24, started + dt.timedelta(hours=1)) is False  # remembered across restarts


def test_only_one_run_at_a_time(vault):
    gardener = Gardener(vault, SETTINGS)
    gardener._running.acquire()
    with pytest.raises(RuntimeError):
        gardener.run_once()


def test_gardener_api(messy, tmp_path, monkeypatch):
    import time

    from fastapi.testclient import TestClient

    from aibrain.harness.server import create_app
    from test_harness import make_runtime
    monkeypatch.setattr(garden, "run_agent", tidy_agent())
    rt = make_runtime(messy, tmp_path, {"kind": "anthropic", "api_key_env": "K"})
    client = TestClient(create_app(rt, token="t"))
    h = {"Authorization": "Bearer t"}
    assert client.get("/api/gardener").status_code == 401
    assert client.get("/api/gardener", headers=h).json() == {"running": False, "every_hours": 24.0,
                                                             "allow_merges": False, "reports": [], "misses": []}
    assert client.post("/api/gardener/run", headers=h).json() == {"running": True}
    deadline = time.time() + 10
    while time.time() < deadline and not client.get("/api/gardener", headers=h).json()["reports"]:
        time.sleep(0.05)
    state = client.get("/api/gardener", headers=h).json()
    report = state["reports"][0]
    assert report["status"] == "fixed" and {c["change"] for c in report["changes"]} == {"moved"}
    run = report["run"]
    diff = client.get(f"/api/gardener/{run}/diff", params={"path": "topics/gacha/rates.md"}, headers=h).json()["diff"]
    assert "[[pity]]" in diff
    assert client.get("/api/gardener/nope/diff", params={"path": "x"}, headers=h).status_code == 404
    assert len(client.post(f"/api/gardener/{run}/undo", headers=h).json()["restored"]) == 6
    assert client.post(f"/api/gardener/{run}/undo", headers=h).status_code == 400
    assert client.get("/api/gardener", headers=h).json()["reports"][0]["undone"]


def test_garden_command(messy, tmp_path, monkeypatch, capsys):
    from aibrain.cli import main
    config = tmp_path / "config.yaml"
    config.write_text("providers: {p: {kind: anthropic, api_key_env: K}}\nagents: {default: {provider: p}}\n")
    monkeypatch.setattr(garden, "run_agent", no_agent)
    assert main(["garden", "--vault", str(messy.root), "--config", str(config), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "0 index(es) to refresh, 2 problem(s) to fix" in out and "fix   [broken-link] topics/rates.md" in out
