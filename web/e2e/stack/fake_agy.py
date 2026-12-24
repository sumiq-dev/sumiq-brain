#!/usr/bin/env python3
"""Stands in for the Antigravity CLI (`agy`) in the end-to-end tests: `login --no-browser`,
`login --status`, `logout`, `models`, and `--input-format stream-json --output-format stream-json`
chat turns. "Signed in" is a marker file.

The code "good-google-code" signs in; any other code is rejected.
A message whose last line is `!tool <name> <json>` calls that tool over the turn's HTTP MCP endpoint.
"""

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

STATE = Path(os.environ["E2E_CLI_STATE"])
MARKER = STATE / "agy.signed-in"
MODELS = """\
gemini-4-neon-high            Gemini Neon (High)
gemini-4-neon-xhigh           Gemini Neon (XHigh)
gemini-4-neon-low             Gemini Neon (Low)
gemini-helium-high            Gemini Helium (High)
gemini-helium-low             Gemini Helium (Low)
gemini-4-hydrogen-high        Gemini Hydrogen (High)
gemini-pro-orchestrator-neon  Orchestrator (Neon)
"""


def option(args: list[str], name: str) -> str | None:
    return args[args.index(name) + 1] if name in args else None


def out(event: dict) -> None:
    print(json.dumps(event), flush=True)


def call_tool(name: str, arguments: dict) -> str:
    mcp = json.loads((Path.cwd() / ".agents" / "mcp_config.json").read_text(encoding="utf-8"))
    server = mcp["mcpServers"]["harness"]
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    request = urllib.request.Request(server["serverUrl"], data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **server["headers"]})
    with urllib.request.urlopen(request, timeout=120) as response:
        result = json.loads(response.read())["result"]
    return result["content"][0]["text"]


def chat(args: list[str]) -> int:
    raw = sys.stdin.readline()
    msg = json.loads(raw)
    prompt = str((msg.get("message") or {}).get("content") or "")
    resumed = "--conversation" in args
    conv = option(args, "--conversation") or f"agy-{time.monotonic_ns()}"
    model = option(args, "--model") or "gemini-4-neon-high"
    turns_file = STATE / f"{conv}.turns"
    turns = int(turns_file.read_text()) + 1 if turns_file.exists() else 1
    turns_file.write_text(str(turns))

    out({"event": "init", "conversation_id": conv, "init": {"model": model}})
    lines = [line.strip() for line in prompt.splitlines() if line.strip()]
    last = lines[-1] if lines else ""
    if last.startswith("!tool "):
        name, _, raw_args = last[6:].strip().partition(" ")
        answer = "Tool said: " + call_tool(name, json.loads(raw_args or "{}"))
    else:
        answer = f"Antigravity here (model {model}, {'resumed' if resumed else 'new'} session): {last}"
    for word in answer.split(" "):
        out({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": word + " "}})
    out({"event": "result", "result": {
        "conversation_id": conv, "status": "SUCCESS", "response": answer,
        "usage": {"input_tokens": 2500 * turns, "output_tokens": 35 * turns, "cache_read_tokens": 0},
    }})
    return 0


def main() -> int:
    args = sys.argv[1:]
    if args[:2] == ["login", "--status"]:
        if MARKER.exists():
            print("Signed in as me@gmail.example (Google OAuth).")
            return 0
        print("Not signed in.")
        return 1
    if args[:2] == ["login", "--no-browser"]:
        print("Open this URL in a browser to sign in with Google:")
        print("  https://accounts.google.example/o/oauth2/auth?state=agy-e2e")
        sys.stdout.write("Paste the authorization code (or full callback URL) and press Enter: ")
        sys.stdout.flush()
        code = sys.stdin.readline().strip()
        if code == "good-google-code":
            MARKER.touch()
            print("Signed in.")
            return 0
        print("Error: invalid authorization code")
        return 1
    if args[:1] == ["logout"]:
        MARKER.unlink(missing_ok=True)
        return 0
    if args[:1] == ["models"]:
        print(MODELS)
        return 0
    return chat(args)


if __name__ == "__main__":
    sys.exit(main())
