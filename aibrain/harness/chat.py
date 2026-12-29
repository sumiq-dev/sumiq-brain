"""Streaming chat engines. Each runs one conversational turn: stream text and tool activity as
events, execute tool calls through the toolbox, and keep the provider's conversation state so the
next turn continues exactly where this one ended (append-only, which prompt caching relies on)."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ..engines import (
    DEFAULT_ANTHROPIC_MODEL,
    FALLBACK_BETA,
    FALLBACK_MODELS,
    EngineError,
    agy_model_args,
    agy_settings,
)
from .compaction import compact_history, context_budget
from .options import agy_catalog
from ..mcp_server import McpServer
from ..settings import AgentSpec
from ..tools import Context
from .toolbox import Emit, Toolbox

SERVER_WEB_TOOLS = [{"type": "web_search_20260209", "name": "web_search"},
                    {"type": "web_fetch_20260209", "name": "web_fetch"}]


@dataclass
class TurnResult:
    status: str = "done"          # done | max_turns | refusal | cancelled | error
    usage: dict = field(default_factory=dict)
    model: str = ""


def _add(usage: dict, **counts) -> None:
    for k, v in counts.items():
        if v:
            usage[k] = usage.get(k, 0) + v


def _source_lines(sources: list[dict]) -> str:
    return "\n".join(f"- {s['title']}\n  {s['url']}" if s["title"] else f"- {s['url']}" for s in sources)


def server_web_result(block: dict) -> dict:
    """A tool_result event for a web search or fetch that Anthropic ran server-side, with its sources."""
    content, sources, error = block.get("content"), [], ""
    if block.get("type") == "web_search_tool_result":
        if isinstance(content, list):
            sources = [{"url": r["url"], "title": r.get("title") or "", "kind": "result"}
                       for r in content if isinstance(r, dict) and r.get("url")]
        elif isinstance(content, dict):
            error = str(content.get("error_code") or "search failed")
    elif isinstance(content, dict) and content.get("url"):
        document = (content.get("content") or {}) if isinstance(content.get("content"), dict) else {}
        sources = [{"url": content["url"], "title": document.get("title") or "", "kind": "page"}]
    elif isinstance(content, dict):
        error = str(content.get("error_code") or "fetch failed")
    event = {"type": "tool_result", "id": block.get("tool_use_id"), "name": "", "is_error": bool(error),
             "output": error or _source_lines(sources) or "no results", "server": True}
    if sources:
        event["sources"] = sources
    return event


def cli_web_sources(name: str, args: dict, output: str) -> list[dict]:
    """Sources of Claude Code's own WebSearch / WebFetch, read from what the tool printed."""
    if name == "WebFetch":
        return [{"url": args["url"], "title": "", "kind": "page"}] if str(args.get("url", "")).startswith("http") else []
    sources, seen = [], set()
    for chunk in re.findall(r"\[\s*\{.*?\}\s*\]", output, re.S):  # "Links: [{"title": …, "url": …}, …]"
        try:
            links = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        for link in links:
            url = link.get("url") if isinstance(link, dict) else None
            if isinstance(url, str) and url.startswith("http") and url not in seen:
                seen.add(url)
                sources.append({"url": url, "title": str(link.get("title") or ""), "kind": "result"})
    return sources


_MD_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")
_BARE_URL = re.compile(r"(?<![\](])https?://[^\s<>)\]]+")


def cited_links(text: str) -> list[dict]:
    """The web pages an answer names: its markdown links, then addresses written out. For models whose own
    search doesn't report what it found (Codex), the answer's citations are the sources there are."""
    sources, seen = [], set()
    for title, url in _MD_LINK.findall(text):
        if url not in seen:
            seen.add(url)
            sources.append({"url": url, "title": "" if title.startswith("http") else title.strip(), "kind": "result"})
    for url in _BARE_URL.findall(text):
        url = url.rstrip(".,;:!?")
        if url not in seen:
            seen.add(url)
            sources.append({"url": url, "title": "", "kind": "result"})
    return sources


def codex_web_result(item: dict) -> dict:
    """A tool_result event for one step of Codex's own web search. Codex says what it did (searched, opened
    a page, looked for text in a page), not what a search found: so only an opened page is a source."""
    action = item.get("action") if isinstance(item.get("action"), dict) else {}
    url = str(action.get("url") or "")
    query = str(action.get("query") or item.get("query") or "")
    event = {"type": "tool_result", "id": item.get("id"), "name": "", "is_error": False, "server": True,
             "output": f"opened {url}" if url else f"searched for: {query}" if query else "searched the web"}
    if url.startswith("http"):
        event["sources"] = [{"url": url, "title": "", "kind": "page"}]
    return event


class ChatEngine:
    def __init__(self, spec: AgentSpec, toolbox: Toolbox, emit: Emit, cancel: threading.Event,
                 workdir: Path):
        self.spec = spec
        self.toolbox = toolbox
        self.emit = emit
        self.cancel = cancel
        self.workdir = workdir  # per-thread folder for CLI session files

    def turn(self, state: dict, system: str, user_text: str, images: list[dict] = (),
             audio: list[dict] = ()) -> TurnResult:
        """`images` / `audio`: media attached to this message ({name, mime, path, data: base64})."""
        raise NotImplementedError


# ------------------------------------------------------------------------ Claude API

class AnthropicChat(ChatEngine):
    def turn(self, state, system, user_text, images=(), audio=()):
        import anthropic

        key = self.spec.provider.api_key()
        if not key:
            raise EngineError(f"provider '{self.spec.provider.name}': set {self.spec.provider.options.get('api_key_env')}")
        base_url = self.spec.provider.options.get("base_url")
        client = anthropic.Anthropic(api_key=key, base_url=base_url)
        model = self.spec.model or DEFAULT_ANTHROPIC_MODEL
        web = self.toolbox.recipe.web
        own = self.toolbox.specs(exclude={"web_fetch", "web_search"} if web else set())
        tools = [{"name": t.name, "description": t.description, "input_schema": t.schema} for t in own]
        if tools:
            tools[-1]["cache_control"] = {"type": "ephemeral"}
        if web:
            tools += SERVER_WEB_TOOLS  # Anthropic runs search/fetch server-side
        request = {"model": model, "max_tokens": self.spec.max_tokens, "tools": tools,
                   "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                   "cache_control": {"type": "ephemeral"}}  # also cache the growing conversation
        if self.spec.effort:
            request["output_config"] = {"effort": self.spec.effort}
        use_fallback = model in FALLBACK_MODELS and not base_url and self.spec.provider.options.get("fallbacks", True)

        history = state.setdefault("messages", [])
        history.append({"role": "user", "content": user_text if not images else [
            *({"type": "image", "source": {"type": "base64", "media_type": i["mime"], "data": i["data"]}}
              for i in images), {"type": "text", "text": user_text}]})
        budget = context_budget(self.spec)
        usage: dict = {}
        for _ in range(self.spec.max_turns):
            if self.cancel.is_set():
                return TurnResult("cancelled", usage, model)
            comp = compact_history(history, kind="anthropic", system=system, tools=tools, budget=budget)
            if comp.compacted:
                state["compactions"] = state.get("compactions", 0) + 1
                self.emit({"type": "notice",
                           "text": f"Compacted earlier conversation context (~{comp.before_tokens:,} → ~{comp.after_tokens:,} tokens)."})
            try:
                stream_cm = (client.beta.messages.stream(**request, messages=history, betas=[FALLBACK_BETA],
                                                         fallbacks="default")
                             if use_fallback else client.messages.stream(**request, messages=history))
                with stream_cm as stream:
                    for event in stream:
                        if event.type == "content_block_delta" and getattr(event.delta, "type", "") == "text_delta":
                            self.emit({"type": "text", "delta": event.delta.text})
                        if self.cancel.is_set():
                            break
                    if self.cancel.is_set():
                        return TurnResult("cancelled", usage, model)
                    msg = stream.get_final_message()
            except anthropic.APIStatusError as e:
                raise EngineError(f"Anthropic API error {e.status_code}: {e.message}") from e
            except anthropic.APIConnectionError as e:
                raise EngineError(f"cannot reach the Anthropic API: {e}") from e
            u = msg.usage
            _add(usage, input_tokens=u.input_tokens, output_tokens=u.output_tokens,
                 cache_read_tokens=getattr(u, "cache_read_input_tokens", 0),
                 cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0))
            history.append({"role": "assistant",
                            "content": [b.model_dump(mode="json", by_alias=True, exclude_none=True) for b in msg.content]})
            for b in msg.content:  # server-side web tool activity, for the UI
                if b.type == "server_tool_use":
                    self.emit({"type": "tool_call", "id": b.id, "name": b.name, "args": dict(b.input or {}),
                               "server": True})
                elif b.type in ("web_search_tool_result", "web_fetch_tool_result"):
                    self.emit(server_web_result(b.model_dump(mode="json", exclude_none=True)))
            if msg.stop_reason == "refusal":
                self.emit({"type": "text", "delta": "\n\n(The model declined this request.)"})
                return TurnResult("refusal", usage, model)
            if msg.stop_reason == "pause_turn":
                continue  # a long server-side tool run; resume it
            uses = [b for b in msg.content if b.type == "tool_use"]
            if msg.stop_reason == "tool_use" and uses:
                results = []
                for b in uses:
                    out, err = self.toolbox.call(b.name, b.input, b.id)
                    results.append({"type": "tool_result", "tool_use_id": b.id, "content": out, "is_error": err})
                history.append({"role": "user", "content": results})
                continue
            return TurnResult("done", usage, model)
        return TurnResult("max_turns", usage, model)


# ------------------------------------------------------------ OpenAI / open-weight

class OpenAIChat(ChatEngine):
    def turn(self, state, system, user_text, images=(), audio=()):
        import openai

        opts = self.spec.provider.options
        key = self.spec.provider.api_key()
        if opts.get("api_key_env") and not key:
            raise EngineError(f"provider '{self.spec.provider.name}': set {opts['api_key_env']}")
        if not self.spec.model:
            raise EngineError(f"set a model for provider '{self.spec.provider.name}'")
        client = openai.OpenAI(api_key=key or "not-needed", base_url=opts.get("base_url"))
        tools = [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                   "parameters": t.schema}} for t in self.toolbox.specs()]
        history = state.setdefault("messages", [])
        if images or audio:
            parts: list[dict] = [{"type": "text", "text": user_text}]
            for i in images:
                parts.append({"type": "image_url", "image_url": {"url": f"data:{i['mime']};base64,{i['data']}"}})
            for a in audio:
                parts.append({"type": "input_audio", "input_audio": {"data": a["data"], "format": a.get("format", "wav")}})
            history.append({"role": "user", "content": parts})
        else:
            history.append({"role": "user", "content": user_text})
        extra = dict(opts.get("extra_body") or {})
        budget = context_budget(self.spec)
        usage: dict = {}
        for _ in range(self.spec.max_turns):
            if self.cancel.is_set():
                return TurnResult("cancelled", usage, self.spec.model)
            comp = compact_history(history, kind="openai", system=system, tools=tools, budget=budget)
            if comp.compacted:
                state["compactions"] = state.get("compactions", 0) + 1
                self.emit({"type": "notice",
                           "text": f"Compacted earlier conversation context (~{comp.before_tokens:,} → ~{comp.after_tokens:,} tokens)."})
            kwargs = {"model": self.spec.model, "messages": [{"role": "system", "content": system}, *history],
                      "tools": tools, "stream": True}
            if not opts.get("base_url"):
                kwargs["stream_options"] = {"include_usage": True}  # not every compatible server knows it
            if extra:
                kwargs["extra_body"] = extra
            if self.spec.effort and not opts.get("base_url"):  # OpenAI reasoning models: low/medium/high
                kwargs["reasoning_effort"] = {"xhigh": "high", "max": "high"}.get(self.spec.effort, self.spec.effort)
            text, calls, finish = [], {}, None
            try:
                for chunk in client.chat.completions.create(**kwargs):
                    if chunk.usage:
                        _add(usage, input_tokens=chunk.usage.prompt_tokens, output_tokens=chunk.usage.completion_tokens)
                    if not chunk.choices:
                        continue
                    choice = chunk.choices[0]
                    delta = choice.delta
                    if delta.content:
                        text.append(delta.content)
                        self.emit({"type": "text", "delta": delta.content})
                    for tc in delta.tool_calls or []:
                        c = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                        c["id"] = tc.id or c["id"]
                        if tc.function:
                            c["name"] += tc.function.name or ""
                            c["arguments"] += tc.function.arguments or ""
                    finish = choice.finish_reason or finish
                    if self.cancel.is_set():
                        return TurnResult("cancelled", usage, self.spec.model)
            except openai.APIStatusError as e:
                raise EngineError(f"API error {e.status_code} from {opts.get('base_url', 'OpenAI')}: {e.message}") from e
            except openai.APIConnectionError as e:
                raise EngineError(f"cannot reach {opts.get('base_url', 'the OpenAI API')}: {e}") from e
            message = {"role": "assistant", "content": "".join(text) or None}
            if calls:
                message["tool_calls"] = [{"id": c["id"] or f"call_{i}", "type": "function",
                                          "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                                         for i, c in sorted(calls.items())]
            history.append(message)
            if not calls:
                return TurnResult("done", usage, self.spec.model)
            for tc in message["tool_calls"]:
                try:
                    args = json.loads(tc["function"]["arguments"])
                except json.JSONDecodeError:
                    out = "tool arguments were not valid JSON"
                else:
                    out, _ = self.toolbox.call(tc["function"]["name"], args, tc["id"])
                history.append({"role": "tool", "tool_call_id": tc["id"], "content": out})
        return TurnResult("max_turns", usage, self.spec.model)


# ------------------------------------------------- Claude subscription (Claude Code CLI)

class ToolboxMcp(McpServer):
    """MCP view of a toolbox, so a CLI agent uses the same tools (and approvals) as API agents."""

    def __init__(self, toolbox: Toolbox, hidden: frozenset[str] = frozenset()):
        super().__init__(toolbox.vault, Context(actor=toolbox.ctx.actor), actor_fixed=True)
        self.toolbox = toolbox
        self.hidden = hidden  # toolbox tools the CLI has its own version of

    def list_tools(self):
        return [{"name": t.name, "description": t.description, "inputSchema": t.schema}
                for t in self.toolbox.specs(exclude=self.hidden)]

    def has_tool(self, name):
        return name in self.toolbox.tools and name not in self.hidden

    def run_tool(self, name, args):
        return self.toolbox.call(name, args)


class RunMcpServer:
    """A loopback HTTP MCP endpoint that lives for one turn, protected by a random token."""

    def __init__(self, toolbox: Toolbox, hidden: frozenset[str] = frozenset()):
        mcp, token = ToolboxMcp(toolbox, hidden), secrets.token_urlsafe(24)
        self.token = token

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _reply(self, status, body=None):
                data = b"" if body is None else json.dumps(body).encode()
                self.send_response(status)
                if body is not None:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                if self.headers.get("Authorization") != f"Bearer {token}":
                    return self._reply(401, {"error": "unauthorized"})
                msg = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
                reply = mcp.handle(msg)
                self._reply(202 if reply is None else 200, reply)

            def do_GET(self):
                self._reply(405, {"error": "no server-initiated streams"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/mcp"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class ClaudeCodeChat(ChatEngine):
    """Claude via the unmodified Claude Code CLI with your own subscription. One CLI session per
    thread (resumed each turn); its built-in tools are off except web search/fetch, and everything
    else goes through the toolbox over MCP."""

    def turn(self, state, system, user_text, images=(), audio=()):
        cli = self.spec.provider.options.get("command") or shutil.which("claude")
        if not cli:
            raise EngineError("'claude' CLI not found")
        self.workdir.mkdir(parents=True, exist_ok=True)
        first = "session_id" not in state
        session = state.setdefault("session_id", str(uuid.uuid4()))
        web = self.toolbox.recipe.web
        mcp = RunMcpServer(self.toolbox, CLI_OWN_TOOLS)  # the CLI searches the web itself
        self._builtin: dict[str, tuple[str, dict]] = {}  # the CLI's own tool calls: id -> (name, args)
        try:
            config = {"mcpServers": {"harness": {"type": "http", "url": mcp.url,
                                                 "headers": {"Authorization": f"Bearer {mcp.token}"}}}}
            cmd = [cli, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
                   "--system-prompt", system, "--mcp-config", json.dumps(config), "--strict-mcp-config",
                   "--tools", "WebSearch,WebFetch" if web else "",
                   "--allowedTools", "mcp__harness" + (",WebSearch,WebFetch" if web else "")]
            if images:  # pictures can't go in as plain text: send the message as one stream-json line
                cmd += ["--input-format", "stream-json"]
                content = [*({"type": "image", "source": {"type": "base64", "media_type": i["mime"], "data": i["data"]}}
                             for i in images), {"type": "text", "text": user_text}]
                user_text = json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"
            cmd += ["--session-id", session] if first else ["--resume", session]
            if self.spec.model:
                cmd += ["--model", self.spec.model]
            if self.spec.effort:
                cmd += ["--effort", self.spec.effort]
            env = {**os.environ, "MCP_TOOL_TIMEOUT": "1000000"}  # approvals can take a while
            proc = subprocess.Popen(cmd, cwd=self.workdir, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, env=env)
            watchdog = threading.Thread(target=self._kill_on_cancel, args=(proc,), daemon=True)
            watchdog.start()
            proc.stdin.write(user_text)
            proc.stdin.close()
            result = None
            for line in proc.stdout:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                result = self._handle(event) or result
            proc.wait()
            stderr = proc.stderr.read()
        finally:
            mcp.close()
        if self.cancel.is_set():
            return TurnResult("cancelled")
        if result is None:
            if first:
                state.pop("session_id", None)
            raise EngineError(f"claude CLI failed (exit {proc.returncode}): {stderr.strip()[-500:]}")
        if result.get("is_error") and "not logged in" in str(result.get("result", "")).lower():
            if first:
                state.pop("session_id", None)
            raise EngineError("Claude Code is not signed in: sign in under Accounts (bottom left), "
                              "or run `claude` and use /login")
        usage, model = self._turn_usage(state, result, first)
        status = "error" if result.get("is_error") else "done"
        if result.get("subtype") == "error_max_turns":
            status = "max_turns"
        if status == "error":
            self.emit({"type": "error", "message": str(result.get("result") or "the CLI reported an error")})
        return TurnResult(status, usage, model or self.spec.model or "")

    @staticmethod
    def _turn_usage(state: dict, result: dict, first: bool) -> tuple[dict, str]:
        """Usage of this turn only. The CLI reports per-model totals for the whole session, so take the
        difference to the previous turn's totals (kept in the thread state)."""
        fields = {"inputTokens": "input_tokens", "outputTokens": "output_tokens",
                  "cacheReadInputTokens": "cache_read_tokens", "cacheCreationInputTokens": "cache_write_tokens",
                  "costUSD": "cost_usd"}
        current = result.get("modelUsage") or {}
        previous = {} if first else state.get("cli_model_usage", {})
        usage: dict = {}
        cost_by_model: dict[str, float] = {}
        for name, totals in current.items():
            before = previous.get(name, {})
            for src, dst in fields.items():
                delta = max(0, (totals.get(src) or 0) - (before.get(src) or 0))
                if delta:
                    usage[dst] = usage.get(dst, 0) + delta
            cost_by_model[name] = max(0.0, (totals.get("costUSD") or 0) - (before.get("costUSD") or 0))
        state["cli_model_usage"] = current
        if "cost_usd" in usage:
            usage["cost_usd"] = round(usage["cost_usd"], 4)
        # Claude Code also uses a small model for background chores; report the one that did the work.
        model = max(cost_by_model, key=cost_by_model.get) if cost_by_model else ""
        return usage, model

    def _kill_on_cancel(self, proc: subprocess.Popen) -> None:
        while proc.poll() is None:
            if self.cancel.wait(0.5):
                proc.kill()
                return

    def _handle(self, event: dict) -> dict | None:
        kind = event.get("type")
        if kind == "result":
            return event
        if event.get("parent_tool_use_id"):
            return None  # sub-agent chatter
        if kind == "stream_event":
            e = event.get("event") or {}
            if e.get("type") == "content_block_delta" and (e.get("delta") or {}).get("type") == "text_delta":
                self.emit({"type": "text", "delta": e["delta"]["text"]})
        elif kind == "assistant":
            for block in (event.get("message") or {}).get("content") or []:
                # Built-in web tools are reported here; toolbox tools report themselves.
                if block.get("type") == "tool_use" and not str(block.get("name", "")).startswith("mcp__"):
                    self._builtin[block.get("id")] = (str(block.get("name")), block.get("input") or {})
                    self.emit({"type": "tool_call", "id": block.get("id"), "name": block.get("name"),
                               "args": block.get("input") or {}, "server": True})
        elif kind == "user":
            for block in (event.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_result" and \
                        block.get("tool_use_id") in self._builtin:
                    content = block.get("content")
                    if isinstance(content, list):  # text blocks
                        content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict)) or json.dumps(content)
                    text = content if isinstance(content, str) else json.dumps(content)
                    result = {"type": "tool_result", "id": block.get("tool_use_id"), "name": "",
                              "is_error": bool(block.get("is_error")), "output": text[:2000], "server": True}
                    sources = [] if block.get("is_error") else cli_web_sources(*self._builtin[block["tool_use_id"]], text)
                    if sources:
                        result["sources"] = sources
                    self.emit(result)
        return None


# ------------------------------------------------- ChatGPT subscription (Codex CLI)

# Codex's own tools that could reach the machine or spawn agents: off. Everything goes through the
# toolbox (via MCP), so limits and approvals are the same as for every other model. Code mode stays on:
# Codex calls MCP tools through it; without shell/exec/js it can't touch files (tested), and the
# read-only sandbox blocks its patch tool.
CODEX_DISABLED = ["shell_tool", "unified_exec", "js_repl", "browser_use", "computer_use", "in_app_browser",
                  "image_generation", "multi_agent", "multi_agent_v2", "enable_fanout", "apps", "plugins",
                  "memories"]


CLI_OWN_TOOLS = frozenset({"web_search"})


def _toml(value) -> str:
    return json.dumps(value)  # JSON strings and string arrays are valid TOML


class CodexChat(ChatEngine):
    """OpenAI models via the unmodified Codex CLI with your own ChatGPT subscription. One Codex session
    per thread, resumed each turn. Its built-in shell and code tools are disabled and it runs in a
    read-only sandbox; the toolbox is reached through a stdio bridge to the turn's MCP endpoint."""

    def turn(self, state, system, user_text, images=(), audio=()):
        cli = self.spec.provider.options.get("command") or shutil.which("codex")
        if not cli:
            raise EngineError("'codex' CLI not found")
        if subprocess.run([cli, "login", "status"], capture_output=True, text=True, timeout=60).returncode != 0:
            raise EngineError("Codex is not signed in: sign in under Accounts (bottom left), "
                              "or run `codex login --device-auth`")
        self.workdir.mkdir(parents=True, exist_ok=True)
        thread_id = state.get("codex_thread")
        web = self.toolbox.recipe.web
        mcp = RunMcpServer(self.toolbox, CLI_OWN_TOOLS)  # the CLI searches the web itself
        try:
            config = {
                "mcp_servers.harness.command": _toml(sys.executable),
                "mcp_servers.harness.args": _toml(["-m", "aibrain.harness.mcp_bridge", mcp.url]),
                "mcp_servers.harness.env": "{BRAIN_MCP_TOKEN=" + _toml(mcp.token) + "}",
                "mcp_servers.harness.tool_timeout_sec": "1200",  # approvals can take a while
                "mcp_servers.harness.default_tools_approval_mode": _toml("approve"),
                "sandbox_mode": _toml("read-only"),
                "approval_policy": _toml("never"),
                "web_search": _toml("live" if web else "disabled"),
            }
            if self.spec.effort:
                config["model_reasoning_effort"] = _toml(self.spec.effort)
            args = [a for k, v in config.items() for a in ("-c", f"{k}={v}")]
            args += [a for f in CODEX_DISABLED for a in ("--disable", f)]
            if self.spec.model:
                args += ["-m", self.spec.model]
            args += [f"--image={i['path']}" for i in images]
            common = ["--json", "--skip-git-repo-check", "--ignore-user-config", *args]
            cmd = [cli, "exec", "resume", *common, thread_id, "-"] if thread_id else [cli, "exec", *common, "-"]
            # A resumed session already has its instructions; a new one gets them with the first message.
            prompt = user_text if thread_id else f"{system}\n\n---\n\n{user_text}"
            proc = subprocess.Popen(cmd, cwd=self.workdir, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, start_new_session=(os.name != "nt"))
            threading.Thread(target=self._stop_on_cancel, args=(proc,), daemon=True).start()
            proc.stdin.write(prompt)
            proc.stdin.close()
            usage: dict = {}
            errors: list[str] = []
            answered = False
            searches: list[str] = []   # ids of this turn's web searches, in order
            cited: set[str] = set()    # pages already listed as sources
            for line in proc.stdout:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind, item = event.get("type"), event.get("item") or {}
                if kind == "thread.started" and event.get("thread_id"):
                    state["codex_thread"] = event["thread_id"]
                elif kind == "item.completed" and item.get("type") == "agent_message" and \
                        (item.get("text") or "").strip():
                    # After a search, the pages the answer cites are its sources: Codex reports no results.
                    links = [x for x in cited_links(item["text"]) if x["url"] not in cited] if searches else []
                    if links:
                        cited.update(x["url"] for x in links)
                        self.emit({"type": "tool_result", "id": searches[-1], "name": "", "is_error": False,
                                   "server": True, "output": "cited in the answer:\n" + _source_lines(links),
                                   "sources": links})
                    self.emit({"type": "text", "delta": ("\n\n" if answered else "") + item["text"].strip()})
                    answered = True
                elif kind in ("item.started", "item.completed") and item.get("type") == "web_search":
                    call_id = item.get("id") or f"search-{len(searches) + 1}"
                    if call_id not in searches:  # some versions only report the finished search
                        searches.append(call_id)
                        self.emit({"type": "tool_call", "id": call_id, "name": "web_search",
                                   "args": {"query": item.get("query", "")}, "server": True})
                    if kind == "item.completed":
                        result = codex_web_result({**item, "id": call_id})
                        cited.update(x["url"] for x in result.get("sources", []))
                        self.emit(result)
                elif kind == "turn.completed":
                    usage = self._turn_usage(state, event.get("usage") or {}, resumed=bool(thread_id))
                elif kind in ("error", "turn.failed"):
                    err = event.get("error") or {}
                    errors.append(str(event.get("message") or (err.get("message") if isinstance(err, dict) else err)))
            proc.wait()
            stderr = proc.stderr.read()
        finally:
            mcp.close()
        if self.cancel.is_set():
            return TurnResult("cancelled", usage, self.spec.model or "")
        if not answered and (errors or proc.returncode != 0):
            if not thread_id:
                state.pop("codex_thread", None)
            detail = errors[-1] if errors else stderr.strip()[-400:]
            raise EngineError(f"Codex failed: {detail}")
        return TurnResult("done", usage, self.spec.model or "codex default")

    @staticmethod
    def _turn_usage(state: dict, totals: dict, resumed: bool) -> dict:
        """Codex reports token totals for the whole session; this turn's share is the difference."""
        keys = ("input_tokens", "cached_input_tokens", "output_tokens")
        before = state.get("codex_usage", {}) if resumed else {}
        delta = {k: max(0, (totals.get(k) or 0) - (before.get(k) or 0)) for k in keys}
        state["codex_usage"] = {k: totals.get(k) or 0 for k in keys}
        usage = {"input_tokens": max(0, delta["input_tokens"] - delta["cached_input_tokens"]),
                 "cache_read_tokens": delta["cached_input_tokens"], "output_tokens": delta["output_tokens"]}
        return {k: v for k, v in usage.items() if v}

    def _stop_on_cancel(self, proc: subprocess.Popen) -> None:
        while proc.poll() is None:
            if self.cancel.wait(0.5):
                try:
                    if os.name != "nt":
                        os.killpg(proc.pid, 15)  # also stops the native binary behind the launcher
                    else:
                        proc.terminate()
                except OSError:
                    pass
                return


# ------------------------------------------- Google Antigravity subscription (agy CLI)

class AntigravityChat(ChatEngine):
    """Gemini Neon, Carbon, Helium, Hydrogen and Orchestrator via the unmodified Antigravity CLI
    (`agy`) with your Google subscription. One conversation per thread (`--conversation`), resumed
    each turn. Built-in shell, file-write and URL tools are denied via session settings; all brain,
    file, shell and web tools go through the toolbox over the turn's HTTP MCP endpoint."""

    def turn(self, state, system, user_text, images=(), audio=()):
        cli = self.spec.provider.options.get("command") or shutil.which("agy")
        if not cli:
            raise EngineError("'agy' CLI not found")
        if subprocess.run([cli, "login", "--status"], capture_output=True, text=True, timeout=60).returncode != 0:
            raise EngineError("Antigravity is not signed in: sign in under Accounts (bottom left), "
                              "or run `agy login --no-browser`")
        self.workdir.mkdir(parents=True, exist_ok=True)
        conv_id = state.get("agy_conversation")
        mcp = RunMcpServer(self.toolbox)
        agents_dir = self.workdir / ".agents"
        agents_dir.mkdir(exist_ok=True)
        settings_path = self.workdir / "_settings.json"
        try:
            (agents_dir / "mcp_config.json").write_text(json.dumps({
                "mcpServers": {"harness": {"serverUrl": mcp.url, "headers": {"Authorization": f"Bearer {mcp.token}"},
                                           "timeoutSeconds": 1200}},
            }), encoding="utf-8")
            settings_path.write_text(json.dumps(agy_settings(self.workdir, "harness")), encoding="utf-8")
            _, slug_map = agy_catalog(cli) if self.spec.model else ([], {})
            cmd = [cli, "--no-server", "--disable-slash-commands", "--settings", str(settings_path),
                   "--input-format", "stream-json", "--output-format", "stream-json",
                   *agy_model_args(self.spec.model, self.spec.effort, slug_map)]
            if conv_id:
                cmd += ["--conversation", conv_id]
            body = self._with_media(user_text, images, audio)
            prompt = (body if conv_id else
                      f"{system}\n\nUse only the MCP tools from the 'harness' server (not built-in shell, "
                      "file-write or browser tools). For attached image or audio files in _attachments/, you may use "
                      f"read_file.\n\n---\n\n{body}")
            proc = subprocess.Popen(cmd, cwd=self.workdir, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, start_new_session=(os.name != "nt"))
            threading.Thread(target=self._stop_on_cancel, args=(proc,), daemon=True).start()
            proc.stdin.write(json.dumps({"event": "user", "message": {"content": prompt}}) + "\n")
            proc.stdin.close()

            usage: dict = {}
            model = self.spec.model or ""
            errors: list[str] = []
            streamed: list[str] = []
            final_text = ""
            searches: list[str] = []
            seen_search_calls: set[str] = set()
            for line in proc.stdout:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind = event.get("event")
                if kind == "init":
                    if event.get("conversation_id"):
                        state["agy_conversation"] = str(event["conversation_id"])
                    init = event.get("init") or {}
                    if init.get("model"):
                        model = str(init["model"])
                elif kind == "step_update":
                    step = event.get("step_update") or {}
                    stype = step.get("step_type")
                    if stype == "agent_response" and step.get("text_delta"):
                        delta = str(step["text_delta"])
                        streamed.append(delta)
                        self.emit({"type": "text", "delta": delta})
                    elif stype == "tool" and step.get("tool_name") == "search_web":
                        info = step.get("tool_info") or {}
                        call_id = f"agy-search-{step.get('step_index', len(searches) + 1)}"
                        if call_id not in seen_search_calls:
                            seen_search_calls.add(call_id)
                            searches.append(call_id)
                            self.emit({"type": "tool_call", "id": call_id, "name": "search_web",
                                       "args": info.get("parameters") or {}, "server": True})
                        if step.get("state") in ("DONE", "ERROR"):
                            err = info.get("error") or {}
                            is_err = step.get("state") == "ERROR" or bool(err)
                            out = str(err.get("message") if isinstance(err, dict) else err) if is_err \
                                else str(info.get("output") or "")
                            self.emit({"type": "tool_result", "id": call_id, "name": "", "is_error": is_err,
                                       "output": out[:2000], "server": True})
                elif kind == "result":
                    res = event.get("result") or {}
                    if res.get("conversation_id"):
                        state["agy_conversation"] = str(res["conversation_id"])
                    if res.get("response"):
                        final_text = str(res["response"])
                    usage = self._turn_usage(state, res.get("usage") or {}, resumed=bool(conv_id))
                    if res.get("status") not in (None, "SUCCESS"):
                        errors.append(str(res.get("error") or f"Antigravity ended with status {res.get('status')}"))
            proc.wait()
            stderr = proc.stderr.read()
        finally:
            mcp.close()
        if self.cancel.is_set():
            return TurnResult("cancelled", usage, model)
        if final_text and not streamed:
            streamed.append(final_text)
            self.emit({"type": "text", "delta": final_text})
        if searches and streamed:
            links = cited_links("".join(streamed))
            if links:
                self.emit({"type": "tool_result", "id": searches[-1], "name": "", "is_error": False,
                           "server": True, "output": "cited in the answer:\n" + _source_lines(links),
                           "sources": links})
        if not streamed and (errors or proc.returncode != 0):
            if not conv_id:
                state.pop("agy_conversation", None)
            detail = errors[-1] if errors else stderr.strip()[-400:]
            raise EngineError(f"Antigravity failed: {detail}")
        if errors:
            self.emit({"type": "error", "message": errors[-1]})
            return TurnResult("error", usage, model)
        return TurnResult("done", usage, model or "antigravity default")

    @staticmethod
    def _turn_usage(state: dict, totals: dict, resumed: bool) -> dict:
        """Antigravity reports cumulative token totals for the conversation; take this turn's delta."""
        keys = ("input_tokens", "cache_read_tokens", "output_tokens")
        before = state.get("agy_usage", {}) if resumed else {}
        delta = {k: max(0, int(totals.get(k) or 0) - int(before.get(k) or 0)) for k in keys}
        state["agy_usage"] = {k: int(totals.get(k) or 0) for k in keys}
        return {k: v for k, v in delta.items() if v}

    def _with_media(self, user_text: str, images: list[dict], audio: list[dict] = ()) -> str:
        """Copy attached images and audio into the session folder so Antigravity can inspect them with read_file."""
        if not images and not audio:
            return user_text
        folder = self.workdir / "_attachments"
        folder.mkdir(exist_ok=True)
        notes = []
        for kind, items in (("image", images), ("audio", audio)):
            for idx, item in enumerate(items, 1):
                src = Path(item["path"])
                safe = re.sub(r"[^A-Za-z0-9._-]", "_", src.name or f"{kind}-{idx}")
                dest = (folder / f"{uuid.uuid4().hex[:8]}-{safe}").resolve()
                shutil.copy2(src, dest)
                notes.append(f"[Attached {kind}: call read_file on {dest}]")
        return "\n".join(notes) + "\n\n" + user_text

    def _stop_on_cancel(self, proc: subprocess.Popen) -> None:
        while proc.poll() is None:
            if self.cancel.wait(0.5):
                try:
                    if os.name != "nt":
                        os.killpg(proc.pid, 15)
                    else:
                        proc.terminate()
                except OSError:
                    pass
                return


CHAT_ENGINES = {"anthropic": AnthropicChat, "openai": OpenAIChat, "claude_code": ClaudeCodeChat,
                "codex": CodexChat, "antigravity": AntigravityChat}
