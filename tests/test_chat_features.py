"""Web sources under answers, files attached to messages, and saving conversations into the brain."""

import base64
import json
import time

import pytest

import aibrain.librarian as lib
from aibrain.engines import Result
from aibrain.harness import saving
from aibrain.harness.attachments import INLINE_CHARS, AttachmentError, Attachments, safe_name
from aibrain.harness.chat import cited_links, cli_web_sources, codex_web_result, server_web_result
from aibrain.harness.recipes import Recipe
from aibrain.harness.runtime import Runtime
from aibrain.harness.server import create_app
from aibrain.harness.store import Store
from aibrain.harness.toolbox import ApprovalBroker, Toolbox
from aibrain.librarian import Librarian
from aibrain.settings import Settings

from test_harness import SseApi, anthropic_sse, finish, openai_sse

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def openai_runtime(vault, tmp_path, api_url, web=False):
    settings = Settings.parse({"providers": {"p": {"kind": "openai", "base_url": api_url + "/v1", "models": ["m"]}},
                               "agents": {"default": {"provider": "p", "model": "m"}}})
    return Runtime(vault, settings, {"standard": Recipe("standard", "Standard", web=web)},
                   Store(tmp_path / "h.db"), tmp_path / "harness")


# ----------------------------------------------------------------------------- sources

def test_web_search_reports_its_results_as_sources(vault, monkeypatch):
    import aibrain.harness.toolbox as toolbox
    monkeypatch.setattr(toolbox, "search_web", lambda q, limit, url: [
        {"title": "Pity systems", "url": "https://example.com/pity", "snippet": "Hard pity at 90."},
        {"title": "Not a page", "url": "ftp://example.com/x", "snippet": ""}])
    monkeypatch.setattr(toolbox, "fetch_url", lambda url: ("The page text.", "text/html", "Pity explained"))
    events = []
    tb = Toolbox(vault, Recipe("r", "R"), "agent:test", events.append, ApprovalBroker())
    tb.call("web_search", {"query": "pity"})
    tb.call("web_fetch", {"url": "https://example.com/pity"})
    tb.call("read_index", {"path": "."})
    search, fetch, brain = (e for e in events if e["type"] == "tool_result")
    assert search["sources"] == [{"url": "https://example.com/pity", "title": "Pity systems", "kind": "result"}]
    assert fetch["sources"] == [{"url": "https://example.com/pity", "title": "Pity explained", "kind": "page"}]
    assert "sources" not in brain


def test_server_side_web_results_become_sources():
    search = server_web_result({"type": "web_search_tool_result", "tool_use_id": "s1", "content": [
        {"type": "web_search_result", "url": "https://a.example/", "title": "A", "encrypted_content": "x"}]})
    assert search["id"] == "s1" and not search["is_error"] and search["server"]
    assert search["sources"] == [{"url": "https://a.example/", "title": "A", "kind": "result"}]
    fetch = server_web_result({"type": "web_fetch_tool_result", "tool_use_id": "f1", "content": {
        "type": "web_fetch_result", "url": "https://b.example/doc", "content": {"type": "document", "title": "B"}}})
    assert fetch["sources"] == [{"url": "https://b.example/doc", "title": "B", "kind": "page"}]
    failed = server_web_result({"type": "web_search_tool_result", "tool_use_id": "s2", "content": {
        "type": "web_search_tool_result_error", "error_code": "too_many_requests"}})
    assert failed["is_error"] and failed["output"] == "too_many_requests" and "sources" not in failed


def test_codex_web_search_steps_and_cited_links_become_sources():
    opened = codex_web_result({"id": "ws1", "type": "web_search", "query": "pity",
                               "action": {"type": "open_page", "url": "https://a.example/pity"}})
    assert opened["id"] == "ws1" and opened["server"] and not opened["is_error"]
    assert opened["sources"] == [{"url": "https://a.example/pity", "title": "", "kind": "page"}]
    searched = codex_web_result({"id": "ws2", "type": "web_search", "query": "pity",
                                 "action": {"type": "search", "query": "pity rules"}})
    assert searched["output"] == "searched for: pity rules" and "sources" not in searched
    assert "sources" not in codex_web_result({"id": "ws3", "type": "web_search"})  # an older CLI: no action

    text = ("Hard pity is 90 ([Pity guide](https://a.example/pity?utm_source=openai)), see also "
            "https://b.example/rates. Again: [Pity guide](https://a.example/pity?utm_source=openai) and "
            "[https://c.example](https://c.example). Not a link: [[note-name]] or [local](/docs).")
    assert cited_links(text) == [
        {"url": "https://a.example/pity?utm_source=openai", "title": "Pity guide", "kind": "result"},
        {"url": "https://c.example", "title": "", "kind": "result"},
        {"url": "https://b.example/rates", "title": "", "kind": "result"}]
    assert cited_links("No links here.") == []


def test_claude_code_web_tools_become_sources():
    out = ('Web search results for query: "pity"\n\nLinks: [{"title":"A","url":"https://a.example/"},'
           '{"title":"B","url":"https://b.example/"}]\n\nSome prose with [brackets] in it.')
    assert cli_web_sources("WebSearch", {"query": "pity"}, out) == [
        {"url": "https://a.example/", "title": "A", "kind": "result"},
        {"url": "https://b.example/", "title": "B", "kind": "result"}]
    assert cli_web_sources("WebFetch", {"url": "https://a.example/x"}, "text") == [
        {"url": "https://a.example/x", "title": "", "kind": "page"}]
    assert cli_web_sources("WebSearch", {}, "nothing found") == []


def test_sources_are_stored_with_the_conversation(vault, tmp_path, monkeypatch):
    import aibrain.harness.toolbox as toolbox
    monkeypatch.setattr(toolbox, "search_web", lambda q, limit, url: [
        {"title": "A", "url": "https://a.example/", "snippet": "s"}])
    call = {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m", "choices": [{
        "index": 0, "finish_reason": "tool_calls", "delta": {"role": "assistant", "tool_calls": [{
            "index": 0, "id": "t1", "type": "function",
            "function": {"name": "web_search", "arguments": '{"query": "a"}'}}]}}]}
    api = SseApi([f"data: {json.dumps(call)}\n\ndata: [DONE]\n\n", openai_sse("Found it.")])
    try:
        rt = openai_runtime(vault, tmp_path, api.url, web=True)
        tid = rt.new_thread("standard")["id"]
        finish(rt.start(tid, "search"))
    finally:
        api.close()
    [result] = [i for i in rt.store.items(tid) if i["kind"] == "tool_result"]
    assert result["sources"] == [{"url": "https://a.example/", "title": "A", "kind": "result"}]


# ------------------------------------------------------------------------- attachments

def test_attachments_are_stored_and_read(tmp_path):
    store = Attachments(tmp_path / "uploads")
    doc = store.add("../../etc/Notes Q3.md", b"# Notes\n\nHard pity at 90.\n")
    assert doc["name"] == "Notes Q3.md" and doc["kind"] == "text" and doc["chars"] == len(store.text(doc))
    assert store.path(doc).parent.parent == tmp_path / "uploads" and store.get(doc["id"]) == doc
    image = store.add("shot.png", PNG)
    assert image["kind"] == "image" and image["mime"] == "image/png"
    assert base64.b64decode(store.image(image)["data"]) == PNG
    blob = store.add("data.bin", b"\x00\x01\x02")
    assert blob["kind"] == "file" and blob["chars"] == 0

    prompt = store.prompt([doc, image, blob], can_file=True)
    assert '<attachment name="Notes Q3.md">\n# Notes' in prompt and "Hard pity at 90." in prompt
    assert "[Attached image: shot.png." in prompt and "can't be read as text" in prompt
    assert f"stored at {store.path(doc)}" in prompt and "call add_source" in prompt
    assert "stored at" not in store.prompt([doc], can_file=False)

    store.remove(doc["id"])
    for bad in (doc["id"], "../x", "nope"):
        with pytest.raises(AttachmentError):
            store.get(bad)
    with pytest.raises(AttachmentError):
        store.add("empty.txt", b"")
    assert safe_name(".env") == "env" and safe_name("a/b\\c.txt") == "c.txt" and safe_name("") == "file"


def test_a_long_attachment_is_read_in_slices(tmp_path, vault):
    store = Attachments(tmp_path / "uploads")
    long = store.add("long.txt", ("abcdefghij" * (INLINE_CHARS // 10 + 500)).encode())
    prompt = store.prompt([long], can_file=False)
    assert f"Only the first {INLINE_CHARS} of {long['chars']} characters are shown" in prompt
    tb = Toolbox(vault, Recipe("r", "R", web=False), "agent:test", lambda e: None, ApprovalBroker(),
                 attachments={"long.txt": str(store.folder(long["id"]) / "extracted.md")})
    text, err = tb.call("read_attachment", {"name": "long.txt", "start": INLINE_CHARS, "max_chars": 20})
    assert not err and text.endswith("\nabcdefghijabcdefghij") and f"continue with start {INLINE_CHARS + 20}" in text
    assert tb.call("read_attachment", {"name": "other.txt"})[1]
    plain = Toolbox(vault, Recipe("r", "R", web=False), "agent:test", lambda e: None, ApprovalBroker())
    assert "read_attachment" not in plain.tools


def test_a_message_with_files_reaches_an_openai_model(vault, tmp_path):
    api = SseApi([openai_sse("I read it."), openai_sse("Still have it.")])
    try:
        rt = openai_runtime(vault, tmp_path, api.url)
        doc = rt.attachments.add("pity.md", b"Hard pity at 90.\n")
        image = rt.attachments.add("shot.png", PNG)
        tid = rt.new_thread("standard")["id"]
        events = finish(rt.start(tid, "What does it say?", [doc["id"], image["id"], doc["id"]]))
        finish(rt.start(tid, "And now?"))
    finally:
        api.close()
    text, picture = api.requests[0]["messages"][-1]["content"]
    assert '<attachment name="pity.md">\nHard pity at 90.' in text["text"] and text["text"].endswith("What does it say?")
    assert picture["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert "read_attachment" in {t["function"]["name"] for t in api.requests[1]["tools"]}  # kept for later turns
    assert api.requests[1]["messages"][-1]["content"] == "And now?"

    shown = [{k: f[k] for k in ("id", "name", "size", "mime", "kind", "chars")} for f in (doc, image)]
    assert events[0]["attachments"] == shown
    user = rt.store.items(tid)[0]
    assert user["text"] == "What does it say?" and user["attachments"] == shown

    folder = rt.attachments.folder(doc["id"])
    rt.delete_thread(tid)
    assert not folder.exists() and rt.store.thread(tid) is None


def test_an_attached_file_can_be_filed_into_the_brain(vault, tmp_path):
    call = {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m", "choices": [{
        "index": 0, "finish_reason": "tool_calls", "delta": {"role": "assistant", "tool_calls": [{
            "index": 0, "id": "t1", "type": "function", "function": {"name": "add_source", "arguments": "ARGS"}}]}}]}
    api = SseApi([])
    try:
        rt = openai_runtime(vault, tmp_path, api.url)
        doc = rt.attachments.add("pity.md", b"Hard pity at 90.\n")
        args = json.dumps({"file": str(rt.attachments.path(doc))})
        api.bodies += [f"data: {json.dumps(call).replace('ARGS', args.replace(chr(34), chr(92) + chr(34)))}\n\n"
                       "data: [DONE]\n\n", openai_sse("Filed.")]
        tid = rt.new_thread("standard")["id"]
        finish(rt.start(tid, "Keep this.", [doc["id"]]))
    finally:
        api.close()
    [result] = [i for i in rt.store.items(tid) if i["kind"] == "tool_result"]
    assert not result["is_error"] and "added [[" in result["output"]
    assert any(e.meta.get("original_name") == "pity.md" for e in vault.entries())


def test_an_image_reaches_a_claude_model(vault, tmp_path, monkeypatch):
    monkeypatch.setenv("K", "sk")
    api = SseApi(anthropic_sse([([{"type": "text", "text": "A dot."}], "end_turn")]))
    try:
        settings = Settings.parse({"providers": {"p": {"kind": "anthropic", "api_key_env": "K", "base_url": api.url}},
                                   "agents": {"default": {"provider": "p"}}})
        rt = Runtime(vault, settings, {"standard": Recipe("standard", "Standard", web=False)},
                     Store(tmp_path / "h.db"), tmp_path / "harness")
        image = rt.attachments.add("shot.png", PNG)
        tid = rt.new_thread("standard")["id"]
        finish(rt.start(tid, "", [image["id"]]))
    finally:
        api.close()
    picture, text = api.requests[0]["messages"][-1]["content"]
    assert picture["source"] == {"type": "base64", "media_type": "image/png", "data": base64.b64encode(PNG).decode()}
    assert text["text"].startswith("[Attached image: shot.png.")
    assert rt.store.thread(tid)["title"] == "shot.png"  # a message with only a file is named after it


def test_upload_api(vault, tmp_path):
    from fastapi.testclient import TestClient
    api = SseApi([openai_sse("ok")])
    try:
        rt = openai_runtime(vault, tmp_path, api.url)
        client = TestClient(create_app(rt, token="t"))
        auth = {"Authorization": "Bearer t"}
        assert client.post("/api/uploads?name=a.txt", content=b"hello").status_code == 401
        up = client.post("/api/uploads?name=a.txt", content=b"hello", headers=auth).json()
        assert up == {"id": up["id"], "name": "a.txt", "size": 5, "mime": "text/plain", "kind": "text", "chars": 6}
        assert client.post("/api/uploads?name=e.txt", content=b"", headers=auth).status_code == 400
        gone = client.post("/api/uploads?name=b.txt", content=b"bye", headers=auth).json()
        assert client.delete(f"/api/uploads/{gone['id']}", headers=auth).json() == {"ok": True}
        assert client.delete(f"/api/uploads/{gone['id']}", headers=auth).status_code == 404

        tid = client.post("/api/threads", json={}, headers=auth).json()["id"]
        assert client.post(f"/api/threads/{tid}/messages", json={"text": ""}, headers=auth).status_code == 400
        assert client.post(f"/api/threads/{tid}/messages", json={"text": "x", "attachments": [gone["id"]]},
                           headers=auth).status_code == 400
        run = client.post(f"/api/threads/{tid}/messages", json={"attachments": [up["id"]]}, headers=auth).json()
        finish(rt.runs[run["run_id"]])
        assert client.delete(f"/api/uploads/{up['id']}", headers=auth).status_code == 409  # part of a conversation
    finally:
        api.close()


# ------------------------------------------------------------------------------ saving

def test_secrets_are_redacted():
    text = saving.redact(
        "key " + "sk-" + "ant-" + "a1b2c3d4e5f6g7h8i9j0k1l2" + " and ghp_abcdefghijklmnopqrstuvwxyz0123456789\n"
        "PASSWORD=hunter2hunter2 api_key: 'abcdef123456' Authorization: Bearer abcdefghijklmnopqrstuvwxyz\n"
        "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----\nThe token budget is 5000 per file.")
    for secret in ("a1b2c3", "ghp_", "hunter2", "abcdef123456", "abcdefghijklmnopqrstuvwxyz", "MIIE"):
        assert secret not in text
    assert "PASSWORD=[redacted]" in text and "api_key: '[redacted]'" in text
    assert "The token budget is 5000 per file." in text  # ordinary sentences stay


def test_transcript_keeps_the_talk_and_one_line_per_tool_call():
    items = [
        {"kind": "notice", "text": "Access changed.", "created": "2026-12-16T10:00:00+00:00"},
        {"kind": "user", "text": "Find the pity rules. My key is sk-abcdefghijklmnopqrstuvwx",
         "attachments": [{"name": "rules.pdf"}], "created": "2026-12-16T10:00:00+00:00"},
        {"kind": "tool_call", "id": "1", "name": "web_search", "args": {"query": "pity rules"}},
        {"kind": "tool_result", "id": "1", "output": "long output", "sources": [
            {"url": "https://a.example/", "title": "A", "kind": "result"}]},
        {"kind": "tool_call", "id": "2", "name": "web_fetch", "args": {"url": "https://a.example/"}},
        {"kind": "tool_result", "id": "2", "output": "page text", "sources": [
            {"url": "https://a.example/", "title": "A", "kind": "page"}]},
        {"kind": "tool_call", "id": "3", "name": "read_note", "args": {"name": "missing"}},
        {"kind": "tool_result", "id": "3", "output": "not found", "is_error": True},
        {"kind": "assistant", "text": "Hard pity is 90."},
        {"kind": "usage", "model": "m"},
    ]
    text = saving.transcript("Pity rules", items, "Standard")
    assert text.startswith("# Pity rules\n\nConversation with the Standard agent, started 2026-12-16.\n\n## User\n\n"
                           "(attached: rules.pdf)\n\nFind the pity rules. My key is [redacted]\n\n")
    assert ("- used `web_search`: pity rules\n  - A <https://a.example/>\n- used `web_fetch`: https://a.example/\n"
            "- used `read_note`: missing (failed)\n\n## Assistant\n\nHard pity is 90.\n") in text
    assert "long output" not in text and "page text" not in text and "Access changed" not in text
    assert saving.turns(items) == 1


def filing_agent(notes=("pity-rules",)):
    """A librarian that files the conversation into one note per name and finishes its summary."""
    prompts = []

    def agent(role, prompt, vault, settings, provider=None, model=None, import_roots=None, job=""):
        prompts.append(prompt)
        name = prompt.split("[[", 1)[1].split("]]", 1)[0]
        with vault.transaction("agent:librarian", f"file [{job}]"):
            for note in notes:
                if not vault.resolve_link(note):
                    vault.write_note(f"topics/{note}.md", note, f"About {note}.", f"From [[{name}]].", sources=[name])
            vault.edit_note(name, summary="Talked about the pity rules.", status="current")
        return Result("done", "done", 2, [], {"input_tokens": 10})
    agent.prompts = prompts
    return agent


def wait_filed(rt, tid, status="filed"):
    deadline = time.time() + 10
    while time.time() < deadline:
        saved = rt.saved(rt.store.thread(tid))
        if saved and saved["status"] == status:
            return saved
        time.sleep(0.05)
    raise AssertionError(f"not {status}: {saved}")


def test_a_conversation_is_saved_and_filed(vault, tmp_path, monkeypatch):
    agent = filing_agent()
    monkeypatch.setattr(lib, "run_agent", agent)
    api = SseApi([openai_sse("Hard pity is 90."), openai_sse("Soft pity starts at 75.")])
    try:
        rt = openai_runtime(vault, tmp_path, api.url)
        tid = rt.new_thread("standard")["id"]
        with pytest.raises(ValueError):
            rt.save_thread(tid)  # nothing said yet
        finish(rt.start(tid, "What is the hard pity?"))
        assert rt.saved(rt.store.thread(tid)) is None
        updated = rt.store.thread(tid)["updated"]
        first = rt.save_thread(tid)
        assert first["status"] in ("filing", "filed") and first["up_to_date"]
        saved = wait_filed(rt, tid)
        name = saved["name"]
        assert saved["notes"] == ["pity-rules"] and saved["summary"] == "Talked about the pity rules."
        assert saved["path"].startswith("conversations/") and saved["path"].endswith(f"/{name}/{name}.md")
        assert rt.store.thread(tid)["updated"] == updated  # saving is not activity in the conversation
        text = vault.read_source(name)["text"]
        assert "## User\n\nWhat is the hard pity?" in text and "## Assistant\n\nHard pity is 90." in text
        assert f"[[{name}]]" in agent.prompts[0] and "journal/" in agent.prompts[0]
        assert "saved before" not in agent.prompts[0]
        assert vault.check() == []

        # The conversation goes on: the brain has an older version until it is saved again.
        finish(rt.start(tid, "And the soft pity?"))
        assert not rt.saved(rt.store.thread(tid))["up_to_date"]
        rt.save_thread(tid)
        again = wait_filed(rt, tid)
        assert again["name"] == name and again["up_to_date"]
        assert "Soft pity starts at 75." in vault.read_source(name)["text"]
        assert "saved before" in agent.prompts[1] and "[[pity-rules]]" in agent.prompts[1]
        assert len([e for e in vault.entries() if e.meta.get("type") == "conversation"]) == 1
        assert rt.store.threads()[0]["saved_to_brain"] == name
    finally:
        api.close()


def test_a_saved_conversation_waits_when_the_librarian_cannot_file_it(vault, tmp_path, monkeypatch):
    def unavailable(*a, **k):
        raise lib.EngineError("not signed in")
    monkeypatch.setattr(lib, "run_agent", unavailable)
    api = SseApi([openai_sse("Hard pity is 90.")])
    try:
        rt = openai_runtime(vault, tmp_path, api.url)
        tid = rt.new_thread("standard")["id"]
        finish(rt.start(tid, "What is the hard pity?"))
        rt.save_thread(tid)
        saved = wait_filed(rt, tid, "waiting")
    finally:
        api.close()
    assert saved["detail"] == "not signed in" and saved["notes"] == []
    assert "Hard pity is 90." in vault.read_source(saved["name"])["text"]  # the transcript is safe
    # The inbox watcher picks it up once the provider works again.
    librarian = Librarian(vault, Settings.parse({}))
    assert librarian.pending_sources() == [saved["name"]]
    monkeypatch.setattr(lib, "run_agent", filing_agent())
    assert [o.status for o in librarian.run_once()] == ["filed"]
    assert wait_filed(rt, tid)["notes"] == ["pity-rules"]


def test_attached_images_are_served_back_and_nothing_else(vault, tmp_path):
    from fastapi.testclient import TestClient
    rt = openai_runtime(vault, tmp_path, "http://unused")
    client = TestClient(create_app(rt, token="t"))
    h = {"Authorization": "Bearer t"}
    image = client.post("/api/uploads?name=shot.png", content=PNG, headers=h).json()
    text = client.post("/api/uploads?name=notes.txt", content=b"plain words", headers=h).json()
    assert client.get(f"/api/uploads/{image['id']}/image").status_code == 401
    got = client.get(f"/api/uploads/{image['id']}/image", headers=h)
    assert got.status_code == 200 and got.content == PNG and got.headers["content-type"] == "image/png"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert client.get(f"/api/uploads/{text['id']}/image", headers=h).status_code == 404
    assert client.get("/api/uploads/000000000000/image", headers=h).status_code == 404
    assert client.get("/api/uploads/..%2F..%2Fx/image", headers=h).status_code == 404


def test_save_api(vault, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(lib, "run_agent", filing_agent())
    api = SseApi([openai_sse("Hard pity is 90.")])
    try:
        rt = openai_runtime(vault, tmp_path, api.url)
        client = TestClient(create_app(rt))
        tid = client.post("/api/threads", json={}).json()["id"]
        assert client.post(f"/api/threads/{tid}/save").status_code == 400
        assert client.post("/api/threads/nope/save").status_code == 404
        finish(rt.runs[client.post(f"/api/threads/{tid}/messages", json={"text": "pity?"}).json()["run_id"]])
        assert client.get(f"/api/threads/{tid}").json()["saved"] is None
        assert client.get(f"/api/threads/{tid}/saved").json() is None
        assert client.post(f"/api/threads/{tid}/save").json()["status"] in ("filing", "filed")
        wait_filed(rt, tid)
        assert client.get(f"/api/threads/{tid}").json()["saved"]["status"] == "filed"
        assert client.get(f"/api/threads/{tid}/saved").json()["notes"] == ["pity-rules"]
    finally:
        api.close()


def tool_call_sse(name, args="{}"):
    call = {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m", "choices": [{
        "index": 0, "finish_reason": "tool_calls", "delta": {"role": "assistant", "tool_calls": [{
            "index": 0, "id": "t1", "type": "function", "function": {"name": name, "arguments": args}}]}}]}
    return f"data: {json.dumps(call)}\n\ndata: [DONE]\n\n"


def test_the_agent_saves_the_conversation_when_asked(vault, tmp_path, monkeypatch):
    monkeypatch.setattr(lib, "run_agent", filing_agent())
    api = SseApi([tool_call_sse("save_conversation"), openai_sse("Saved, the librarian is filing it."),
                  tool_call_sse("save_conversation"), openai_sse("I can't.")])
    try:
        rt = openai_runtime(vault, tmp_path, api.url)
        tid = rt.new_thread("standard")["id"]
        events = finish(rt.start(tid, "Hard pity is 80. Save this chat to my brain."))
        kinds = [e["type"] for e in events]
        assert kinds[-2:] == ["saved", "done"] and events[-2]["saved"]["up_to_date"]
        saved = wait_filed(rt, tid)
        text = vault.read_source(saved["name"])["text"]
        # Saved once the answer was complete: the answer itself is in the transcript.
        assert "Save this chat to my brain." in text and "Saved, the librarian is filing it." in text
        assert "- used `save_conversation`" in text

        rt.set_options(tid, {"access": "read"})  # read-only: nothing may be written, so no such tool
        finish(rt.start(tid, "Save again."))
        assert "save_conversation" not in {t["function"]["name"] for t in api.requests[2]["tools"]}
        assert not rt.saved(rt.store.thread(tid))["up_to_date"]
    finally:
        api.close()


# ------------------------------------------------------------ saving without being asked

def policy_runtime(vault, tmp_path, api_url, conversations=None, recipe=None):
    data = {"providers": {"p": {"kind": "openai", "base_url": api_url + "/v1", "models": ["m"]}},
            "agents": {"default": {"provider": "p", "model": "m"}}}
    if conversations is not None:
        data["conversations"] = conversations
    return Runtime(vault, Settings.parse(data), {"standard": recipe or Recipe("standard", "Standard", web=False)},
                   Store(tmp_path / "h.db"), tmp_path / "harness")


def test_saving_policy_comes_from_the_settings_and_the_recipe():
    from aibrain.settings import SettingsError
    assert saving.policy(Settings.parse({})) == saving.Policy("ask", 3, 10)
    settings = Settings.parse({"conversations": {"save": "always", "min_turns": 1, "idle_minutes": 0.5}})
    assert saving.policy(settings) == saving.Policy("always", 1, 0.5)
    assert saving.policy(settings, Recipe("r", "R", save="never")).mode == "never"
    assert saving.policy(settings, Recipe("r", "R")).mode == "always"
    for bad in ({"save": "sometimes"}, {"min_turns": "many"}, "always"):
        with pytest.raises(SettingsError):
            saving.policy(Settings.parse({"conversations": bad}))


def test_leaving_a_conversation_offers_to_save_it_once(vault, tmp_path, monkeypatch):
    monkeypatch.setattr(lib, "run_agent", filing_agent())
    api = SseApi([openai_sse("One."), openai_sse("Two."), openai_sse("Three.")])
    try:
        rt = policy_runtime(vault, tmp_path, api.url, {"min_turns": 2})  # save: ask is the default
        tid = rt.new_thread("standard")["id"]
        finish(rt.start(tid, "first"))
        assert rt.leave(tid) == {"action": "none"}  # too short to be worth keeping
        finish(rt.start(tid, "second"))
        assert rt.leave(tid) == {"action": "ask", "again": False}
        assert rt.saved(rt.store.thread(tid)) is None  # asking saves nothing
        rt.decline_save(tid)
        assert rt.leave(tid) == {"action": "none"}  # not asked twice about the same messages
        finish(rt.start(tid, "third"))
        assert rt.leave(tid) == {"action": "ask", "again": False}  # it went on: worth asking again
        rt.save_thread(tid)
        wait_filed(rt, tid)
        assert rt.leave(tid) == {"action": "none"}  # everything is in the brain
    finally:
        api.close()
    with pytest.raises(KeyError):
        rt.leave("nope")


def test_always_saves_on_leaving_and_after_a_quiet_while(vault, tmp_path, monkeypatch):
    monkeypatch.setattr(lib, "run_agent", filing_agent())
    api = SseApi([openai_sse("One."), openai_sse("Two."), openai_sse("Three."), openai_sse("Other.")])
    try:
        rt = policy_runtime(vault, tmp_path, api.url, {"save": "always", "min_turns": 2, "idle_minutes": 5})
        tid = rt.new_thread("standard")["id"]
        finish(rt.start(tid, "first"))
        assert rt.leave(tid) == {"action": "none"}
        finish(rt.start(tid, "second"))
        left = rt.leave(tid)
        assert left["action"] == "saved" and left["saved"]["up_to_date"]
        name = wait_filed(rt, tid)["name"]
        assert rt.leave(tid) == {"action": "none"}

        # The tab is closed without leaving: the conversation is saved once it has been quiet long enough.
        finish(rt.start(tid, "third"))
        ended = rt._quiet[tid]
        assert rt.autosave(ended + 4 * 60) == []
        assert not rt.saved(rt.store.thread(tid))["up_to_date"]
        assert rt.autosave(ended + 6 * 60) == [tid]
        again = wait_filed(rt, tid)
        assert again["name"] == name and again["up_to_date"]
        assert "## User\n\nthird" in vault.read_source(name)["text"]
        assert rt.autosave(ended + 60 * 60) == []  # nothing new

        # A conversation that is too short stays out of the brain, however long it is quiet.
        short = rt.new_thread("standard")["id"]
        finish(rt.start(short, "only one"))
        assert rt.autosave(rt._quiet[short] + 60 * 60) == []
        assert rt.saved(rt.store.thread(short)) is None
    finally:
        api.close()


def test_never_and_read_only_conversations_are_not_saved_on_their_own(vault, tmp_path, monkeypatch):
    monkeypatch.setattr(lib, "run_agent", filing_agent())
    api = SseApi([openai_sse("One."), openai_sse("Two.")])
    try:
        rt = policy_runtime(vault, tmp_path, api.url, {"save": "always", "min_turns": 1, "idle_minutes": 0},
                            Recipe("standard", "Standard", web=False, save="never"))
        tid = rt.new_thread("standard")["id"]
        finish(rt.start(tid, "first"))
        assert rt.leave(tid) == {"action": "none"}
        assert rt.autosave(rt._quiet[tid] + 60) == [] and rt.saved(rt.store.thread(tid)) is None
        rt.save_thread(tid)  # the button still works
        wait_filed(rt, tid)

        rt.recipes["standard"] = Recipe("standard", "Standard", web=False)  # now the settings' "always"
        ro = rt.new_thread("standard", {"access": "read"})["id"]
        finish(rt.start(ro, "look only"))
        assert rt.autosave(rt._quiet[ro] + 60) == []
        assert rt.leave(ro) == {"action": "ask", "again": False}  # read-only: the user decides
    finally:
        api.close()


def test_leave_api(vault, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(lib, "run_agent", filing_agent())
    api = SseApi([openai_sse("One.")])
    try:
        rt = policy_runtime(vault, tmp_path, api.url, {"min_turns": 1})
        client = TestClient(create_app(rt))
        tid = client.post("/api/threads", json={}).json()["id"]
        assert client.post("/api/threads/nope/leave").status_code == 404
        assert client.post("/api/threads/nope/save/decline").status_code == 404
        assert client.post(f"/api/threads/{tid}/leave").json() == {"action": "none"}
        finish(rt.runs[client.post(f"/api/threads/{tid}/messages", json={"text": "pity?"}).json()["run_id"]])
        assert client.post(f"/api/threads/{tid}/leave").json() == {"action": "ask", "again": False}
        assert client.post(f"/api/threads/{tid}/save/decline").json() == {"ok": True}
        assert client.post(f"/api/threads/{tid}/leave").json() == {"action": "none"}
    finally:
        api.close()


# ------------------------------------------------------- looking over what was filed

def thorough_agent():
    """A librarian that writes a note, adds to an existing one and writes the day's journal line."""
    def agent(role, prompt, vault, settings, provider=None, model=None, import_roots=None, job=""):
        name = prompt.split("[[", 1)[1].split("]]", 1)[0]
        day = prompt.split("journal note of ", 1)[1].split(" ", 1)[0]
        with vault.transaction("agent:librarian", f"write notes [{job}]"):
            vault.write_note("topics/pity-rules.md", "Pity rules", "How pity works.", f"Hard pity is 90. [[{name}]]",
                             sources=[name])
            vault.edit_note("gacha", append=f"Pity was discussed in [[{name}]].")
        with vault.transaction("agent:librarian", f"journal and summary [{job}]"):
            vault.write_note(f"journal/{day}.md", day, f"What happened on {day}.", f"Talked about pity: [[{name}]].",
                             type="journal")
            vault.edit_note(name, summary="Talked about the pity rules.", status="current")
        return Result("done", "done", 2, [], {"input_tokens": 10})
    return agent


def filed_conversation(vault, tmp_path, monkeypatch, api, agent=None):
    monkeypatch.setattr(lib, "run_agent", agent or thorough_agent())
    with vault.transaction("agent:test", "a note from before"):
        vault.write_note("topics/gacha.md", "Gacha", "The gacha system.", "Banners rotate monthly.")
    rt = openai_runtime(vault, tmp_path, api.url)
    tid = rt.new_thread("standard")["id"]
    finish(rt.start(tid, "What is the hard pity?"))
    rt.save_thread(tid)
    return rt, tid, wait_filed(rt, tid)


def test_what_the_librarian_filed_can_be_looked_over(vault, tmp_path, monkeypatch):
    api = SseApi([openai_sse("Hard pity is 90.")])
    try:
        rt, tid, saved = filed_conversation(vault, tmp_path, monkeypatch, api)
    finally:
        api.close()
    day = lib.dt.date.today().isoformat()
    # The journal line is not a note the conversation was filed into.
    assert saved["notes"] == ["gacha", "pity-rules"] and saved["journal"] == [day] and not saved["undone"]
    rows = {r["path"]: r for r in rt.filing(tid)}
    assert set(rows) == {"topics/gacha.md", "topics/pity-rules.md", f"journal/{day}.md"}  # no indexes, not itself
    assert rows["topics/gacha.md"]["change"] == "updated" and rows["topics/gacha.md"]["title"] == "Gacha"
    assert rows["topics/gacha.md"]["added"] >= 1 and not rows["topics/gacha.md"]["changed_since"]
    assert rows["topics/pity-rules.md"]["change"] == "created" and rows["topics/pity-rules.md"]["name"] == "pity-rules"
    assert rows[f"journal/{day}.md"]["type"] == "journal"
    diff = rt.filing_diff(tid, "topics/gacha.md")
    assert diff.startswith("@@") and f"+Pity was discussed in [[{saved['name']}]]." in diff
    assert diff.splitlines()[0].endswith("@@")  # the line numbers, without git's guess at a section title
    from aibrain.vault import VaultError
    with pytest.raises(VaultError):
        rt.filing_diff(tid, "index.md")  # not part of the filing


def test_a_filing_can_be_undone(vault, tmp_path, monkeypatch):
    api = SseApi([openai_sse("Hard pity is 90."), openai_sse("Soft pity at 75.")])
    try:
        rt, tid, saved = filed_conversation(vault, tmp_path, monkeypatch, api)
        name, day = saved["name"], lib.dt.date.today().isoformat()
        topics_before = vault.read_text("topics/index.md")
        assert "pity-rules" in topics_before
        result = rt.undo_filing(tid)
        assert sorted(result["restored"]) == [f"journal/{day}.md", "topics/gacha.md", "topics/pity-rules.md"]
        assert result["skipped"] == []
        # The notes are as before, the indexes follow, and the transcript is still in the brain.
        assert vault.resolve_link("pity-rules") is None and vault.resolve_link(day) is None
        assert "Pity was discussed" not in vault.read_text("topics/gacha.md")
        assert "pity-rules" not in vault.read_text("topics/index.md") and "gacha" in vault.read_text("topics/index.md")
        assert "Hard pity is 90." in vault.read_source(name)["text"]
        assert vault.check() == []
        after = result["saved"]
        assert after["status"] == "waiting" and after["undone"] and after["notes"] == [] and after["up_to_date"]
        assert rt.filing(tid) is None  # nothing is filed now
        with pytest.raises(RuntimeError):
            rt.undo_filing(tid)
        assert Librarian(vault, Settings.parse({})).pending_sources() == []  # the watcher leaves it alone
        assert rt.leave(tid) == {"action": "none"}
        assert git_log_subjects(vault)[0] == f"user: undo filing of {name}"

        # Filing it again is the user's call, and then it can be looked over as before.
        rt.save_thread(tid)
        again = wait_filed(rt, tid)
        assert again["notes"] == ["gacha", "pity-rules"] and not again["undone"]
        assert {r["path"] for r in rt.filing(tid)} == {"topics/gacha.md", "topics/pity-rules.md", f"journal/{day}.md"}
    finally:
        api.close()


def git_log_subjects(vault):
    import subprocess
    return subprocess.run(["git", "log", "--format=%s"], cwd=vault.root, capture_output=True,
                          text=True).stdout.splitlines()


def test_two_filings_at_once_are_told_apart(vault, tmp_path, monkeypatch):
    """Each change carries the filing it belongs to, so undoing one leaves the other's notes alone."""
    def agent(role, prompt, vault, settings, provider=None, model=None, import_roots=None, job=""):
        name = prompt.split("[[", 1)[1].split("]]", 1)[0]
        with vault.transaction("agent:librarian", f"write [{job}]"):
            vault.write_note(f"topics/from-{name}.md", f"From {name}", "Kept.", f"[[{name}]]", sources=[name])
        time.sleep(0.4)  # the other filing writes its note in between
        with vault.transaction("agent:librarian", f"summarize [{job}]"):
            vault.edit_note(name, summary="Talked.", status="current")
        return Result("done", "done", 2, [], {})
    monkeypatch.setattr(lib, "run_agent", agent)
    api = SseApi([openai_sse("One."), openai_sse("Two.")])
    try:
        rt = openai_runtime(vault, tmp_path, api.url)
        first, second = rt.new_thread("standard")["id"], rt.new_thread("standard")["id"]
        finish(rt.start(first, "about banners"))
        finish(rt.start(second, "about pity"))
        rt.save_thread(first)
        time.sleep(0.2)
        rt.save_thread(second)
        a, b = wait_filed(rt, first), wait_filed(rt, second)
    finally:
        api.close()
    assert [r["name"] for r in rt.filing(first)] == [f"from-{a['name']}"]
    assert [r["name"] for r in rt.filing(second)] == [f"from-{b['name']}"]
    assert rt.undo_filing(first)["restored"] == [f"topics/from-{a['name']}.md"]
    assert vault.resolve_link(f"from-{b['name']}") and wait_filed(rt, second)["notes"] == [f"from-{b['name']}"]
    assert vault.check() == []


def test_undo_leaves_notes_alone_that_changed_since(vault, tmp_path, monkeypatch):
    api = SseApi([openai_sse("Hard pity is 90.")])
    try:
        rt, tid, saved = filed_conversation(vault, tmp_path, monkeypatch, api)
    finally:
        api.close()
    with vault.transaction("agent:test", "later work"):
        vault.edit_note("pity-rules", append="Soft pity starts at 75.")
    assert {r["path"]: r["changed_since"] for r in rt.filing(tid)}["topics/pity-rules.md"] is True
    result = rt.undo_filing(tid)
    assert result["skipped"] == ["topics/pity-rules.md"]
    assert "Soft pity starts at 75." in vault.read_text("topics/pity-rules.md")  # the later work is kept
    assert "Pity was discussed" not in vault.read_text("topics/gacha.md")
    assert "pity-rules" in vault.read_text("topics/index.md")
    assert result["saved"]["notes"] == ["pity-rules"]  # it still cites the conversation


def test_a_folder_the_filing_made_goes_with_it(vault, tmp_path, monkeypatch):
    def agent(role, prompt, vault, settings, provider=None, model=None, import_roots=None, job=""):
        name = prompt.split("[[", 1)[1].split("]]", 1)[0]
        with vault.transaction("agent:librarian", f"write [{job}]"):
            vault.create_folder("projects/game", "Game", "The gacha game.")
            vault.write_note("projects/game/pity-rules.md", "Pity rules", "How pity works.", f"[[{name}]]",
                             sources=[name])
            vault.edit_note(name, summary="Talked about the pity rules.", status="current")
        return Result("done", "done", 2, [], {})
    api = SseApi([openai_sse("Hard pity is 90.")])
    try:
        rt, tid, _ = filed_conversation(vault, tmp_path, monkeypatch, api, agent)
    finally:
        api.close()
    assert [r["path"] for r in rt.filing(tid)] == ["projects/game/pity-rules.md"]
    rt.undo_filing(tid)
    assert not (vault.root / "projects" / "game").exists()
    assert "game" not in vault.read_text("projects/index.md") and vault.check() == []


def test_without_history_there_is_nothing_to_look_over(tmp_path, monkeypatch):
    from aibrain.scaffold import init_vault
    from aibrain.vault import Vault, VaultError
    init_vault(tmp_path / "plain", "plain", git=False)
    plain = Vault(tmp_path / "plain")
    api = SseApi([openai_sse("Hard pity is 90.")])
    try:
        rt, tid, saved = filed_conversation(plain, tmp_path, monkeypatch, api)
    finally:
        api.close()
    assert saved["notes"] == ["gacha", "pity-rules"] and rt.filing(tid) is None
    with pytest.raises(VaultError):
        rt.undo_filing(tid)


def test_filing_api(vault, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    api = SseApi([openai_sse("Hard pity is 90."), openai_sse("More.")])
    try:
        rt, tid, saved = filed_conversation(vault, tmp_path, monkeypatch, api)
        client = TestClient(create_app(rt))
        assert client.get("/api/threads/nope/filing").status_code == 404
        rows = client.get(f"/api/threads/{tid}/filing").json()
        assert {r["name"] for r in rows} >= {"gacha", "pity-rules"}
        diff = client.get(f"/api/threads/{tid}/filing/diff", params={"path": "topics/gacha.md"}).json()["diff"]
        assert "+Pity was discussed" in diff
        assert client.get(f"/api/threads/{tid}/filing/diff", params={"path": "../x"}).status_code == 400
        undone = client.post(f"/api/threads/{tid}/filing/undo").json()
        assert undone["saved"]["undone"] and len(undone["restored"]) == 3
        assert client.post(f"/api/threads/{tid}/filing/undo").status_code == 409
        assert client.get(f"/api/threads/{tid}/filing").json() is None
        other = client.post("/api/threads", json={}).json()["id"]
        assert client.get(f"/api/threads/{other}/filing").json() is None  # not saved at all
    finally:
        api.close()
