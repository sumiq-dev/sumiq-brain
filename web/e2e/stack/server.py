"""The stack the end-to-end tests run against.

Everything is the real thing (the `brain harness` command, its HTTP API, the toolbox, the vault and
the built web UI) except the models: an OpenAI-compatible server in this process answers from a
script, and `fake_claude.py` / `fake_codex.py` stand in for the vendors' CLIs. Web searches go to a
stand-in for SearXNG in this process. Nothing leaves the machine.

    python e2e/stack/server.py [--port 4180]

What the scripted model does is decided by the last line of the user's message:

    !tool <name> <json>   call that tool (several lines: several calls), then report its output
    !slow                 answer in small pieces over ten seconds
    !fail                 answer with an API error
    !markdown             answer with a table, a link and note links
    !context              report what the model was given (tools, earlier messages, notes)
    anything else         "Echo from <model>: <text>"

The stand-in search service answers every query with three made-up results that name the query, except:

    a query with "nothing-to-find"   no results
    a query with "refuse-json"       HTTP 403, as SearXNG does when JSON output is switched off
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB = HERE.parents[1]
STATE = WEB / "e2e" / ".stack"  # recreated on every start; the tests read files from it
TOKEN = "e2e-token"  # test value, used only by this throwaway stack
MODELS = ["scripted-1", "scripted-2"]

MARKDOWN = """\
## Findings

| Item | Value |
| --- | --- |
| Hard pity | 90 pulls |

See [the docs](https://example.com/docs) and [[gacha-rates]] or [[projects/game/art|the art note]].
"""


def last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def context_report(body: dict, text: str) -> str:
    system = next((m["content"] for m in body["messages"] if m["role"] == "system"), "")
    turns = sum(1 for m in body["messages"] if m["role"] == "user")
    tools = sorted(t["function"]["name"] for t in body.get("tools") or [])
    return "\n".join([
        f"model: {body['model']}",
        f"turns: {turns}",
        f"read-only: {'yes' if 'read-only' in system else 'no'}",
        f"earlier-conversation: {'yes' if '[Earlier in this conversation' in text else 'no'}",
        f"access-note: {'yes' if 'access for this conversation changed' in text else 'no'}",
        f"tools: {', '.join(tools)}",
    ])


class ScriptedModel(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _json(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self._json(200, {"object": "list", "data": [{"id": m, "object": "model"} for m in MODELS]})
        self._json(404, {"error": {"message": "not found"}})

    def _chunk(self, model: str, delta: dict, finish: str | None = None, usage: dict | None = None) -> None:
        body = {"id": "chatcmpl-e2e", "object": "chat.completion.chunk", "created": 0, "model": model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        if usage:
            body["usage"] = usage
        self.wfile.write(f"data: {json.dumps(body)}\n\n".encode())
        self.wfile.flush()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        model, last = body["model"], body["messages"][-1]
        text = last.get("content") or ""
        command = last_line(text) if last["role"] == "user" else ""
        if command == "!fail":
            return self._json(400, {"error": {"message": "scripted failure", "type": "invalid_request_error"}})

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        usage = {"prompt_tokens": 1234, "completion_tokens": 56, "total_tokens": 1290}
        try:
            calls = [line.strip()[6:].strip() for line in text.splitlines() if line.strip().startswith("!tool ")]
            if last["role"] == "user" and calls:
                tool_calls = []
                for n, call in enumerate(calls):
                    name, _, args = call.partition(" ")
                    tool_calls.append({"index": n, "id": f"call_{time.monotonic_ns()}_{n}", "type": "function",
                                       "function": {"name": name, "arguments": args.strip() or "{}"}})
                self._chunk(model, {"role": "assistant", "content": None, "tool_calls": tool_calls})
                self._chunk(model, {}, "tool_calls", usage)
            else:
                if last["role"] == "tool":
                    pieces = ["Tool said: ", text[:600]]
                elif command == "!slow":
                    pieces = [f"tick {n} " for n in range(1, 41)]
                elif command == "!markdown":
                    pieces = [MARKDOWN]
                elif command == "!context":
                    pieces = [context_report(body, text)]
                else:
                    pieces = [f"Echo from {model}: ", command]
                for piece in pieces:
                    self._chunk(model, {"role": "assistant", "content": piece})
                    if command == "!slow":
                        time.sleep(0.25)
                self._chunk(model, {}, "stop", usage)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the harness stopped listening (the run was cancelled)


class ScriptedSearch(BaseHTTPRequestHandler):
    """Stands in for SearXNG's JSON search API."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(url.query)
        query = (params.get("q") or [""])[0]
        if url.path != "/search" or params.get("format") != ["json"] or "refuse-json" in query:
            status, body = 403, {"error": "forbidden"}
        elif "nothing-to-find" in query:
            status, body = 200, {"query": query, "results": []}
        else:
            status, body = 200, {"query": query, "results": [
                {"title": f"Result {n} for {query}", "url": f"https://example.com/{n}",
                 "content": f"Snippet {n} about {query}."} for n in (1, 2, 3)]}
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def serve(handler: type[BaseHTTPRequestHandler], name: str) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True, name=name).start()
    return server


def prepare(model_url: str, name: str = "e2e") -> dict[str, Path]:
    """A fresh vault, settings, recipes and project folder under e2e/.stack."""
    from aibrain.scaffold import init_vault

    shutil.rmtree(STATE, ignore_errors=True)
    paths = {part: STATE / part for part in ("vault", "config", "harness", "workspace", "cli")}
    for part in ("config", "harness", "workspace", "cli"):
        paths[part].mkdir(parents=True)
    init_vault(paths["vault"], name, git=bool(shutil.which("git")))
    (paths["workspace"] / "readme.txt").write_text("The test project.\n", encoding="utf-8")

    providers = {
        "scripted": {"kind": "openai", "base_url": model_url},  # lists its models from the server
        "second": {"kind": "openai", "base_url": model_url, "models": ["second-a", "second-b"]},
        "claude-subscription": {"kind": "claude_code", "command": str(HERE / "fake_claude.py")},
        "chatgpt-subscription": {"kind": "codex", "command": str(HERE / "fake_codex.py")},
        "anthropic": {"kind": "anthropic", "api_key_env": "E2E_NO_SUCH_KEY"},  # stays unavailable
    }
    settings = {"providers": providers, "agents": {"default": {"provider": "scripted", "model": "scripted-1"}}}
    (paths["config"] / "config.yaml").write_text(json.dumps(settings, indent=2), encoding="utf-8")  # JSON is YAML

    recipes = paths["config"] / "recipes"
    recipes.mkdir()
    coder = {"name": "Coder", "description": "Works on the test project.",
             "tools": {"files": True, "shell": True, "web": False}, "workspaces": [str(paths["workspace"])],
             "shell_allow": ["echo allowed"], "approve_writes": True}
    (recipes / "coder.yaml").write_text(json.dumps(coder, indent=2), encoding="utf-8")
    return paths


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=4180)
    args = parser.parse_args()
    if not (WEB / "out" / "index.html").is_file():
        print("web/out is missing: run `npm run build` first", file=sys.stderr)
        return 1

    model = serve(ScriptedModel, "scripted-model")
    search = serve(ScriptedSearch, "scripted-search")
    paths = prepare(f"http://127.0.0.1:{model.server_port}/v1")

    os.environ.update({
        "BRAIN_TOKEN": TOKEN,
        "BRAIN_HARNESS_DIR": str(paths["harness"]),
        "BRAIN_RECIPES": str(paths["config"] / "recipes"),
        "BRAIN_WEB_DIR": str(WEB / "out"),
        "E2E_CLI_STATE": str(paths["cli"]),  # where the fake CLIs keep "signed in"
        "BRAIN_SEARXNG_URL": f"http://127.0.0.1:{search.server_port}",
    })
    os.environ.pop("BRAIN_HARNESS_TOKEN", None)
    from aibrain.cli import main as brain

    return brain(["harness", "--vault", str(paths["vault"]), "--config", str(paths["config"] / "config.yaml"),
                  "--host", "127.0.0.1", "--port", str(args.port)])


if __name__ == "__main__":
    sys.exit(main())
