"""The stack the end-to-end tests run against.

Everything is the real thing (the `brain harness` command, its HTTP API, the toolbox, the vault and
the built web UI) except the models: an OpenAI-compatible server in this process answers from a
script, and `fake_claude.py` / `fake_codex.py` / `fake_gh.py` stand in for the vendors' CLIs. Web searches go to a
stand-in for SearXNG in this process. Nothing leaves the machine.

    python e2e/stack/server.py [--port 4180]

What the scripted model does is decided by the last line of the user's message:

    !tool <name> <json>   call that tool (several lines: several calls), then report its output
    !slow                 answer in small pieces over ten seconds
    !fail                 answer with an API error
    !markdown             answer with a table, a link and note links
    !context              report what the model was given (tools, earlier messages, the project)
    !attachments          report the files attached to the message, as the model got them
    anything else         "Echo from <model>: <text>"

The stand-in search service answers every query with three made-up results that name the query, except:

    a query with "nothing-to-find"   no results
    a query with "refuse-json"       HTTP 403, as SearXNG does when JSON output is switched off

The scripted model is also the librarian that files a saved conversation: it writes one note that cites
the conversation and finishes the conversation's summary. A conversation with "!unfiled" in it is left
unfiled, as when the librarian gives up. With "!append <note-name>" in the conversation it also adds a line
to that note.

It is the gardener too: it takes the brackets off links that lead nowhere and fixes nothing else.

A real connector runs in this process too, as the user's computer "Test laptop", sharing e2e/.stack/code.

And it maps projects: asked to map one, it lists the project's folder and writes a short code map note.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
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


def message_text(message: dict) -> tuple[str, int]:
    """A message's text and how many images came with it (content is a string, or a list of parts)."""
    content = message.get("content") or ""
    if isinstance(content, str):
        return content, 0
    text = "\n".join(p.get("text", "") for p in content if p.get("type") == "text")
    return text, sum(1 for p in content if p.get("type") == "image_url")


def attachments_report(body: dict, text: str, images: int) -> str:
    names = re.findall(r"\[Attached (?:file|image): (.+?)(?: \(|\. )", text)
    blocks = re.findall(r"<attachment name=\"(.+?)\">\n(.*?)\n</attachment>", text, re.S)
    tools = {t["function"]["name"] for t in body.get("tools") or []}
    return "\n".join([
        f"files: {', '.join(names) or 'none'}",
        f"images: {images}",
        *(f"text of {name}: {' '.join(content.split())[:200]}" for name, content in blocks),
        f"read_attachment: {'yes' if 'read_attachment' in tools else 'no'}",
    ])


def librarian_reply(body: dict) -> dict:
    """The librarian's side of filing a saved conversation, as a plain (not streamed) completion."""
    last = body["messages"][-1]
    message: dict = {"role": "assistant", "content": "Filed."}
    task = body["messages"][1]["content"]
    name = re.search(r"saved to the brain: \[\[(.+?)\]\]", task)
    if last["role"] == "user" and name and "!unfiled" not in task:
        time.sleep(1.0)  # long enough for the UI to show that filing is going on
        name = name.group(1)
        if "saved before" in task:
            calls = [("edit_note", {"name": name, "summary": "A test conversation, continued.", "status": "current"})]
        else:
            calls = [
                ("write_note", {"path": f"topics/filed-{name}.md", "title": f"Filed from {name}",
                                "summary": "What the test conversation was about.",
                                "body": f"Kept from [[{name}]].", "sources": [name]}),
                ("edit_note", {"name": name, "summary": "A test conversation.", "status": "current",
                               "find": "Summary pending.", "replace": f"Filed into [[filed-{name}]]."}),
            ]
            existing = re.search(r"!append ([a-z0-9-]+)", task)
            if existing:  # also adds a line to a note that is there already
                calls.insert(0, ("edit_note", {"name": existing.group(1), "append": f"Noted in [[{name}]]."}))
        message = {"role": "assistant", "content": None, "tool_calls": [
            {"id": f"call_{n}", "type": "function", "function": {"name": tool, "arguments": json.dumps(args)}}
            for n, (tool, args) in enumerate(calls)]}
    elif last["role"] == "user":
        message["content"] = "Nothing filed."
    return {"id": "chatcmpl-e2e", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "message": message,
                         "finish_reason": "tool_calls" if message.get("tool_calls") else "stop"}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 40, "total_tokens": 940}}


def mapping_calls(task: str) -> list[tuple[str, dict]]:
    """What the scripted model does when it is asked to map a project (see harness/projects.py)."""
    path = re.search(r"path (projects/\S+?\.md)", task).group(1)
    name = re.search(r'The project "(.+?)" is in', task).group(1)
    body = ("A sample project, mapped by the scripted model.\n\n## Run, test, build\n- `npm test`\n\n"
            "## Where things are\n- `README.md`: what the project is\n- `src/`: the code\n")
    return [("fs_list", {"path": "."}),
            ("write_note", {"path": path, "title": f"{name} code map", "summary": f"Where things are in {name}.",
                            "body": body})]


def gardener_reply(body: dict) -> dict:
    """The gardener's side of a run: it takes the brackets off every link that leads nowhere, and leaves
    everything else it is asked to fix."""
    last = body["messages"][-1]
    broken = re.findall(r"^- \[broken-link\] (\S+): \[\[(.+?)\]\] does not resolve", body["messages"][1]["content"], re.M)
    message: dict = {"role": "assistant", "content": f"Took the brackets off {len(broken)} link(s) that led nowhere."}
    if last["role"] == "user" and broken:
        message = {"role": "assistant", "content": None, "tool_calls": [
            {"id": f"call_{n}", "type": "function", "function": {"name": "edit_note", "arguments": json.dumps(
                {"name": path, "find": f"[[{target}]]", "replace": target})}}
            for n, (path, target) in enumerate(broken)]}
    elif last["role"] == "user":
        message["content"] = "Nothing here that I could fix."
    return {"id": "chatcmpl-e2e", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "message": message,
                         "finish_reason": "tool_calls" if message.get("tool_calls") else "stop"}],
            "usage": {"prompt_tokens": 700, "completion_tokens": 30, "total_tokens": 730}}


def context_report(body: dict, text: str) -> str:
    system = next((m["content"] for m in body["messages"] if m["role"] == "system"), "")
    turns = sum(1 for m in body["messages"] if m["role"] == "user")
    tools = sorted(t["function"]["name"] for t in body.get("tools") or [])
    project = re.search(r'working on the project "(.+?)"', system)
    return "\n".join([
        f"model: {body['model']}",
        f"turns: {turns}",
        f"read-only: {'yes' if 'read-only' in system else 'no'}",
        f"earlier-conversation: {'yes' if '[Earlier in this conversation' in text else 'no'}",
        f"access-note: {'yes' if 'access for this conversation changed' in text else 'no'}",
        f"project: {project.group(1) if project else 'none'}",
        f"code-map: {'yes' if 'Code map ([[' in system else 'no'}",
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
        if not body.get("stream"):  # the agents that work in the background
            gardening = str(body["messages"][1].get("content", "")).startswith("The vault's check found")
            return self._json(200, gardener_reply(body) if gardening else librarian_reply(body))
        model, last = body["model"], body["messages"][-1]
        text, images = message_text(last)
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
            if last["role"] == "user" and text.startswith("Map this project"):
                calls = [f"{name} {json.dumps(args)}" for name, args in mapping_calls(text)]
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
                    pieces = ["Tool said: ", text[:3000]]  # room for an index that other tests added entries to
                elif command == "!slow":
                    pieces = [f"tick {n} " for n in range(1, 41)]
                elif command == "!markdown":
                    pieces = [MARKDOWN]
                elif command == "!context":
                    pieces = [context_report(body, text)]
                elif command == "!attachments":
                    pieces = [attachments_report(body, text, images)]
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
    paths = {part: STATE / part for part in ("vault", "config", "harness", "workspace", "workspaces", "code", "cli")}
    for part in ("config", "harness", "workspace", "workspaces", "code", "cli"):
        paths[part].mkdir(parents=True)
    # Code "elsewhere on the machine": a second folder the app was given, with a cloned repository in it.
    game = paths["code"] / "games" / "kr-game"
    game.mkdir(parents=True)
    (game / "README.md").write_text("# KR game\n", encoding="utf-8")
    if shutil.which("git"):
        for args in (("init", "-q"), ("remote", "add", "origin", "git@github.com:someone/kr-game.git")):
            subprocess.run(["git", "-C", str(game), *args], capture_output=True)
    # The folder projects live in, with one folder of code that is not a project yet.
    shop = paths["workspaces"] / "sample-shop"
    (shop / "src").mkdir(parents=True)
    (shop / "README.md").write_text("# Sample shop\n\nA tiny shop, for the tests.\n", encoding="utf-8")
    (shop / "src" / "cart.js").write_text("export const total = (items) => items.reduce((a, b) => a + b, 0);\n",
                                          encoding="utf-8")
    init_vault(paths["vault"], name, git=bool(shutil.which("git")))
    (paths["workspace"] / "readme.txt").write_text("The test project.\n", encoding="utf-8")

    providers = {
        "scripted": {"kind": "openai", "base_url": model_url},  # lists its models from the server
        "second": {"kind": "openai", "base_url": model_url, "models": ["second-a", "second-b"]},
        "claude-subscription": {"kind": "claude_code", "command": str(HERE / "fake_claude.py")},
        "chatgpt-subscription": {"kind": "codex", "command": str(HERE / "fake_codex.py")},
        "antigravity-subscription": {"kind": "antigravity", "command": str(HERE / "fake_agy.py")},
        "anthropic": {"kind": "anthropic", "api_key_env": "E2E_NO_SUCH_KEY"},  # stays unavailable
    }
    settings = {"providers": providers, "agents": {"default": {"provider": "scripted", "model": "scripted-1"}},
                # Leaving a conversation of two messages or more offers to save it; the Keeper recipe saves it.
                "conversations": {"save": "ask", "min_turns": 2},
                "gardener": {"every_hours": 0},  # only when a test starts it
                "projects": {"root": str(paths["workspaces"]), "roots": [str(paths["code"])]},
                "github": {"command": str(HERE / "fake_gh.py")}}
    (paths["config"] / "config.yaml").write_text(json.dumps(settings, indent=2), encoding="utf-8")  # JSON is YAML

    recipes = paths["config"] / "recipes"
    recipes.mkdir()
    coder = {"name": "Coder", "description": "Works on the test project.",
             "tools": {"files": True, "shell": True, "web": False}, "workspaces": [str(paths["workspace"])],
             "shell_allow": ["echo allowed"], "approve_writes": True}
    (recipes / "coder.yaml").write_text(json.dumps(coder, indent=2), encoding="utf-8")
    keeper = {"name": "Keeper", "description": "Keeps every conversation in the brain.", "save": "always"}
    (recipes / "keeper.yaml").write_text(json.dumps(keeper, indent=2), encoding="utf-8")
    return paths


def connect_machine(port: int, token: str | None, only: Path, name: str = "Test laptop") -> None:
    """A computer of the user's, connected to the app: the real connector, running in this process once
    the app is up. It shares one folder, the code "elsewhere on the machine"."""
    import urllib.request

    from aibrain.connector import Connector, post
    from aibrain.harness.files import LocalFiles

    def run():
        url, headers = f"http://127.0.0.1:{port}", {"Authorization": f"Bearer {token}"} if token else {}
        for _ in range(200):
            try:
                urllib.request.urlopen(f"{url}/api/health", timeout=1).read()
                break
            except OSError:
                time.sleep(0.1)
        ask = urllib.request.Request(f"{url}/api/connectors/code", data=b"", headers=headers, method="POST")
        code = json.loads(urllib.request.urlopen(ask, timeout=5).read())["code"]
        paired = post(url, "/api/connector/pair", {"code": code, "name": name, "system": "Linux", "version": 1})
        Connector(url, paired["token"], LocalFiles([only]), log=lambda message: None).run()

    threading.Thread(target=run, daemon=True, name="test-connector").start()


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
        "GIT_CONFIG_GLOBAL": str(paths["cli"] / "gitconfig"),  # a GitHub sign-in sets git up: not the real one
    })
    os.environ.pop("BRAIN_HARNESS_TOKEN", None)
    from aibrain.cli import main as brain

    connect_machine(args.port, TOKEN, paths["code"])
    return brain(["harness", "--vault", str(paths["vault"]), "--config", str(paths["config"] / "config.yaml"),
                  "--host", "127.0.0.1", "--port", str(args.port)])


if __name__ == "__main__":
    sys.exit(main())
