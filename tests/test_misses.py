"""The miss log: a note an agent opens because a search turned it up, when nothing it had read pointed
there, is recorded with the search words and the indexes the agent had read."""

import subprocess

import pytest

from aibrain import misses
from aibrain.tools import Context, call


@pytest.fixture
def brain(vault):
    with vault.transaction("agent:test", "write notes"):
        vault.write_note("topics/pity.md", "Pity", "Guaranteed pulls.", "Hard pity is 90. See [[rates]].")
        vault.write_note("areas/rates.md", "Rates", "Drop rates.", "The rate is 0.6%.")
        vault.write_note("areas/banners.md", "Banners", "Limited banners.", "A banner runs three weeks.")
    return vault


def asking(vault):
    ctx = Context(actor="agent:navigator")
    return ctx, lambda tool, **args: call(vault, tool, args, ctx)


def test_a_note_reached_only_through_search_is_a_miss(brain):
    _, do = asking(brain)
    do("read_index", path=".")
    do("read_index", path="projects")
    do("search", query="hard pity")
    assert misses.load(brain) == []  # a search result nobody opens is not a find
    do("read_note", name="pity")
    do("read_note", name="pity")  # read again: still one miss
    [miss] = misses.load(brain)
    assert miss["note"] == "topics/pity.md" and miss["query"] == "hard pity"
    assert miss["actor"] == "agent:navigator" and miss["tried"] == ["index.md", "projects/index.md"]
    assert miss["ts"]


def test_what_reading_pointed_to_is_not_a_miss(brain):
    _, do = asking(brain)
    do("read_index", path=".")
    do("read_index", path="topics")      # lists pity
    do("search", query="hard pity rate banner")
    do("read_note", name="pity")         # listed in an index that was read; it links to rates
    do("read_note", name="rates")        # linked from a note that was read
    assert misses.load(brain) == []
    do("read_note", name="banners")      # neither listed nor linked: only the search showed it
    assert [m["note"] for m in misses.load(brain)] == ["areas/banners.md"]


def test_a_note_opened_by_name_is_not_a_miss(brain):
    _, do = asking(brain)
    do("read_note", name="banners")      # the user named it; nobody searched
    do("search", query="banner")
    do("read_note", name="banners")      # read before the search turned it up
    assert misses.load(brain) == []


def test_backlinks_and_sources_count_as_reading(brain):
    with brain.transaction("agent:test", "save conversation"):
        saved = brain.save_conversation("Soft pity talk", "**You:** when does soft pity start?\n\n**Agent:** At pull 74.")
    _, do = asking(brain)
    do("search", query="soft pity")
    do("read_source", name=saved["name"])
    [miss] = misses.load(brain)
    assert miss["note"] == saved["path"] and miss["query"] == "soft pity"
    misses.dismiss(brain)
    do("search", query="rate")
    do("follow_links", name="rates", direction="in")  # opening it to look at its links is using the find
    [miss] = misses.load(brain)
    assert miss["note"] == "areas/rates.md" and miss["tried"] == []
    do("search", query="hard pity")
    do("read_note", name="pity")  # it links to rates, and follow_links showed it: reading led here
    assert len(misses.load(brain)) == 1


def test_filing_and_gardening_are_not_recorded(brain):
    ctx = Context(actor="agent:librarian", job="filing 2026-12-17-notes")
    call(brain, "search", {"query": "banner"}, ctx)  # the librarian looks for a note on the same subject
    call(brain, "read_note", {"name": "banners"}, ctx)
    assert misses.load(brain) == []


def test_recording_makes_no_commit_and_never_fails_a_read(brain, monkeypatch):
    before = subprocess.run(["git", "rev-parse", "HEAD"], cwd=brain.root, capture_output=True, text=True).stdout
    _, do = asking(brain)
    do("search", query="banner")
    do("read_note", name="banners")
    assert len(misses.load(brain)) == 1
    assert subprocess.run(["git", "rev-parse", "HEAD"], cwd=brain.root, capture_output=True, text=True).stdout == before
    assert subprocess.run(["git", "status", "--short"], cwd=brain.root, capture_output=True, text=True).stdout == ""

    blocked = brain.root / "blocked"
    blocked.write_text("a file where the folder should be")
    monkeypatch.setattr(misses, "_file", lambda vault: blocked / "misses.jsonl")
    _, do = asking(brain)
    do("search", query="rate")
    assert "0.6%" in do("read_note", name="rates")  # the log can't be written: the note is still read


def test_a_long_pause_starts_a_new_trail(brain, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(misses.time, "monotonic", lambda: clock[0])
    _, do = asking(brain)
    do("read_index", path="topics")  # lists pity
    clock[0] += misses.PAUSE + 1     # a client that stayed connected comes back with other work
    do("search", query="hard pity")
    do("read_note", name="pity")
    [miss] = misses.load(brain)
    assert miss["note"] == "topics/pity.md" and miss["tried"] == []


def test_summary_and_forgetting(brain):
    for indexes, query, name in (((".",), "banner weeks", "banners"), ((".", "topics"), "limited", "banners"),
                                 ((), "limited", "banners"), ((), "drop rate", "rates")):
        _, do = asking(brain)
        for path in indexes:
            do("read_index", path=path)
        do("search", query=query)
        do("read_note", name=name)
    first, second = misses.summary(brain)
    assert first == {"note": "areas/banners.md", "title": "Banners", "summary": "Limited banners.", "count": 3,
                     "navigated": 2, "queries": ["banner weeks", "limited"],
                     "tried": ["index.md", "topics/index.md"], "last": first["last"]}
    assert (second["note"], second["count"], second["navigated"]) == ("areas/rates.md", 1, 0)

    with brain.transaction("agent:test", "move"):
        brain.move_note("areas/rates.md", "topics")
    assert [r["note"] for r in misses.summary(brain)] == ["areas/banners.md"]  # a note that is gone is left out
    assert misses.dismiss(brain, "areas/banners.md") == 3
    assert misses.summary(brain) == [] and len(misses.load(brain)) == 1
    assert misses.dismiss(brain) == 1 and misses.load(brain) == []
    assert misses.dismiss(brain) == 0


def test_a_broken_line_in_the_log_is_skipped(brain):
    _, do = asking(brain)
    do("search", query="banner")
    do("read_note", name="banners")
    with open(misses._file(brain), "a", encoding="utf-8") as f:
        f.write('{"note": "areas/ban\n[1, 2]\n')
    assert [m["note"] for m in misses.load(brain)] == ["areas/banners.md"]


def test_misses_command(brain, capsys):
    from aibrain.cli import main
    assert main(["misses", "--vault", str(brain.root)]) == 0
    assert "no misses" in capsys.readouterr().out
    _, do = asking(brain)
    do("read_index", path=".")
    do("search", query="banner weeks")
    do("read_note", name="banners")
    assert main(["misses", "--vault", str(brain.root)]) == 0
    out = capsys.readouterr().out
    assert '1x     areas/banners.md: searched for "banner weeks"' in out and "after reading index.md" in out
    assert main(["misses", "--vault", str(brain.root), "--json"]) == 0
    assert '"note": "areas/banners.md"' in capsys.readouterr().out
    assert main(["misses", "--vault", str(brain.root), "--forget", "banners"]) == 0
    assert "forgot 1 miss(es)" in capsys.readouterr().out
    assert misses.load(brain) == []


def test_misses_api(brain, tmp_path):
    from fastapi.testclient import TestClient

    from aibrain.harness.server import create_app
    from test_harness import make_runtime
    rt = make_runtime(brain, tmp_path, {"kind": "anthropic", "api_key_env": "K"})
    client = TestClient(create_app(rt, token="t"))
    h = {"Authorization": "Bearer t"}
    for name, query in (("banners", "banner"), ("rates", "rate")):
        _, do = asking(brain)
        do("search", query=query)
        do("read_note", name=name)
    listed = client.get("/api/gardener", headers=h).json()["misses"]
    assert [m["note"] for m in listed] == ["areas/banners.md", "areas/rates.md"]
    assert client.post("/api/misses/forget", json={"note": "areas/rates.md"}).status_code == 401
    assert client.post("/api/misses/forget", json={"note": "areas/rates.md"}, headers=h).json() == {"forgotten": 1}
    assert [m["note"] for m in client.get("/api/gardener", headers=h).json()["misses"]] == ["areas/banners.md"]
    assert client.post("/api/misses/forget", json={}, headers=h).json() == {"forgotten": 1}
    assert client.get("/api/gardener", headers=h).json()["misses"] == []
