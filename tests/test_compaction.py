"""Tests for API chat context compaction (AnthropicChat and OpenAIChat) and navigator prompt rules."""

import json

from aibrain.agents import NAVIGATOR
from aibrain.harness.compaction import (
    DIGEST_ACK,
    DIGEST_HEADER,
    MAX_DIGEST_CHARS,
    compact_history,
    context_budget,
)
from aibrain.harness.recipes import Recipe
from aibrain.harness.runtime import Runtime
from aibrain.harness.store import Store
from aibrain.settings import Settings
from test_harness import SseApi, anthropic_sse, finish, make_runtime


def _anthropic_tool_turn(user_text: str, tool_id: str, tool_out: str, reply: str) -> list[dict]:
    return [
        {"role": "user", "content": user_text},
        {"role": "assistant", "content": [{"type": "tool_use", "id": tool_id, "name": "read_note", "input": {"name": "a"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_id, "content": tool_out, "is_error": False}]},
        {"role": "assistant", "content": [{"type": "text", "text": reply}]},
    ]


def _openai_tool_turn(user_text: str, tool_id: str, tool_out: str, reply: str) -> list[dict]:
    return [
        {"role": "user", "content": user_text},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": tool_id, "type": "function", "function": {"name": "read_note", "arguments": '{"name":"a"}'}}]},
        {"role": "tool", "tool_call_id": tool_id, "content": tool_out},
        {"role": "assistant", "content": reply},
    ]


def _assert_anthropic_valid(history: list[dict]) -> None:
    """Every tool_use assistant message is followed immediately by matching tool_result ids."""
    assert history and history[0]["role"] == "user"
    for i, msg in enumerate(history):
        if msg["role"] == "assistant" and isinstance(msg.get("content"), list):
            uses = [b["id"] for b in msg["content"] if isinstance(b, dict) and b.get("type") == "tool_use"]
            if uses:
                nxt = history[i + 1]
                assert nxt["role"] == "user" and isinstance(nxt["content"], list)
                got = [b["tool_use_id"] for b in nxt["content"] if b.get("type") == "tool_result"]
                assert got == uses
        if msg["role"] == "user" and isinstance(msg.get("content"), list):
            if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in msg["content"]):
                assert i > 0 and history[i - 1]["role"] == "assistant"


def _assert_openai_valid(history: list[dict]) -> None:
    """Every assistant tool_calls message is followed by matching role=tool messages."""
    assert history and history[0]["role"] == "user"
    i = 0
    while i < len(history):
        msg = history[i]
        assert msg["role"] != "tool", f"orphan tool message at {i}"
        if msg["role"] == "assistant" and msg.get("tool_calls"):
            ids = [tc["id"] for tc in msg["tool_calls"]]
            got = []
            for _ in ids:
                i += 1
                assert history[i]["role"] == "tool"
                got.append(history[i]["tool_call_id"])
            assert got == ids
        i += 1


def test_no_compaction_when_under_budget():
    history = _anthropic_tool_turn("Hi", "t1", "x" * 2000, "Hello")
    snapshot = json.dumps(history)
    report = compact_history(history, kind="anthropic", system="sys", tools=[], budget=50_000)
    assert not report.compacted
    assert json.dumps(history) == snapshot  # untouched -> preserves prompt cache


def test_stage1_prunes_old_tool_outputs_and_images_keeping_recent_turns():
    big = "A" * 8000
    history = (
        [{"role": "user", "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "abc"}},
                                      {"type": "text", "text": "look at this"}]},
         {"role": "assistant", "content": [{"type": "text", "text": "seen"}]}]
        + _anthropic_tool_turn("turn 2", "t2", big, "reply 2")
        + _anthropic_tool_turn("turn 3", "t3", big, "reply 3")
        + _anthropic_tool_turn("turn 4", "t4", big, "reply 4")
    )
    # Budget chosen so before (~7890) > high_water (7200), and pruning old turns (1 & 2) drops under target (4950).
    report = compact_history(history, kind="anthropic", system="sys", tools=[], budget=9_000, keep_recent_turns=2)
    assert report.compacted and report.pruned_outputs >= 2 and report.collapsed_turns == 0
    assert report.after_tokens < report.before_tokens
    _assert_anthropic_valid(history)
    # Turn 1 image replaced; turn 2 tool output pruned; turn 3 & 4 tool outputs kept verbatim.
    assert history[0]["content"][0] == {"type": "text", "text": "[compacted earlier image attachment]"}
    assert "[compacted tool output:" in history[4]["content"][0]["content"]
    assert history[-2]["content"][0]["content"] == big


def test_stage2_collapses_old_turns_cleanly_for_both_providers():
    for kind, builder, check in (
        ("anthropic", _anthropic_tool_turn, _assert_anthropic_valid),
        ("openai", _openai_tool_turn, _assert_openai_valid),
    ):
        history = []
        for n in range(12):
            history.extend(builder(f"Question {n}: " + "q" * 300, f"c{n}", f"Output {n}: " + "z" * 1500, f"Answer {n}: " + "a" * 300))

        report = compact_history(history, kind=kind, system="sys", tools=[], budget=2_500, keep_recent_turns=2)
        assert report.compacted and report.collapsed_turns >= 1
        assert report.after_tokens < report.before_tokens
        check(history)
        assert history[0]["role"] == "user" and history[0]["content"].startswith(DIGEST_HEADER)
        assert history[1] == {"role": "assistant", "content": DIGEST_ACK}
        # Repeated compaction folds the prior digest without unbounded growth.
        for n in range(12, 24):
            history.extend(builder(f"Question {n}: " + "q" * 300, f"c{n}", f"Output {n}: " + "z" * 1500, f"Answer {n}: " + "a" * 300))
        report2 = compact_history(history, kind=kind, system="sys", tools=[], budget=2_500, keep_recent_turns=2)
        assert report2.compacted
        check(history)
        assert len(history[0]["content"]) <= MAX_DIGEST_CHARS + 120


def test_stage3_prunes_within_single_huge_tool_loop_turn():
    history = [{"role": "user", "content": "Inspect all files"}]
    for i in range(6):
        history.append({"role": "assistant", "content": None, "tool_calls": [
            {"id": f"call_{i}", "type": "function", "function": {"name": "fs_read", "arguments": "{}"}}]})
        history.append({"role": "tool", "tool_call_id": f"call_{i}", "content": f"FILE {i}: " + "x" * 4000})

    report = compact_history(history, kind="openai", system="sys", tools=[], budget=4_000)
    assert report.compacted and report.pruned_outputs == 4
    _assert_openai_valid(history)
    # First 4 tool outputs compacted; last 2 preserved verbatim.
    tool_msgs = [m for m in history if m["role"] == "tool"]
    assert all("[compacted tool output:" in m["content"] for m in tool_msgs[:4])
    assert all(m["content"].startswith("FILE ") and len(m["content"]) > 4000 for m in tool_msgs[4:])


def test_context_budget_defaults_and_override():
    s = Settings.parse({
        "providers": {
            "ant": {"kind": "anthropic", "api_key_env": "K"},
            "oai": {"kind": "openai", "api_key_env": "K"},
            "local": {"kind": "openai", "base_url": "http://ollama:11434/v1"},
            "custom": {"kind": "openai", "base_url": "http://ollama:11434/v1", "context_tokens": 64000},
        },
        "agents": {
            "default": {"provider": "ant"},
            "chat": {"provider": "ant", "context_tokens": 12000},
        },
    })
    assert context_budget(s.agent("navigator", "ant")) == 160_000
    assert context_budget(s.agent("navigator", "oai")) == 100_000
    assert context_budget(s.agent("navigator", "local")) == 32_000
    assert context_budget(s.agent("navigator", "custom")) == 64_000
    assert context_budget(s.agent("chat")) == 12_000


def test_anthropic_chat_compacts_live_and_emits_notice(vault, tmp_path, monkeypatch):
    monkeypatch.setenv("K", "test-key")
    api = SseApi(anthropic_sse([
        ([{"type": "text", "text": "Reply 1 " + "r" * 3000}], "end_turn"),
        ([{"type": "text", "text": "Reply 2 " + "r" * 3000}], "end_turn"),
        ([{"type": "text", "text": "Reply 3 done"}], "end_turn"),
    ]))
    try:
        rt = make_runtime(vault, tmp_path, {"kind": "anthropic", "api_key_env": "K",
                                            "base_url": api.url, "context_tokens": 2000})
        tid = rt.new_thread("standard")["id"]
        finish(rt.start(tid, "Turn 1 " + "u" * 3000))
        finish(rt.start(tid, "Turn 2 " + "u" * 3000))
        events3 = finish(rt.start(tid, "Turn 3 short question"))
    finally:
        api.close()

    thread = rt.store.thread(tid)
    assert thread["state"].get("compactions", 0) >= 1
    assert any(e["type"] == "notice" and "Compacted earlier conversation context" in e["text"]
               for e in events3)
    sent_messages = api.requests[-1]["messages"]
    _assert_anthropic_valid(sent_messages)
    assert sent_messages[0]["content"].startswith(DIGEST_HEADER)


def _openai_sse(replies: list[str]) -> list[str]:
    bodies = []
    for text in replies:
        chunk = {"id": "c1", "object": "chat.completion.chunk", "choices": [
            {"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]}
        done = {"id": "c1", "object": "chat.completion.chunk", "choices": [
            {"index": 0, "delta": {}, "finish_reason": "stop"}]}
        bodies.append(f"data: {json.dumps(chunk)}\n\ndata: {json.dumps(done)}\n\ndata: [DONE]\n\n")
    return bodies


def test_openai_chat_compacts_live_and_emits_notice(vault, tmp_path):
    api = SseApi(_openai_sse([
        "Reply 1 " + "r" * 3000,
        "Reply 2 " + "r" * 3000,
        "Reply 3 done",
    ]))
    try:
        settings = Settings.parse({
            "providers": {"p": {"kind": "openai", "base_url": api.url, "context_tokens": 2000}},
            "agents": {"default": {"provider": "p", "model": "local-test"}},
        })
        rt = Runtime(vault, settings, {"standard": Recipe("standard", "Standard", web=False)},
                     Store(tmp_path / "h.db"), tmp_path / "harness")
        tid = rt.new_thread("standard")["id"]
        finish(rt.start(tid, "Turn 1 " + "u" * 3000))
        finish(rt.start(tid, "Turn 2 " + "u" * 3000))
        events3 = finish(rt.start(tid, "Turn 3 short question"))
    finally:
        api.close()

    thread = rt.store.thread(tid)
    assert thread["state"].get("compactions", 0) >= 1
    assert any(e["type"] == "notice" and "Compacted earlier conversation context" in e["text"]
               for e in events3)
    sent_messages = api.requests[-1]["messages"]
    assert sent_messages[0]["role"] == "system"
    _assert_openai_valid(sent_messages[1:])
    assert sent_messages[1]["content"].startswith(DIGEST_HEADER)


def test_navigator_prompt_specifies_budget_parallel_and_dead_end():
    assert "6 reads or fewer" in NAVIGATOR
    assert "in parallel" in NAVIGATOR
    assert "summaries" in NAVIGATOR
    assert "never call search after reading only the root index" in NAVIGATOR.lower()
