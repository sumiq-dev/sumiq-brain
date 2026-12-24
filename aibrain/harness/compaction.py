"""Context window compaction for API-backed chat engines (AnthropicChat, OpenAIChat).

Prompt caching relies on keeping `state["messages"]` append-only while under budget, so compaction
only runs when the estimated prompt crosses a high-water mark (80% of budget) and trims down to a
low-water target (55% of budget) so subsequent turns regain cache hits.

Compaction preserves provider invariants (never splitting tool_use/tool_result or tool_calls/tool
pairs, and maintaining clean user/assistant alternation):
  1. Prune bulky tool outputs and old base64 images in turns older than the recent window.
  2. Collapse the oldest logical turns into a bounded conversation summary pair.
  3. If a single long tool-loop turn still exceeds the high-water mark, prune earlier tool outputs
     within that turn while keeping the latest tool results verbatim.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass

from ..settings import AgentSpec

DIGEST_HEADER = "[Earlier conversation compacted to fit the context window. Key points:]"
DIGEST_ACK = "Understood; continuing with the earlier conversation summary in mind."

DEFAULT_ANTHROPIC_CONTEXT = 160_000
DEFAULT_OPENAI_CONTEXT = 100_000
DEFAULT_LOCAL_CONTEXT = 32_000

HIGH_WATER_RATIO = 0.80
TARGET_RATIO = 0.55
TOOL_PRUNE_THRESHOLD = 400
TOOL_HEAD_CHARS = 180
TOOL_TAIL_CHARS = 120
MAX_DIGEST_CHARS = 6_000
IMAGE_TOKENS = 1_600


@dataclass
class CompactionReport:
    compacted: bool
    before_tokens: int
    after_tokens: int
    pruned_outputs: int = 0
    collapsed_turns: int = 0


def context_budget(spec: AgentSpec) -> int:
    """Effective context token budget for an API chat engine."""
    raw = spec.context_tokens or spec.provider.options.get("context_tokens")
    if raw is not None:
        return max(2_000, int(raw))
    if spec.provider.kind == "anthropic":
        return DEFAULT_ANTHROPIC_CONTEXT
    if spec.provider.kind == "openai" and spec.provider.options.get("base_url"):
        return DEFAULT_LOCAL_CONTEXT
    return DEFAULT_OPENAI_CONTEXT


def estimate_tokens(obj) -> int:
    """Fast, dependency-free token estimate (~4 chars/token; images counted at a fixed budget)."""
    if obj is None:
        return 0
    if isinstance(obj, str):
        return (len(obj) + 3) // 4 if obj else 0
    if isinstance(obj, (int, float, bool)):
        return 1
    if isinstance(obj, list):
        return sum(estimate_tokens(item) for item in obj)
    if isinstance(obj, dict):
        kind = obj.get("type")
        if kind in ("image", "image_url"):
            return IMAGE_TOKENS
        return 4 + sum(estimate_tokens(k) + estimate_tokens(v) for k, v in obj.items())
    return (len(str(obj)) + 3) // 4


def _compact_tool_text(text: str) -> str:
    if len(text) <= TOOL_PRUNE_THRESHOLD or text.startswith("[compacted tool output:"):
        return text
    head = text[:TOOL_HEAD_CHARS].rstrip()
    tail = text[-TOOL_TAIL_CHARS:].lstrip()
    return f"[compacted tool output: {len(text)} chars omitted]\n{head}\n…\n{tail}"


def _is_anthropic_tool_result(msg: dict) -> bool:
    if msg.get("role") != "user":
        return False
    content = msg.get("content")
    return isinstance(content, list) and bool(content) and all(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content
    )


def _split_turns(history: list[dict], kind: str) -> list[list[dict]]:
    """Group messages into logical turns without ever splitting tool-call/tool-result pairs."""
    turns: list[list[dict]] = []
    for msg in history:
        is_turn_start = (
            msg.get("role") == "user"
            and (kind != "anthropic" or not _is_anthropic_tool_result(msg))
        )
        if is_turn_start or not turns:
            turns.append([msg])
        else:
            turns[-1].append(msg)
    return turns


def _prune_message(msg: dict, kind: str) -> int:
    """Prune bulky tool results and old images inside one message in-place. Returns count pruned."""
    pruned = 0
    if kind == "anthropic":
        content = msg.get("content")
        if isinstance(content, list):
            new_blocks = []
            for block in content:
                if not isinstance(block, dict):
                    new_blocks.append(block)
                    continue
                btype = block.get("type")
                if btype == "tool_result":
                    body = block.get("content")
                    if isinstance(body, str) and len(body) > TOOL_PRUNE_THRESHOLD:
                        compacted = _compact_tool_text(body)
                        if compacted != body:
                            block = {**block, "content": compacted}
                            pruned += 1
                    elif isinstance(body, list):
                        text = "\n".join(str(c.get("text") or "") for c in body if isinstance(c, dict))
                        if len(text) > TOOL_PRUNE_THRESHOLD:
                            block = {**block, "content": _compact_tool_text(text)}
                            pruned += 1
                elif btype == "image":
                    block = {"type": "text", "text": "[compacted earlier image attachment]"}
                    pruned += 1
                new_blocks.append(block)
            msg["content"] = new_blocks
    else:
        if msg.get("role") == "tool":
            body = msg.get("content")
            if isinstance(body, str) and len(body) > TOOL_PRUNE_THRESHOLD:
                compacted = _compact_tool_text(body)
                if compacted != body:
                    msg["content"] = compacted
                    pruned += 1
        elif msg.get("role") == "user" and isinstance(msg.get("content"), list):
            new_parts = []
            for part in msg["content"]:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    new_parts.append({"type": "text", "text": "[compacted earlier image attachment]"})
                    pruned += 1
                else:
                    new_parts.append(part)
            msg["content"] = new_parts
    return pruned


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text" and item.get("text"):
                    parts.append(str(item["text"]))
                elif item.get("type") in ("image", "image_url"):
                    parts.append("[image]")
        return " ".join(parts)
    return ""


def _clip(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip() + "…"


def _is_digest_turn(turn: list[dict]) -> bool:
    if not turn or turn[0].get("role") != "user":
        return False
    return _text_of(turn[0].get("content")).startswith(DIGEST_HEADER)


def _summarize_turn(turn: list[dict], kind: str) -> list[str]:
    if _is_digest_turn(turn):
        lines = _text_of(turn[0].get("content")).splitlines()
        return [ln for ln in lines[1:] if ln.strip()]

    user_text = ""
    assistant_parts: list[str] = []
    tools_used: list[str] = []

    for msg in turn:
        role = msg.get("role")
        if role == "user" and not user_text:
            user_text = _text_of(msg.get("content"))
        elif role == "assistant":
            text = _text_of(msg.get("content"))
            if text:
                assistant_parts.append(text)
            if kind == "anthropic" and isinstance(msg.get("content"), list):
                for b in msg["content"]:
                    if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name"):
                        tools_used.append(str(b["name"]))
            elif kind != "anthropic":
                for tc in msg.get("tool_calls") or []:
                    name = (tc.get("function") or {}).get("name")
                    if name:
                        tools_used.append(str(name))

    entry = f"- User: {_clip(user_text, 220)}"
    if tools_used:
        unique = list(dict.fromkeys(tools_used))
        entry += f" | Tools: {', '.join(unique[:8])}"
    if assistant_parts:
        entry += f" | Assistant: {_clip(assistant_parts[-1], 280)}"
    return [entry]


def _build_digest_turn(collapsed: list[list[dict]], kind: str) -> list[dict]:
    bullets: list[str] = []
    for turn in collapsed:
        bullets.extend(_summarize_turn(turn, kind))
    # Keep the newest bullets within MAX_DIGEST_CHARS so repeated compactions stay bounded.
    kept: list[str] = []
    used = len(DIGEST_HEADER) + 1
    for line in reversed(bullets):
        if kept and used + len(line) + 1 > MAX_DIGEST_CHARS:
            break
        kept.append(line)
        used += len(line) + 1
    kept.reverse()
    if len(kept) < len(bullets):
        kept.insert(0, f"- ({len(bullets) - len(kept)} older turns omitted)")
    digest = DIGEST_HEADER + "\n" + "\n".join(kept)
    return [{"role": "user", "content": digest}, {"role": "assistant", "content": DIGEST_ACK}]


def _prune_within_turn(turn: list[dict], kind: str, keep_recent_results: int = 2) -> int:
    """Prune older tool results inside a single long tool-loop turn, leaving the newest intact."""
    if kind == "anthropic":
        result_indices = [i for i, m in enumerate(turn) if _is_anthropic_tool_result(m)]
    else:
        result_indices = [i for i, m in enumerate(turn) if m.get("role") == "tool"]
    cutoff = len(result_indices) - keep_recent_results
    if cutoff <= 0:
        return 0
    pruned = 0
    for idx in result_indices[:cutoff]:
        pruned += _prune_message(turn[idx], kind)
    return pruned


def compact_history(
    history: list[dict],
    *,
    kind: str,
    system: str,
    tools: list,
    budget: int,
    keep_recent_turns: int = 2,
) -> CompactionReport:
    """Compact `history` in-place when estimated tokens exceed 80% of `budget`."""
    overhead = estimate_tokens(system) + estimate_tokens(tools)
    before = overhead + estimate_tokens(history)
    high_water = int(budget * HIGH_WATER_RATIO)
    target = int(budget * TARGET_RATIO)
    if before <= high_water or not history:
        return CompactionReport(False, before, before)

    turns = _split_turns(copy.deepcopy(history), kind)
    pruned_outputs = 0
    collapsed_turns = 0

    # Stage 1: prune bulky tool outputs and images in turns older than the recent window.
    older_end = max(0, len(turns) - max(1, keep_recent_turns))
    for turn in turns[:older_end]:
        for msg in turn:
            pruned_outputs += _prune_message(msg, kind)

    current = [m for t in turns for m in t]
    after = overhead + estimate_tokens(current)

    # Stage 2: collapse oldest turns into a single bounded digest turn pair.
    if after > target and len(turns) > 1:
        collapsed: list[list[dict]] = []
        remaining = list(turns)
        if _is_digest_turn(remaining[0]) and len(remaining) > 2:
            collapsed.append(remaining.pop(0))
        while len(remaining) > 1:
            if not collapsed and len(remaining) == 2 and _is_digest_turn(remaining[0]):
                break
            turn = remaining.pop(0)
            collapsed.append(turn)
            if not _is_digest_turn(turn):
                collapsed_turns += 1
            digest_turn = _build_digest_turn(collapsed, kind)
            candidate = digest_turn + [m for t in remaining for m in t]
            after = overhead + estimate_tokens(candidate)
            current = candidate
            turns = [digest_turn, *remaining]
            if after <= target:
                break

    # Stage 3: if a single active turn still exceeds high_water, prune its older tool outputs.
    if after > high_water and turns:
        pruned_outputs += _prune_within_turn(turns[-1], kind, keep_recent_results=2)
        current = [m for t in turns for m in t]
        after = overhead + estimate_tokens(current)

    if after < before or pruned_outputs or collapsed_turns:
        history[:] = current
        return CompactionReport(True, before, after, pruned_outputs, collapsed_turns)
    return CompactionReport(False, before, before)
