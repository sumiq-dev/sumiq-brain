"""Tests for privacy.local_only_paths: glob matching, local provider detection, tool enforcement,
gardener/librarian routing, CLI --block-path, and preventing local-to-cloud chat leakage."""

from __future__ import annotations

import json

import pytest

from aibrain import librarian as lib
from aibrain.engines import Result
from aibrain.gardener import Gardener
from aibrain.librarian import Librarian
from aibrain.privacy import is_local_only, is_local_url
from aibrain.settings import Provider, Settings
from aibrain.tools import Context, call
from aibrain.vault import VaultError

from test_harness import finish, make_runtime


def test_local_only_glob_matching():
    patterns = ["areas/finance/**", "areas/health", "topics/secret-*.md"]
    assert is_local_only("areas/finance", patterns)
    assert is_local_only("areas/finance/index.md", patterns)
    assert is_local_only("areas/finance/2026/taxes.md", patterns)
    assert is_local_only("areas/health/doctor.md", patterns)
    assert is_local_only("topics/secret-keys.md", patterns)
    assert not is_local_only("areas/finance-public/note.md", patterns)
    assert not is_local_only("areas/index.md", patterns)
    assert not is_local_only("projects/game/gacha.md", patterns)


def test_local_provider_detection():
    assert is_local_url("http://localhost:11434/v1")
    assert is_local_url("http://127.0.0.1:8080/v1")
    assert is_local_url("http://ollama:11434/v1")
    assert is_local_url("http://ollama.internal:11434/v1")
    assert is_local_url("http://192.168.1.20:11434/v1")
    assert not is_local_url("https://api.openai.com/v1")
    assert not is_local_url("https://openrouter.ai/api/v1")
    assert not is_local_url(None)

    assert Provider("local", "openai", {"base_url": "http://ollama:11434/v1"}).is_local()
    assert not Provider("openai", "openai", {}).is_local()
    assert not Provider("or", "openai", {"base_url": "https://openrouter.ai/api/v1"}).is_local()
    assert not Provider("claude", "claude_code", {}).is_local()
    assert not Provider("agy", "antigravity", {}).is_local()
    # Explicit override always wins.
    assert Provider("custom", "openai", {"base_url": "https://private.corp/v1", "local": True}).is_local()
    assert not Provider("fake-local", "openai", {"base_url": "http://localhost:11434/v1", "local": False}).is_local()


def _seed_private(vault):
    ctx = Context("agent:local")
    call(vault, "create_folder", {"path": "areas/finance", "title": "Finance",
                                  "summary": "Bank accounts, taxes and invoices."}, ctx)
    call(vault, "write_note", {"path": "areas/finance/taxes-2026.md", "title": "Taxes 2026",
                               "summary": "IBAN DE89 and VAT return.",
                               "body": "Paid 4200 EUR VAT on 2026-12-01."}, ctx)
    call(vault, "write_note", {"path": "topics/public-note.md", "title": "Public note",
                               "summary": "Ordinary note linking to taxes.",
                               "body": "Public info. See [[taxes-2026]].",
                               "related": ["taxes-2026"]}, ctx)


def test_tools_enforce_blocked_paths_for_cloud_and_allow_local(vault):
    _seed_private(vault)
    patterns = ["areas/finance/**"]
    cloud = Context("agent:cloud", blocked_paths=patterns)
    local = Context("agent:local", local_only_paths=patterns)

    # Outline hides private folder from cloud, shows it to local.
    assert "areas/finance" not in vault.outline(blocked_paths=patterns)
    assert "areas/finance" in vault.outline()

    # Parent index hides private child line from cloud.
    areas_index = call(vault, "read_index", {"path": "areas"}, cloud)
    assert "areas/finance" not in areas_index and "Bank accounts" not in areas_index
    assert "areas/finance" in call(vault, "read_index", {"path": "areas"}, local)

    # Direct reads and writes in blocked paths are refused for cloud.
    with pytest.raises(VaultError, match="restricted to local models"):
        call(vault, "read_index", {"path": "areas/finance"}, cloud)
    with pytest.raises(VaultError, match="restricted to local models"):
        call(vault, "read_note", {"name": "taxes-2026"}, cloud)
    with pytest.raises(VaultError, match="restricted to local models"):
        call(vault, "write_note", {"path": "areas/finance/new.md", "title": "New",
                                   "summary": "Blocked.", "body": "Nope."}, cloud)
    with pytest.raises(VaultError, match="restricted to local models"):
        call(vault, "edit_note", {"name": "taxes-2026", "append": "leak"}, cloud)
    with pytest.raises(VaultError, match="restricted to local models"):
        call(vault, "move_note", {"name": "public-note", "folder": "areas/finance"}, cloud)
    with pytest.raises(VaultError, match="restricted to local models"):
        call(vault, "link", {"source": "public-note", "target": "taxes-2026"}, cloud)

    # Search, follow_links and recent do not leak private content to cloud.
    assert call(vault, "search", {"query": "4200 VAT"}, cloud) == "no results"
    assert "taxes-2026" in call(vault, "search", {"query": "4200 VAT"}, local)
    assert "taxes-2026" not in call(vault, "follow_links", {"name": "public-note"}, cloud)
    assert "taxes-2026" in call(vault, "follow_links", {"name": "public-note"}, local)
    assert "areas/finance" not in call(vault, "recent", {"n": 20}, cloud)

    # Local access marks the context as having touched local-only content.
    assert local.touched_local_only is False
    assert "4200 EUR" in call(vault, "read_note", {"name": "taxes-2026"}, local)
    assert local.touched_local_only is True


def test_gardener_skips_private_issues_on_cloud_provider(vault):
    _seed_private(vault)
    # Introduce a broken link inside a private note and one inside a public note.
    ctx = Context("agent:local")
    call(vault, "edit_note", {"name": "taxes-2026", "append": "See [[missing-private]]."}, ctx)
    call(vault, "edit_note", {"name": "public-note", "append": "See [[missing-public]]."}, ctx)
    settings = Settings.parse({
        "providers": {"cloud": {"kind": "anthropic"}},
        "agents": {"default": {"provider": "cloud"}},
        "privacy": {"local_only_paths": ["areas/finance/**"]},
    })
    survey = Gardener(vault, settings).survey()
    assert [i["path"] for i in survey["work"]] == ["topics/public-note.md"]
    assert any(i["path"] == "areas/finance/taxes-2026.md" and "local models" in i["reason"] for i in survey["left"])


def test_librarian_routes_local_only_conversation_to_local_provider(vault, monkeypatch):
    with vault.lock, vault.transaction("agent:chat", "save private chat"):
        saved = vault.save_conversation("Tax planning", "## User\n\nVAT details\n", local_only=True)

    # Without any local provider configured: refuses instead of leaking to cloud.
    cloud_only = Settings.parse({
        "providers": {"cloud": {"kind": "anthropic"}},
        "agents": {"default": {"provider": "cloud"}},
        "privacy": {"local_only_paths": ["areas/finance/**"]},
    })
    monkeypatch.setattr(lib, "run_agent", lambda *a, **k: pytest.fail("must not send private chat to cloud"))
    outcome = Librarian(vault, cloud_only, log=lambda m: None).file_source(saved["name"])
    assert outcome.status == "failed" and "local-only" in outcome.detail

    # Cloud model also cannot read a local_only conversation via read_source / read_note / search.
    cloud_ctx = Context("agent:cloud", blocked_paths=["areas/finance/**"])
    with pytest.raises(VaultError, match="restricted to local models"):
        call(vault, "read_source", {"name": saved["name"]}, cloud_ctx)
    assert call(vault, "search", {"query": "VAT details"}, cloud_ctx) == "no results"

    # With a local provider configured: Librarian automatically routes the filing to it.
    with_local = Settings.parse({
        "providers": {"cloud": {"kind": "anthropic"},
                      "local": {"kind": "openai", "base_url": "http://ollama:11434/v1"}},
        "agents": {"default": {"provider": "cloud"}, "local": {"provider": "local", "model": "qwen3"}},
        "privacy": {"local_only_paths": ["areas/finance/**"]},
    })
    seen = []

    def fake_run(role, prompt, v, settings, provider=None, model=None, *a, **k):
        seen.append((provider, model))
        c = Context("agent:librarian")
        call(v, "edit_note", {"name": saved["name"], "summary": "Tax chat.", "status": "current"}, c)
        return Result("filed locally")

    monkeypatch.setattr(lib, "run_agent", fake_run)
    outcome = Librarian(vault, with_local, log=lambda m: None).file_source(saved["name"])
    assert outcome.status == "filed" and seen == [("local", "qwen3")]


def test_chat_blocks_switching_to_cloud_after_reading_private_note(vault, tmp_path):
    from test_harness import SseApi

    def sse(chunks):
        return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"

    _seed_private(vault)
    # Local model reads the private note on turn 1, then replies.
    local_api = SseApi([
        sse([
            {"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": "qwen3",
             "choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "c1", "type": "function",
                         "function": {"name": "read_note", "arguments": json.dumps({"name": "taxes-2026"})}}]},
                         "finish_reason": None}]},
            {"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": "qwen3",
             "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
        ]),
        sse([
            {"id": "c2", "object": "chat.completion.chunk", "created": 0, "model": "qwen3",
             "choices": [{"index": 0, "delta": {"content": "Your VAT was 4200 EUR."}, "finish_reason": None}]},
            {"id": "c2", "object": "chat.completion.chunk", "created": 0, "model": "qwen3",
             "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        ]),
    ])
    try:
        settings = Settings.parse({
            "providers": {
                "local": {"kind": "openai", "base_url": local_api.url + "/v1"},
                "cloud": {"kind": "anthropic", "api_key_env": "TEST_CLOUD_KEY"},
            },
            "agents": {"default": {"provider": "local", "model": "qwen3"}},
            "privacy": {"local_only_paths": ["areas/finance/**"]},
        })
        rt = make_runtime(vault, tmp_path, {"kind": "openai", "base_url": local_api.url + "/v1"})
        rt.settings = settings
        tid = rt.new_thread("standard")["id"]
        events = finish(rt.start(tid, "What was my VAT?"))
        assert any(e["type"] == "text" and "4200 EUR" in e["delta"] for e in events)
        assert rt.store.thread(tid)["state"]["touched_local_only"] is True

        # Switching to the cloud provider must be blocked.
        rt.set_options(tid, {"provider": "cloud", "model": "claude-opus-5-5"})
        events = finish(rt.start(tid, "Summarize that"))
        assert any(e["type"] == "error" and "cannot be switched to a cloud provider" in e["message"] for e in events)

        # Saving this conversation marks it local_only in the vault.
        saved = rt.save_thread(tid)
        assert vault.load(saved["path"]).meta.get("local_only") is True
    finally:
        local_api.close()
