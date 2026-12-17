#!/usr/bin/env python3
"""Stands in for the Codex CLI in the end-to-end tests: device sign-in, the model catalog and an
`exec --json` chat turn ("!search <query>" as the last line plays its own web search). "Signed in" is a
marker file.

Device sign-in waits until the test creates `codex.approve` next to the marker, which plays the part
of the user entering the code on OpenAI's page.
"""

import json
import os
import sys
import time
from pathlib import Path

STATE = Path(os.environ["E2E_CLI_STATE"])
MARKER = STATE / "codex.signed-in"
APPROVE = STATE / "codex.approve"
CATALOG = {"models": [
    {"slug": "gpt-fake", "display_name": "GPT Fake", "visibility": "list",
     "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"}]},
    {"slug": "gpt-fake-mini", "display_name": "GPT Fake Mini", "visibility": "list",
     "supported_reasoning_levels": [{"effort": "low"}]},
    {"slug": "internal-only", "display_name": "Internal", "visibility": "hide", "supported_reasoning_levels": []},
]}


def out(event: dict) -> None:
    print(json.dumps(event), flush=True)


def chat(args: list[str]) -> int:
    prompt = sys.stdin.read()
    resumed = args[:2] == ["exec", "resume"]
    model = args[args.index("-m") + 1] if "-m" in args else "default"
    effort = next((a.split("=", 1)[1].strip('"') for a in args if a.startswith("model_reasoning_effort=")), "default")
    session = args[-2] if resumed else f"codex-{time.monotonic_ns()}"
    turns_file = STATE / f"{session}.turns"
    turns = int(turns_file.read_text()) + 1 if turns_file.exists() else 1
    turns_file.write_text(str(turns))
    lines = [line.strip() for line in prompt.splitlines() if line.strip()]
    if not resumed:
        out({"type": "thread.started", "thread_id": session})
    if lines and lines[-1].startswith("!search"):
        # Like the real CLI's own web search: it says what it searched and opened, not what it found.
        query = lines[-1][7:].strip()
        out({"type": "item.started", "item": {"id": "ws_1", "type": "web_search", "query": query}})
        out({"type": "item.completed", "item": {"id": "ws_1", "type": "web_search", "query": query,
                                                "action": {"type": "search", "query": query}}})
        out({"type": "item.completed", "item": {"id": "ws_2", "type": "web_search", "query": "",
                                                "action": {"type": "open_page", "url": "https://example.com/opened"}}})
        out({"type": "item.completed", "item": {"type": "agent_message", "text": (
            f"Found it for {query} ([the guide](https://example.com/guide)).")}})
        out({"type": "turn.completed", "usage": {"input_tokens": 3000 * turns, "cached_input_tokens": 0,
                                                 "output_tokens": 40 * turns}})
        return 0
    out({"type": "item.completed", "item": {"type": "agent_message", "text": (
        f"Codex here (model {model}, effort {effort}, {'resumed' if resumed else 'new'} session): "
        f"{lines[-1] if lines else ''}")}})
    # Like the real CLI: totals for the whole session, not for this turn.
    out({"type": "turn.completed", "usage": {"input_tokens": 3000 * turns, "cached_input_tokens": 0,
                                             "output_tokens": 40 * turns}})
    return 0


def main() -> int:
    args = sys.argv[1:]
    if args[:2] == ["login", "status"]:
        print("Logged in using ChatGPT" if MARKER.exists() else "Not logged in")
        return 0 if MARKER.exists() else 1
    if args[:2] == ["login", "--device-auth"]:
        APPROVE.unlink(missing_ok=True)
        print("1. Open this link in your browser and sign in to your account")
        print("   https://auth.openai.example/codex/device")
        print("2. Enter this one-time code (expires in 15 minutes)")
        print("   ABCD-EFGH1", flush=True)
        for _ in range(600):
            if APPROVE.exists():
                APPROVE.unlink()
                MARKER.touch()
                print("Successfully logged in")
                return 0
            time.sleep(0.1)
        print("error: device sign-in timed out")
        return 1
    if args[:1] == ["logout"]:
        MARKER.unlink(missing_ok=True)
    elif args[:2] == ["debug", "models"]:
        print(json.dumps(CATALOG))
    elif args[:1] == ["exec"]:
        return chat(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
