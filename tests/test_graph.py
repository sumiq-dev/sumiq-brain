import pytest

from aibrain.graph import build_graph, read_note
from aibrain.vault import VaultError


def write(run, path, title, body="Body.", **extra):
    return run("write_note", path=path, title=title, summary=f"{title} in one line.", body=body, **extra)


def edges(graph, kind):
    return {(e["source"], e["target"]) for e in graph["edges"] if e["kind"] == kind}


def test_empty_brain_is_the_root_and_its_folders(vault):
    g = build_graph(vault)
    by_id = {n["id"]: n for n in g["nodes"]}
    assert by_id["index.md"]["kind"] == "root" and by_id["index.md"]["parent"] is None
    assert by_id["projects/index.md"] == {**by_id["projects/index.md"], "kind": "folder", "area": "projects",
                                          "parent": "index.md", "title": "Projects"}
    assert all(n["kind"] == "folder" for n in g["nodes"] if n["id"] != "index.md")
    assert ("index.md", "projects/index.md") in edges(g, "contains")
    assert edges(g, "link") == set()
    assert g["total"] == len(g["nodes"]) and g["truncated"] is False


def test_notes_hang_under_their_folder_and_links_connect_them(vault, run):
    run("create_folder", path="projects/game", title="Game", summary="The gacha game.")
    write(run, "projects/game/rates.md", "Rates")
    write(run, "people/mia.md", "Mia", body="Art lead. Works on [[rates]].", type="person")
    write(run, "topics/pity.md", "Pity", body="See [[rates]] and [[mia]] and [[rates]] again, and [[nowhere]].")
    g = build_graph(vault)
    by_id = {n["id"]: n for n in g["nodes"]}

    rates = by_id["projects/game/rates.md"]
    assert rates["kind"] == "note" and rates["parent"] == "projects/game/index.md" and rates["area"] == "projects"
    assert rates["summary"] == "Rates in one line."
    assert by_id["people/mia.md"]["type"] == "person"
    assert by_id["projects/game/index.md"]["parent"] == "projects/index.md"
    assert {("projects/index.md", "projects/game/index.md"),
            ("projects/game/index.md", "projects/game/rates.md")} <= edges(g, "contains")

    # Each pair once, broken links dropped, and an index listing its children adds no link edge.
    assert edges(g, "link") == {("people/mia.md", "projects/game/rates.md"),
                                ("topics/pity.md", "projects/game/rates.md"),
                                ("topics/pity.md", "people/mia.md")}


def test_a_large_brain_keeps_folders_and_the_newest_notes(vault, run):
    for n in range(6):
        write(run, f"topics/note-{n}.md", f"Note {n}")
    vault.set_meta("note-3", updated="2031-01-01")
    folders = sum(1 for n in build_graph(vault)["nodes"] if n["kind"] != "note")
    g = build_graph(vault, limit=folders + 2)
    notes = [n["id"] for n in g["nodes"] if n["kind"] == "note"]
    assert len(notes) == 2 and "topics/note-3.md" in notes
    assert g["truncated"] is True and g["total"] == folders + 6
    assert all(e["source"] in {n["id"] for n in g["nodes"]} and e["target"] in {n["id"] for n in g["nodes"]}
               for e in g["edges"])


def test_read_note_returns_the_text_and_nothing_but_notes(vault, run):
    write(run, "topics/pity.md", "Pity", body="Hard pity is 90.")
    note = read_note(vault, "topics/pity.md")
    assert note["title"] == "Pity" and "Hard pity is 90." in note["body"] and "title:" not in note["body"]
    for bad in ("brain.yaml", "../outside.md", ".brain/log/x.md", "topics/missing.md", "/etc/passwd"):
        with pytest.raises(VaultError):
            read_note(vault, bad)


def test_read_note_takes_what_a_wikilink_says(vault, run):
    write(run, "topics/pity.md", "Pity", body="Hard pity is 90.")
    for ref in ("pity", "Pity", "topics/pity", "pity.md"):
        assert read_note(vault, ref)["id"] == "topics/pity.md"
    assert read_note(vault, "topics")["id"] == "topics/index.md"  # a folder is its index
    assert read_note(vault, "index")["id"] == "index.md"
    note = read_note(vault, "pity")
    assert note["type"] == "note" and note["updated"]
    with pytest.raises(VaultError):
        read_note(vault, "no-such-note")


def test_graph_api(vault, run, tmp_path):
    from fastapi.testclient import TestClient

    from aibrain.harness.server import create_app
    from test_harness import make_runtime

    write(run, "topics/pity.md", "Pity", body="Hard pity is 90.")
    client = TestClient(create_app(make_runtime(vault, tmp_path, {"kind": "anthropic", "api_key_env": "K"}), token="t"))
    h = {"Authorization": "Bearer t"}
    assert client.get("/api/graph").status_code == 401
    assert client.get("/api/notes/topics/pity.md").status_code == 401
    g = client.get("/api/graph", headers=h).json()
    assert "topics/pity.md" in {n["id"] for n in g["nodes"]}
    assert "Hard pity is 90." in client.get("/api/notes/topics/pity.md", headers=h).json()["body"]
    assert client.get("/api/notes/brain.yaml", headers=h).status_code == 404
    assert client.get("/api/notes/..%2F..%2Fetc%2Fpasswd", headers=h).status_code == 404
