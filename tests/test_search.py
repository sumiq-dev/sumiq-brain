"""Tests for incremental Vault.scan() and SQLite FTS5 search."""

import subprocess

import aibrain.markdown as md
from aibrain import search as search_mod
from aibrain.search import cache_path, search
from aibrain.tools import Context, call
from aibrain.vault import Vault


def test_incremental_scan_skips_unchanged_notes(vault, run, monkeypatch):
    run("create_folder", path="projects/alpha", title="Alpha", summary="Alpha project.")
    run("write_note", path="projects/alpha/spec.md", title="Spec", summary="Alpha spec.", body="Details.")
    run("write_note", path="topics/notes.md", title="Notes", summary="General notes.", body="Content.")

    parsed: list[str] = []
    real_parse = md.parse

    def spy_parse(text: str):
        parsed.append(text[:40])
        return real_parse(text)

    monkeypatch.setattr(md, "parse", spy_parse)

    # Second scan with no changes parses zero files.
    vault.scan()
    assert parsed == []

    # External edit to one file parses only that single file.
    other = Vault(vault.root)
    with other.transaction("agent:other", "external edit"):
        other.edit_note("spec", append="Added section.")
    parsed.clear()
    vault.scan()
    assert len(parsed) == 1
    assert vault.resolve_link("spec") == "projects/alpha/spec.md"

    # External removal drops the entry without re-parsing untouched files.
    (vault.root / "topics" / "notes.md").unlink()
    parsed.clear()
    vault.scan()
    assert parsed == []
    assert vault.resolve_link("notes") is None

    # full=True forces re-parsing every note in the vault.
    vault.scan(full=True)
    assert len(parsed) == len(vault._entries)


def test_fts5_whole_word_stemming_and_diacritics(vault, run):
    run("write_note", path="topics/start.md", title="Getting started", summary="Onboarding guide.",
        body="How to start a party and chart progress.")
    run("write_note", path="topics/art.md", title="Fine Art", summary="Art history notes.",
        body="Renaissance art and painting techniques.")
    run("write_note", path="topics/banners.md", title="Banners", summary="Limited banners.",
        body="Limited banners are running in München.")

    # Whole-word matching: "art" matches topics/art.md (ranked #1) and must NOT match "start", "party", or "chart".
    hits = search(vault, "art")
    paths = [h.path for h in hits]
    assert paths[0] == "topics/art.md"
    assert "topics/start.md" not in paths

    # Porter stemming: "banner" matches "banners", "run" matches "running".
    assert search(vault, "banner")[0].path == "topics/banners.md"
    assert [h.path for h in search(vault, "run")] == ["topics/banners.md"]

    # Diacritic folding: "munchen" matches "München".
    assert [h.path for h in search(vault, "munchen")] == ["topics/banners.md"]


def test_fts5_ranking_and_folder_path_in_tool_output(vault, run):
    run("create_folder", path="projects/game", title="Game", summary="Game design.")
    run("write_note", path="projects/game/pity-rules.md", title="Pity rules",
        summary="Hard pity triggers at 90 pulls.", body="Hard pity guarantees an SSR at 90.")
    run("write_note", path="topics/random-mention.md", title="Misc",
        summary="Unrelated summary.", body="Someone once mentioned pity in passing.")
    run("write_note", path="topics/old-pity.md", title="Pity rules old",
        summary="Old pity rules at 80.", body="Old hard pity was 80.", status="outdated")

    hits = search(vault, "hard pity")
    assert hits[0].path == "projects/game/pity-rules.md"
    # Current note outranks outdated note and weak body mention.
    paths = [h.path for h in hits]
    assert paths.index("projects/game/pity-rules.md") < paths.index("topics/old-pity.md")

    # Tool output includes the note's folder path so agents learn where it lives.
    out = call(vault, "search", {"query": "hard pity"}, Context(actor="agent:test"))
    assert "- [[pity-rules]] (in projects/game/) — Hard pity triggers at 90 pulls." in out


def test_fts5_cache_sync_updates_deletes_and_stays_untracked(vault, run):
    run("write_note", path="topics/alpha.md", title="Alpha", summary="Alpha note.", body="Keyword zebra.")
    assert [h.path for h in search(vault, "zebra")] == ["topics/alpha.md"]
    assert cache_path(vault).is_file()

    # Cache stays ignored by git.
    assert subprocess.run(["git", "status", "--short"], cwd=vault.root, capture_output=True, text=True).stdout == ""

    # Updating the note updates the index incrementally.
    run("edit_note", name="alpha", find="zebra", replace="giraffe")
    assert search(vault, "zebra") == []
    assert [h.path for h in search(vault, "giraffe")] == ["topics/alpha.md"]

    # Deleting the file removes it from search results.
    (vault.root / "topics" / "alpha.md").unlink()
    assert search(vault, "giraffe") == []


def test_fts5_cache_recovers_from_corruption_and_readonly(vault, run, monkeypatch):
    run("write_note", path="topics/resilient.md", title="Resilient", summary="Recovery test.",
        body="Unique token quasar.")
    assert [h.path for h in search(vault, "quasar")] == ["topics/resilient.md"]

    # Corrupt the sqlite file on disk; next search transparently rebuilds it.
    cache_path(vault).write_bytes(b"not a valid sqlite database at all")
    assert [h.path for h in search(vault, "quasar")] == ["topics/resilient.md"]

    # Deleting the cache file rebuilds it cleanly.
    cache_path(vault).unlink()
    assert [h.path for h in search(vault, "quasar")] == ["topics/resilient.md"]
    assert cache_path(vault).is_file()

    # Unwritable cache path falls back to an in-memory SQLite index without failing.
    blocker = vault.root / ".brain" / "cache" / "blocker"
    blocker.write_text("file blocking dir")
    monkeypatch.setattr(search_mod, "cache_path", lambda v: blocker / "search.sqlite")
    assert [h.path for h in search(vault, "quasar")] == ["topics/resilient.md"]


def test_fts5_respects_source_metadata_and_scope(vault, run):
    (vault.root / "inbox" / "receipt.txt").write_text("Invoice total 842 EUR for cloud hosting.")
    out = run("add_source", file="inbox/receipt.txt", title="Hosting invoice", summary="Monthly invoice.")
    name = out.split("[[")[1].split("]]")[0]
    source_path = vault.resolve(name)

    assert search(vault, "842 hosting")[0].path == source_path
    assert search(vault, "842 hosting", scope="projects") == []
    assert search(vault, "842 hosting", scope="sources")[0].path == source_path

    # Updating parent source metadata (e.g. local_only) propagates to its extracted.md row.
    with vault.transaction("agent:test", "mark private"):
        vault.set_meta(source_path, local_only=True)
    assert search(vault, "842", blocked_paths=["areas/finance/**"]) == []
    assert [h.path for h in search(vault, "842")] == [source_path]
