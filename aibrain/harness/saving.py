"""Saving a conversation into the brain (docs/DESIGN.md §8.4): a cleaned transcript goes to
conversations/, and the librarian files what is worth keeping into notes that cite it."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..settings import Settings, SettingsError

MODES = ("always", "ask", "never")


@dataclass(frozen=True)
class Policy:
    """When conversations go into the brain without the user pressing Save (`conversations:` in the
    platform settings). The Save button and the agent's save_conversation tool work whatever this says."""
    mode: str = "ask"          # always: saved on leaving, or once it has been quiet | ask: offered on leaving | never
    min_turns: int = 3         # shorter conversations are neither saved nor offered
    idle_minutes: float = 10   # always: how long a conversation is quiet before it is saved
    keep_transcript: bool = True  # false: drop transcript.md once the librarian finishes distilling notes


def policy(settings: Settings, recipe=None) -> Policy:
    """The saving policy for a recipe's conversations: the settings, with the recipe's own `save` on top."""
    conf = settings.extras.get("conversations") or {}
    if not isinstance(conf, dict):
        raise SettingsError("conversations: must be a mapping (save, min_turns, idle_minutes, keep_transcript)")
    mode = getattr(recipe, "save", None) or conf.get("save", Policy.mode)
    if mode not in MODES:
        raise SettingsError(f"conversations.save must be one of {', '.join(MODES)}, not {mode!r}")
    try:
        min_turns = max(1, int(conf.get("min_turns", Policy.min_turns)))
        idle = max(0.0, float(conf.get("idle_minutes", Policy.idle_minutes)))
    except (TypeError, ValueError):
        raise SettingsError("conversations.min_turns and conversations.idle_minutes must be numbers")
    keep_raw = conf.get("keep_transcript", Policy.keep_transcript)
    if not isinstance(keep_raw, bool):
        raise SettingsError("conversations.keep_transcript must be true or false")
    return Policy(mode, min_turns, idle, keep_raw)

# Things that must never reach the brain. Pattern matching can't catch every secret, but it catches
# the ones that are recognizable as such.
_SECRETS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{20,}"),                      # OpenAI / Anthropic / Stripe style
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}"),  # GitHub
    re.compile(r"\b(?:xox[abprs]|hf|glpat|npm)[-_][A-Za-z0-9_-]{16,}"),     # Slack, Hugging Face, GitLab, npm
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                                    # AWS access key id
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),                               # Google API key
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),  # JWT
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{20,}=*"),
]
# name = value, where the name says it is a secret: keep the name, drop the value
_ASSIGNED = re.compile(
    r"(?i)\b((?:[a-z0-9_-]*(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key))"
    r"""["']?\s*[:=]\s*)(["']?)([^\s"',;]{6,})\2""")
REDACTED = "[redacted]"


def redact(text: str) -> str:
    for pattern in _SECRETS:
        text = pattern.sub(REDACTED, text)
    return _ASSIGNED.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}{m.group(2)}", text)


def _tool_line(call: dict, result: dict | None) -> str:
    """One line for a tool call; web searches and pages keep their addresses, so findings stay checkable."""
    args = call.get("args") or {}
    arg = next((str(args[k]) for k in ("query", "url", "path", "name", "command", "file", "pattern") if args.get(k)), "")
    line = f"- used `{call.get('name')}`" + (f": {arg[:200]}" if arg else "")
    if result is None:
        return line
    if result.get("is_error"):
        return line + " (failed)"
    sources = [s for s in result.get("sources") or [] if s.get("url")]
    if sources and not any(s.get("kind") == "page" for s in sources):  # search results
        line += "".join(f"\n  - {s.get('title') or s['url']} <{s['url']}>" for s in sources[:8])
    return line


def transcript(title: str, items: list[dict], agent: str) -> str:
    """The conversation as markdown: what was said, tool calls as one line each, secrets redacted."""
    results = {i.get("id"): i for i in items if i["kind"] == "tool_result" and i.get("id")}
    started = items[0]["created"][:10] if items else ""
    out = [f"# {title}", f"Conversation with the {agent} agent" + (f", started {started}." if started else ".")]
    tools: list[str] = []

    def flush_tools():
        if tools:
            out.append("\n".join(tools))
            tools.clear()

    for i in items:
        kind = i["kind"]
        if kind == "tool_call":
            tools.append(_tool_line(i, results.get(i.get("id"))))
            continue
        if kind not in ("user", "assistant"):
            continue
        flush_tools()
        text = (i.get("text") or "").strip()
        if kind == "user":
            files = ", ".join(a["name"] for a in i.get("attachments") or [])
            text = "\n\n".join(p for p in (f"(attached: {files})" if files else "", text) if p)
            out.append(f"## User\n\n{text}")
        elif text:
            out.append(f"## Assistant\n\n{text}")
    flush_tools()
    return redact("\n\n".join(out)) + "\n"


def turns(items: list[dict]) -> int:
    return sum(1 for i in items if i["kind"] == "user")
