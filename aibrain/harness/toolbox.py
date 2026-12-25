"""Everything a chat agent can call: the brain (always, in full), plus files, shell and web as
its recipe allows. Risky calls wait for the user's approval. Every call is reported as events."""

from __future__ import annotations

import base64
import html
import ipaddress
import json
import re
import shlex
import socket
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .. import ledger, tools as brain_tools
from ..extractors import extract_text, html_to_text
from ..vault import Vault, VaultError
from .files import FilesError, LocalFiles
from .mcp_client import McpClientError, connect_mcp, sanitize_tool_name
from .recipes import Recipe

MAX_RESULT_CHARS = 30_000
SHELL_META_RE = re.compile(r"[;&|`$<>\n\\(){}]")

Emit = Callable[[dict], None]


class ToolError(Exception):
    """A refused or failed tool call; the message goes back to the model."""


@dataclass
class Tool:
    name: str
    description: str
    schema: dict
    handler: Callable[[dict], str]
    approval: Callable[[dict], str | None] | None = None  # returns a reason when approval is needed


class Sourced(str):
    """A tool's output together with the web pages it came from ({url, title, kind}); kind is "page" for
    a page that was read and "result" for a search result. The UI lists them under the answer."""
    sources: list[dict]

    def __new__(cls, text: str, sources: list[dict]):
        out = super().__new__(cls, text)
        out.sources = sources
        return out


def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


def _clip(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n\n… [{len(text) - limit} characters omitted] …\n\n{text[-half:]}"


# ------------------------------------------------------------------------ approvals

# Multi-word tools whose subcommand matters when suggesting a per-thread approval rule.
_TWO_WORD_CMDS = {"git", "npm", "pnpm", "yarn", "npx", "bun", "cargo", "go", "pip", "uv", "poetry", "gh", "kubectl", "helm"}
_THREE_WORD_CMDS = {("docker", "compose"), ("python", "-m"), ("python3", "-m")}


def command_prefix(command: str) -> str | None:
    """Suggest a safe allowlist prefix for a shell command (None if it uses shell metacharacters)."""
    if not command or SHELL_META_RE.search(command):
        return None
    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    if not tokens:
        return None
    first = tokens[0]
    base = Path(first).name.lower()
    if len(tokens) >= 3 and (base, tokens[1]) in _THREE_WORD_CMDS and not tokens[2].startswith("-"):
        return " ".join(tokens[:3])
    if len(tokens) >= 2 and base in _TWO_WORD_CMDS and not tokens[1].startswith("-"):
        return " ".join(tokens[:2])
    return first


def approval_suggestion(tool: str, args: dict, mcp_server: str | None = None) -> dict | None:
    """Optional 'remember for this chat' rule offered alongside an approval request."""
    if mcp_server:
        return {"kind": "mcp", "server": mcp_server, "label": f"Allow `{mcp_server}` MCP tools in this chat"}
    if tool in ("fs_write", "fs_edit"):
        return {"kind": "writes", "label": "Allow file edits in this chat"}
    if tool == "run_command":
        prefix = command_prefix(str(args.get("command") or ""))
        if prefix:
            return {"kind": "command", "prefix": prefix, "label": f"Always allow `{prefix}` in this chat"}
    return None


class ApprovalBroker:
    """Holds tool calls until the user approves or denies them (from the UI or the terminal)."""

    def __init__(self):
        self._pending: dict[str, dict] = {}
        self._lock = threading.Lock()

    def request(self, run_id: str, tool: str, args: dict, reason: str, emit: Emit,
                cancel: threading.Event | None = None, timeout: float = 900,
                suggestion: dict | None = None) -> tuple[bool, bool]:
        """Wait for approval. Returns (approved, remember)."""
        aid = uuid.uuid4().hex[:12]
        event = threading.Event()
        entry = {"id": aid, "run_id": run_id, "tool": tool, "args": args, "reason": reason,
                 "suggestion": suggestion, "event": event, "approved": False, "remember": False}
        with self._lock:
            self._pending[aid] = entry
        req = {"type": "approval_request", "approval_id": aid, "tool": tool, "args": args, "reason": reason}
        if suggestion:
            req["suggestion"] = suggestion
        emit(req)
        waited = 0.0
        while not event.wait(0.5):
            waited += 0.5
            if waited >= timeout or (cancel is not None and cancel.is_set()):
                break
        with self._lock:
            self._pending.pop(aid, None)
        emit({"type": "approval_resolved", "approval_id": aid, "approved": entry["approved"],
              "remember": entry["remember"]})
        return entry["approved"], entry["remember"]

    def resolve(self, approval_id: str, approved: bool, remember: bool = False) -> bool:
        with self._lock:
            entry = self._pending.get(approval_id)
        if entry is None:
            return False
        entry["approved"] = bool(approved)
        entry["remember"] = bool(approved and remember)
        entry["event"].set()
        return True

    def pending(self, run_id: str | None = None) -> list[dict]:
        with self._lock:
            return [{k: v for k, v in e.items() if k != "event"} for e in self._pending.values()
                    if run_id is None or e["run_id"] == run_id]


# -------------------------------------------------------------------------- toolbox

class Toolbox:
    def __init__(self, vault: Vault, recipe: Recipe, actor: str, emit: Emit, broker: ApprovalBroker,
                 run_id: str = "", cancel: threading.Event | None = None, searxng_url: str | None = None,
                 import_roots: list[Path] | None = None, read_only: bool = False, auto_approve: bool = False,
                 attachments: dict[str, str] | None = None, save_conversation: Callable[[], None] | None = None,
                 files=None, blocked_paths: list[str] | None = None, local_only_paths: list[str] | None = None,
                 thread_approvals: dict | None = None, settings=None):
        self.vault = vault
        self.files = files or LocalFiles()  # where the recipe's folders are: here, or on a connected machine
        self.recipe = recipe
        self.settings = settings
        self.emit = emit
        self.broker = broker
        self.run_id = run_id
        self.cancel = cancel
        self.searxng_url = searxng_url
        self.read_only = read_only        # no tool that changes anything (brain, files, shell)
        self.auto_approve = auto_approve  # "full auto": nothing waits for the user
        self.thread_approvals = thread_approvals if thread_approvals is not None else {}
        self._call_local = threading.local()
        self._mcp_clients: list = []
        self._mcp_tool_server: dict[str, str] = {}
        # Files of a project on this machine can be added to the brain as sources; a connected machine's can't.
        local = recipe.workspaces if recipe.machine is None else []
        self.ctx = brain_tools.Context(actor=actor, import_roots=list(import_roots or []) + local,
                                       blocked_paths=list(blocked_paths or []),
                                       local_only_paths=list(local_only_paths or []))
        self.tools: dict[str, Tool] = {}
        for t in brain_tools.TOOLS.values():
            if not (read_only and t.writes):
                self.tools[t.name] = Tool(t.name, t.description, t.schema, self._brain_handler(t.name))
        if settings is not None:
            self._add_fanout_tool()
        if recipe.files:
            self._add_file_tools()
            if read_only:
                self.tools.pop("fs_write", None)
                self.tools.pop("fs_edit", None)
        if recipe.shell and not read_only:
            self._add_shell_tool()
        if recipe.web:
            self._add_web_tools()
        if recipe.bookkeeping:
            self._add_bookkeeping_tools()
        if recipe.mcp_servers:
            self._add_mcp_servers()
        if attachments:
            self._add_attachment_tool(attachments)
        if save_conversation and not read_only:
            self._add_save_tool(save_conversation)

    def close(self) -> None:
        """Close any external MCP server connections opened for this turn."""
        for client in self._mcp_clients:
            try:
                client.close()
            except Exception:
                pass
        self._mcp_clients.clear()

    def specs(self, exclude: set[str] = frozenset()) -> list[Tool]:
        return [t for name, t in self.tools.items() if name not in exclude]

    def call(self, name: str, args, call_id: str | None = None) -> tuple[str, bool]:
        """Run a tool call; emits tool_call/tool_result events. Returns (text, is_error)."""
        call_id = call_id or uuid.uuid4().hex[:12]
        args = args if isinstance(args, dict) else {}
        self.emit({"type": "tool_call", "id": call_id, "name": name, "args": args})
        tool = self.tools.get(name)
        sources = None
        try:
            if tool is None:
                raise ToolError(f"tool '{name}' is not available to this agent")
            reason = tool.approval(args) if tool.approval and not self.auto_approve else None
            if reason:
                suggestion = approval_suggestion(name, args, self._mcp_tool_server.get(name))
                approved, remember = self.broker.request(
                    self.run_id, name, args, reason, self.emit, self.cancel, suggestion=suggestion
                )
                if not approved:
                    raise ToolError("the user denied this action")
                if remember and suggestion:
                    self._remember_approval(suggestion)
            self._call_local.call_id = call_id
            try:
                raw = tool.handler(args)
            finally:
                self._call_local.call_id = None
            text, is_error, sources = _clip(raw), False, getattr(raw, "sources", None)
        except (ToolError, VaultError) as e:
            text, is_error = str(e), True
        except Exception as e:  # never let one tool call end the conversation
            text, is_error = f"internal error: {type(e).__name__}: {e}", True
        result = {"type": "tool_result", "id": call_id, "name": name, "is_error": is_error,
                  "output": text if len(text) <= 4000 else text[:4000] + "…"}
        if sources:
            result["sources"] = sources
        self.emit(result)
        return text, is_error

    def _remember_approval(self, suggestion: dict) -> None:
        kind = suggestion.get("kind")
        if kind == "writes":
            self.thread_approvals["writes"] = True
            self.emit({"type": "notice", "text": "Allowed file edits for this conversation."})
        elif kind == "command" and suggestion.get("prefix"):
            prefix = str(suggestion["prefix"])
            cmds = self.thread_approvals.setdefault("commands", [])
            if prefix not in cmds:
                cmds.append(prefix)
            self.emit({"type": "notice", "text": f"Allowed `{prefix}` commands for this conversation."})
        elif kind == "mcp" and suggestion.get("server"):
            server = str(suggestion["server"])
            servers = self.thread_approvals.setdefault("mcp", [])
            if server not in servers:
                servers.append(server)
            self.emit({"type": "notice", "text": f"Allowed `{server}` MCP tools for this conversation."})

    # ------------------------------------------------------------------- brain

    def _brain_handler(self, name: str) -> Callable[[dict], str]:
        if name != "add_source":
            return lambda args: brain_tools.call(self.vault, name, args, self.ctx)

        def add_source_handler(args: dict) -> str:
            file_arg = str(args.get("file") or "")
            if self.recipe.machine and self.recipe.workspaces and file_arg:
                # Check if the file is already local (inbox or an uploaded attachment); if not, pull from connector.
                candidate = Path(file_arg).expanduser()
                if not candidate.is_absolute():
                    candidate = self.vault.root / candidate
                local_allowed = [self.vault.root / "inbox", *self.ctx.import_roots]
                is_local = any(candidate.resolve().is_relative_to(r.expanduser().resolve()) for r in local_allowed) and candidate.is_file()
                if not is_local:
                    fetched = self._files("read_bytes", path=file_arg)
                    raw = base64.b64decode(fetched["data"])
                    fname = Path(fetched["name"]).name or "source"
                    with tempfile.TemporaryDirectory(prefix="brain-remote-src-") as td:
                        tmp_path = Path(td) / fname
                        tmp_path.write_bytes(raw)
                        old_roots = list(self.ctx.import_roots)
                        self.ctx.import_roots = [*old_roots, Path(td)]
                        try:
                            return brain_tools.call(self.vault, "add_source", {**args, "file": str(tmp_path)}, self.ctx)
                        finally:
                            self.ctx.import_roots = old_roots
            return brain_tools.call(self.vault, name, args, self.ctx)

        return add_source_handler

    def _add_fanout_tool(self) -> None:
        from ..agents import fanout_ask

        def fanout(args: dict) -> str:
            branches = args.get("branches")
            if branches is not None and not isinstance(branches, list):
                raise ToolError("branches must be a list of folder paths")
            res = fanout_ask(
                str(args["question"]),
                self.vault,
                self.settings,
                branches=[str(b) for b in branches] if branches else None,
            )
            return res.text or "(no findings)"

        self.tools["fanout_search"] = Tool(
            "fanout_search",
            "Run parallel branch-scoped sub-navigators across multiple brain folders and merge their cited findings. "
            "Use for broad cross-project or cross-vault questions (e.g. 'how do all my projects handle auth?').",
            _schema(
                {
                    "question": {"type": "string", "description": "Broad question to investigate across branches"},
                    "branches": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional vault folders to probe (default: auto-select non-empty branches)",
                    },
                },
                ["question"],
            ),
            fanout,
        )

    # ------------------------------------------------------------------- files

    def _files(self, op: str, *, on_output=None, cancel=None, **args):
        """One file or command operation in the recipe's folders, wherever they are (see files.py)."""
        try:
            payload = {"roots": [str(w) for w in self.recipe.workspaces], **args}
            if on_output is not None or cancel is not None:
                return self.files.call(op, payload, on_output=on_output, cancel=cancel)
            return self.files.call(op, payload)
        except FilesError as e:
            raise ToolError(str(e))

    def _add_file_tools(self) -> None:
        roots = ", ".join(map(str, self.recipe.workspaces))
        path_prop = {"type": "string", "description": f"Path, absolute or relative to {self.recipe.workspaces[0]}"}

        def fs_list(args):
            return self._files("list", path=args.get("path", "."), depth=int(args.get("depth") or 2))

        def fs_read(args):
            return self._files("read", path=args["path"], start_line=int(args.get("start_line") or 1),
                               max_lines=int(args.get("max_lines") or 500))

        def fs_search(args):
            return self._files("search", pattern=args["pattern"], path=args.get("path", "."),
                               glob=args.get("glob") or "*")

        def write_reason(args):
            if not self.recipe.approve_writes or self.thread_approvals.get("writes"):
                return None
            return self._files("write_preview", path=args["path"], content=args.get("content", ""))

        def fs_write(args):
            return self._files("write", path=args["path"], content=args.get("content", ""))

        def edit_reason(args):
            if not self.recipe.approve_writes or self.thread_approvals.get("writes"):
                return None
            return self._files("edit_preview", path=args["path"], find=args["find"], replace=args.get("replace", ""))

        def fs_edit(args):
            return self._files("edit", path=args["path"], find=args["find"], replace=args.get("replace", ""))

        self.tools.update({
            "fs_list": Tool("fs_list", f"List files and folders (workspaces: {roots}).",
                            _schema({"path": path_prop, "depth": {"type": "integer", "description": "1-4, default 2"}}, []),
                            fs_list),
            "fs_read": Tool("fs_read", "Read a file with line numbers (long files in pages).",
                            _schema({"path": path_prop, "start_line": {"type": "integer"},
                                     "max_lines": {"type": "integer", "description": "default 500"}}, ["path"]),
                            fs_read),
            "fs_search": Tool("fs_search", "Search file contents with a regular expression.",
                              _schema({"pattern": {"type": "string"}, "path": path_prop,
                                       "glob": {"type": "string", "description": "file name filter, e.g. *.py"}},
                                      ["pattern"]), fs_search),
            "fs_write": Tool("fs_write", "Create a file or replace its whole content.",
                             _schema({"path": path_prop, "content": {"type": "string"}}, ["path", "content"]),
                             fs_write, write_reason),
            "fs_edit": Tool("fs_edit", "Replace one exact passage in a file (must occur exactly once).",
                            _schema({"path": path_prop, "find": {"type": "string"}, "replace": {"type": "string"}},
                                    ["path", "find", "replace"]), fs_edit, edit_reason),
        })

    # ------------------------------------------------------------------- shell

    def _allowed_command(self, command: str) -> bool:
        if SHELL_META_RE.search(command):
            return False  # chained or redirected commands always need approval
        c = " ".join(command.split())
        allowed = list(self.recipe.shell_allow) + list(self.thread_approvals.get("commands") or [])
        return any(c == a or c.startswith(a + " ") for a in allowed)

    def _add_shell_tool(self) -> None:
        def reason(args):
            if self._allowed_command(args.get("command", "")):
                return None
            return self._files("run_preview", command=args.get("command", ""), cwd=args.get("cwd", "."))

        def run_command(args):
            cid = getattr(self._call_local, "call_id", None)
            on_out = (lambda chunk: self.emit({"type": "tool_output", "id": cid, "delta": chunk})) if cid else None
            return self._files("run", command=args["command"], cwd=args.get("cwd", "."),
                               timeout=int(args.get("timeout") or 120), on_output=on_out, cancel=self.cancel)

        self.tools["run_command"] = Tool(
            "run_command",
            "Run a shell command in a workspace folder. The user approves each command unless it is on the "
            "agent's allowlist.",
            _schema({"command": {"type": "string"},
                     "cwd": {"type": "string", "description": f"Folder, default {self.recipe.workspaces[0]}"},
                     "timeout": {"type": "integer", "description": "seconds, default 120"}}, ["command"]),
            run_command, reason)

    # ------------------------------------------------------------------ saving

    def _add_save_tool(self, request: Callable[[], None]) -> None:
        def save(args):
            request()
            return ("This conversation will be saved into the brain as soon as your answer is complete: the "
                    "whole transcript, and the librarian then files what matters into notes. Tell the user so; "
                    "don't write the same things into notes yourself.")

        self.tools["save_conversation"] = Tool(
            "save_conversation",
            "Save this whole conversation into the brain: its transcript is kept, and the librarian files the "
            "decisions, facts, todos and preferences in it into notes. Use it when the user asks to save, keep or "
            "remember this conversation or chat. To remember one specific thing, write a note instead.",
            _schema({}, []), save)

    # ------------------------------------------------------------- attachments

    def _add_attachment_tool(self, texts: dict[str, str]) -> None:
        """`texts`: the files attached in this conversation, by name, with the file holding their text."""
        def read_attachment(args):
            path = texts.get(str(args.get("name")))
            if path is None:
                raise ToolError(f"no attached file named '{args.get('name')}'; attached: {', '.join(texts)}")
            text = Path(path).read_text(encoding="utf-8")
            start = max(0, int(args.get("start") or 0))
            chunk = text[start:start + max(1, min(int(args.get("max_chars") or 20_000), 60_000))]
            end = start + len(chunk)
            more = f"; continue with start {end}" if end < len(text) else "; this is the end"
            return f"[{args['name']}: characters {start}-{end} of {len(text)}{more}]\n{chunk}"

        self.tools["read_attachment"] = Tool(
            "read_attachment",
            "Read a slice of a file the user attached in this conversation. Short files are already in the "
            "message; use this for the rest of a long one.",
            _schema({"name": {"type": "string", "description": "The attached file's name"},
                     "start": {"type": "integer", "description": "First character, default 0"},
                     "max_chars": {"type": "integer", "description": "default 20000"}}, ["name"]), read_attachment)

    # --------------------------------------------------------------------- web

    def _add_web_tools(self) -> None:
        def web_fetch(args):
            text, ctype, title = fetch_url(args["url"])
            limit = min(int(args.get("max_chars") or 20_000), 60_000)
            return Sourced(f"[{args['url']} · {ctype}]\n{_clip(text, limit)}",
                           [{"url": args["url"], "title": title, "kind": "page"}])

        self.tools["web_fetch"] = Tool(
            "web_fetch", "Fetch a web page or document and return its text.",
            _schema({"url": {"type": "string"}, "max_chars": {"type": "integer", "description": "default 20000"}},
                    ["url"]), web_fetch)

        def web_search(args):
            limit = max(1, min(int(args.get("limit") or 8), 20))
            results = search_web(args["query"], limit, self.searxng_url)
            text = "\n".join(f"- {r['title']}\n  {r['url']}\n  {r['snippet'][:300]}" for r in results)
            return Sourced(text or "no results", [{"url": r["url"], "title": r["title"], "kind": "result"}
                                                  for r in results if r["url"].startswith(("http://", "https://"))])

        self.tools["web_search"] = Tool(
            "web_search", "Search the web. Returns titles, URLs and snippets; use web_fetch to read a page.",
            _schema({"query": {"type": "string"}, "limit": {"type": "integer", "description": "default 8, at most 20"}},
                    ["query"]), web_search)

    # ------------------------------------------------------------ bookkeeping

    def _add_bookkeeping_tools(self) -> None:
        def _checked_path(raw: str | None) -> str:
            rel = ledger._norm_ledger_path(self.vault, raw)
            self.ctx.check_access(rel)
            return rel

        def ledger_query(args):
            with self.vault.lock:
                rel = _checked_path(args.get("path"))
                report = ledger.query_entries(
                    self.vault,
                    path=rel,
                    year=args.get("year"),
                    month=args.get("month"),
                    kind=args.get("kind"),
                    category=args.get("category"),
                    vendor=args.get("vendor"),
                    currency=args.get("currency"),
                )
            return ledger.format_report(report)

        self.tools["ledger_query"] = Tool(
            "ledger_query",
            "Query the deterministic bookkeeping CSV ledger in the vault and compute exact Decimal net/tax/gross "
            "and VAT totals by currency and category.",
            _schema({
                "path": {"type": "string", "description": f"Vault-relative CSV path (default {ledger.DEFAULT_LEDGER})"},
                "year": {"type": "integer", "description": "Filter by 4-digit year, e.g. 2026"},
                "month": {"type": "integer", "description": "Filter by month 1-12"},
                "kind": {"type": "string", "enum": ["expense", "income"]},
                "category": {"type": "string", "description": "Substring filter on category"},
                "vendor": {"type": "string", "description": "Substring filter on vendor"},
                "currency": {"type": "string", "description": "3-letter currency code, e.g. EUR"},
            }, []),
            ledger_query,
        )

        if self.read_only:
            return

        def ledger_record(args):
            with self.vault.lock:
                rel = _checked_path(args.get("path"))
                with self.vault.transaction(self.ctx.actor, f"ledger record {args.get('vendor', '')}"):
                    saved_path, entry = ledger.record_entry(
                        self.vault,
                        date=args["date"],
                        vendor=args["vendor"],
                        description=args["description"],
                        kind=args.get("kind") or "expense",
                        category=args.get("category") or "general",
                        currency=args.get("currency") or "EUR",
                        gross=args.get("gross"),
                        net=args.get("net"),
                        tax_rate=args.get("tax_rate", 0),
                        invoice_no=args.get("invoice_no") or "",
                        source=args.get("source") or "",
                        notes=args.get("notes") or "",
                        path=rel,
                        allow_duplicate=bool(args.get("allow_duplicate", False)),
                    )
            return (f"recorded {entry.id} in {saved_path}: {entry.date} {entry.kind} {entry.vendor} — "
                    f"net {entry.net:.2f} + {entry.tax_rate.normalize():f}% ({entry.tax:.2f}) = {entry.gross:.2f} {entry.currency}")

        def ledger_delete(args):
            with self.vault.lock:
                rel = _checked_path(args.get("path"))
                with self.vault.transaction(self.ctx.actor, f"ledger delete {args['id']}"):
                    saved_path, entry = ledger.delete_entry(self.vault, args["id"], path=rel)
            return f"deleted {entry.id} ({entry.date} {entry.vendor} {entry.gross:.2f} {entry.currency}) from {saved_path}"

        self.tools["ledger_record"] = Tool(
            "ledger_record",
            "Record an expense or income entry in the vault's deterministic bookkeeping CSV ledger. Computes exact "
            "Decimal net, VAT/tax, and gross amounts from either gross or net plus tax_rate, and blocks duplicate "
            "invoice numbers or receipt sources.",
            _schema({
                "date": {"type": "string", "description": "ISO date YYYY-MM-DD"},
                "vendor": {"type": "string", "description": "Vendor or customer name"},
                "description": {"type": "string", "description": "Short item/service description"},
                "kind": {"type": "string", "enum": ["expense", "income"], "description": "Default 'expense'"},
                "category": {"type": "string", "description": "e.g. hosting, software, travel, consulting"},
                "currency": {"type": "string", "description": "3-letter code, default EUR"},
                "gross": {"type": "number", "description": "Total amount including tax (or pass net)"},
                "net": {"type": "number", "description": "Amount before tax (or pass gross)"},
                "tax_rate": {"type": "number", "description": "Tax/VAT percentage, e.g. 19, 7, or 0"},
                "invoice_no": {"type": "string", "description": "Invoice or receipt number (used for duplicate check)"},
                "source": {"type": "string", "description": "Wikilink or name of the ingested source receipt"},
                "notes": {"type": "string"},
                "path": {"type": "string", "description": f"Vault-relative CSV path (default {ledger.DEFAULT_LEDGER})"},
                "allow_duplicate": {"type": "boolean"},
            }, ["date", "vendor", "description"]),
            ledger_record,
        )

        self.tools["ledger_delete"] = Tool(
            "ledger_delete",
            "Delete a bookkeeping entry from the vault ledger CSV by its ULID id.",
            _schema({
                "id": {"type": "string", "description": "Entry ID returned by ledger_record or ledger_query"},
                "path": {"type": "string", "description": f"Vault-relative CSV path (default {ledger.DEFAULT_LEDGER})"},
            }, ["id"]),
            ledger_delete,
        )

    # ----------------------------------------------------------- external MCP

    def _add_mcp_servers(self) -> None:
        for server_name, cfg in self.recipe.mcp_servers.items():
            try:
                client = connect_mcp(cfg)
                remote_tools = client.list_tools()
            except McpClientError as e:
                self.emit({"type": "notice", "text": f"External MCP server '{server_name}' unavailable: {e}"})
                continue
            self._mcp_clients.append(client)
            for rt in remote_tools:
                remote_name = str(rt["name"])
                local_name = sanitize_tool_name(server_name, remote_name)
                if local_name in self.tools:
                    continue
                schema = rt.get("inputSchema")
                if not isinstance(schema, dict) or schema.get("type") != "object":
                    schema = {"type": "object", "properties": {}}
                desc = f"[MCP:{server_name}] " + str(rt.get("description") or remote_name)

                def make_handler(c=client, rname=remote_name):
                    def _call(args):
                        try:
                            text, is_err = c.call_tool(rname, args)
                        except McpClientError as e:
                            raise ToolError(str(e))
                        if is_err:
                            raise ToolError(text)
                        return text
                    return _call

                def make_approval(sname=server_name, rname=remote_name, needs=cfg.approve):
                    if not needs:
                        return None
                    def _reason(args):
                        if sname in (self.thread_approvals.get("mcp") or []):
                            return None
                        return f"Call external MCP tool {sname}/{rname}:\n{json.dumps(args, indent=2, ensure_ascii=False)[:1500]}"
                    return _reason

                self._mcp_tool_server[local_name] = server_name
                self.tools[local_name] = Tool(local_name, desc, schema, make_handler(), make_approval())


# ---------------------------------------------------------------------- web search

def search_web(query: str, limit: int = 8, searxng_url: str | None = None) -> list[dict]:
    """Search results as {title, url, snippet} from your own SearXNG, which needs no account or key.
    This is how models without a search of their own (local, OpenAI-compatible) search the web."""
    if not query.strip():
        raise ToolError("the search query is empty")
    if not searxng_url:
        raise ToolError("web search is not set up: start the searxng service (docker compose up -d) or set "
                        "web.searxng_url in the settings. web_fetch still works for a known address.")
    q = urllib.parse.urlencode({"q": query, "format": "json"})
    try:
        with urllib.request.urlopen(f"{searxng_url.rstrip('/')}/search?{q}", timeout=30) as r:
            results = json.loads(r.read())["results"]
    except urllib.error.HTTPError as e:
        hint = ": add json to search.formats in its settings.yml" if e.code == 403 else ""
        raise ToolError(f"web search failed: HTTP {e.code} from SearXNG{hint}")
    except OSError as e:
        raise ToolError(f"web search failed: cannot reach SearXNG at {searxng_url}: {getattr(e, 'reason', e)}")
    except (ValueError, KeyError, TypeError):
        raise ToolError("web search failed: SearXNG did not answer with JSON results")
    return [{"title": x.get("title") or "", "url": x.get("url") or "", "snippet": x.get("content") or ""}
            for x in results[:limit]]


# ----------------------------------------------------------------------- web fetch

def _public_host(host: str) -> None:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise ToolError(f"cannot resolve {host}: {e}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ToolError(f"{host} is a local or private address; agents may only fetch public web pages")


class _SafeRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _public_host(urllib.parse.urlparse(newurl).hostname or "")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def fetch_url(url: str, max_bytes: int = 5_000_000) -> tuple[str, str, str]:
    """The page's text, its content type and its title ("" when it has none)."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ToolError("only http(s) URLs can be fetched")
    _public_host(parsed.hostname)
    opener = urllib.request.build_opener(_SafeRedirects)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; ai-brain/0.1)"})
    try:
        with opener.open(req, timeout=30) as resp:
            data = resp.read(max_bytes)
            ctype = resp.headers.get_content_type()
            charset = resp.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as e:
        raise ToolError(f"HTTP {e.code} from {url}")
    except urllib.error.URLError as e:
        raise ToolError(f"cannot fetch {url}: {e.reason}")
    if ctype in ("text/html", "application/xhtml+xml"):
        page = data.decode(charset, errors="replace")
        title = _TITLE_RE.search(page[:200_000])
        return html_to_text(page), ctype, " ".join(html.unescape(title.group(1)).split())[:200] if title else ""
    if ctype.startswith("text/") or ctype in ("application/json", "application/xml"):
        return data.decode(charset, errors="replace"), ctype, ""
    suffix = {"application/pdf": ".pdf",
              "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx"}.get(ctype)
    if suffix:
        with tempfile.NamedTemporaryFile(suffix=suffix) as tmp:
            tmp.write(data)
            tmp.flush()
            text = extract_text(Path(tmp.name))
        if text:
            return text, ctype, ""
    raise ToolError(f"{url} returned {ctype}, which can't be read as text")
