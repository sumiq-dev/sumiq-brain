#!/usr/bin/env python3
"""Stands in for the Claude Code CLI in the end-to-end tests: the sign-in commands and a `-p` chat
turn that streams a scripted answer in the CLI's stream-json format. "Signed in" is a marker file.

The code "good-code" signs in; any other code is rejected and asked for again.
A message whose last line is `!tool <name> <json>` calls that tool over the turn's MCP endpoint.
"""

import json
import os
import sys
import urllib.request
from pathlib import Path

STATE = Path(os.environ["E2E_CLI_STATE"])
MARKER = STATE / "claude.signed-in"
MODEL = "claude-fake-1"


def option(args: list[str], name: str) -> str | None:
    return args[args.index(name) + 1] if name in args else None


def out(event: dict) -> None:
    print(json.dumps(event), flush=True)


def call_tool(config: dict, name: str, arguments: dict) -> str:
    server = config["mcpServers"]["harness"]
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    request = urllib.request.Request(server["url"], data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **server["headers"]})
    with urllib.request.urlopen(request, timeout=120) as response:
        result = json.loads(response.read())["result"]
    return result["content"][0]["text"]


def chat(args: list[str]) -> int:
    prompt = sys.stdin.read()
    if not MARKER.exists():
        out({"type": "result", "subtype": "success", "is_error": True, "result": "Not logged in · Please run /login"})
        return 1
    resumed = "--resume" in args
    session = option(args, "--resume") or option(args, "--session-id") or "none"
    turns_file = STATE / f"claude-session-{session}.turns"
    turns = int(turns_file.read_text()) + 1 if turns_file.exists() else 1
    turns_file.write_text(str(turns))

    lines = [line.strip() for line in prompt.splitlines() if line.strip()]
    last = lines[-1] if lines else ""
    if last.startswith("!tool "):
        name, _, raw = last[6:].strip().partition(" ")
        answer = "Tool said: " + call_tool(json.loads(option(args, "--mcp-config") or "{}"), name, json.loads(raw or "{}"))
    else:
        answer = (f"Claude here (model {option(args, '--model') or 'default'}, effort {option(args, '--effort') or 'default'}, "
                  f"{'resumed' if resumed else 'new'} session): {last}")
    for word in answer.split(" "):
        out({"type": "stream_event", "event": {"type": "content_block_delta",
                                               "delta": {"type": "text_delta", "text": word + " "}}})
    # Like the real CLI: totals for the whole session, not for this turn.
    usage = {MODEL: {"inputTokens": 2000 * turns, "outputTokens": 30 * turns, "costUSD": 0.012 * turns}}
    out({"type": "result", "subtype": "success", "is_error": False, "result": answer, "modelUsage": usage})
    return 0


def main() -> int:
    args = sys.argv[1:]
    if args[:2] == ["auth", "status"]:
        print(json.dumps({"loggedIn": MARKER.exists(), "email": "me@example.com", "subscriptionType": "max"}))
    elif args[:2] == ["auth", "login"]:
        print("Opening browser to sign in…")
        print("If the browser didn't open, visit: https://claude.example/oauth/authorize?code=true&state=e2e")
        sys.stdout.write("Paste code here if prompted > ")
        sys.stdout.flush()
        while sys.stdin.readline().strip() != "good-code":
            sys.stdout.write("Invalid code. Please make sure the full code was copied.")
            sys.stdout.flush()
        MARKER.touch()
        print("Login successful.")
    elif args[:2] == ["auth", "logout"]:
        MARKER.unlink(missing_ok=True)
    elif "-p" in args:
        return chat(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
