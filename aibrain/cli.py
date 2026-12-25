"""Command line for AI Brain. Defaults come from env vars so the same commands work in Docker."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .scaffold import init_vault
from .settings import TEMPLATE, Settings, SettingsError
from .tools import TOOLS, Context, call
from .vault import Vault, VaultError


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value) if value else None


def _env_roots() -> list[Path]:
    return [Path(p) for p in os.environ.get("BRAIN_IMPORT_ROOTS", "").split(os.pathsep) if p]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="brain", description="AI Brain: a portable, agent-maintained second brain")
    sub = parser.add_subparsers(dest="command", required=True)
    default_vault = _env_path("BRAIN_VAULT")

    def vault_arg(p):
        p.add_argument("vault", type=Path, nargs="?" if default_vault else None, default=default_vault,
                       help="vault folder (default: $BRAIN_VAULT)")

    p = sub.add_parser("init", help="create a new vault")
    p.add_argument("path", type=Path)
    p.add_argument("--name", help="brain name (default: folder name)")
    p.add_argument("--no-git", action="store_true", help="don't create a git repository")

    p = sub.add_parser("serve", help="run the MCP server on stdio (for a local client)")
    vault_arg(p)
    p.add_argument("--actor", help="name recorded for changes (default: derived from the MCP client)")
    p.add_argument("--job", default="", help="what the agent is working on, recorded with each change")
    p.add_argument("--trace", type=Path, help="write every read and search to this file (used by `brain questions`)")
    p.add_argument("--import-root", action="append", type=Path, default=[],
                   help="extra folder add_source may read files from (repeatable)")
    p.add_argument("--block-path", action="append", default=[],
                   help="vault path pattern hidden from this client (privacy.local_only_paths, repeatable)")
    p.add_argument("--tools", help="comma-separated subset of tools to expose (default: all)")

    p = sub.add_parser("serve-http", help="run the MCP server over HTTP (for remote clients and Docker)")
    vault_arg(p)
    p.add_argument("--host", default=os.environ.get("BRAIN_HOST", "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(os.environ.get("BRAIN_PORT", "8765")))
    p.add_argument("--import-root", action="append", type=Path, default=[])
    p.add_argument("--watch", action="store_true", default=os.environ.get("BRAIN_WATCH", "").lower() in ("1", "true", "yes"),
                   help="also run the librarian on the inbox (default: $BRAIN_WATCH)")
    p.add_argument("--interval", type=float, default=float(os.environ.get("BRAIN_WATCH_INTERVAL", "10")))
    p.add_argument("--config", type=Path, help="settings file (default: $BRAIN_CONFIG)")
    p.add_argument("--harness", action="store_true", default=os.environ.get("BRAIN_HARNESS", "").lower() in ("1", "true", "yes"),
                   help="also serve the harness API and web UI (default: $BRAIN_HARNESS)")
    p.add_argument("--harness-host", default=os.environ.get("BRAIN_HARNESS_HOST", "127.0.0.1"))
    p.add_argument("--harness-port", type=int, default=int(os.environ.get("BRAIN_HARNESS_PORT", "8780")))

    for name, role, desc in (("ask", "navigator", "answer a question from the brain (read-only agent)"),
                             ("run", "worker", "give an agent a task that may change the brain")):
        p = sub.add_parser(name, help=desc)
        p.add_argument("prompt")
        p.add_argument("--vault", type=Path, default=default_vault, required=default_vault is None)
        p.add_argument("--config", type=Path, help="settings file (default: $BRAIN_CONFIG)")
        p.add_argument("--provider", help="override the configured provider")
        p.add_argument("--model", help="override the configured model")
        p.add_argument("--import-root", action="append", type=Path, default=[])
        if name == "ask":
            p.add_argument("--fanout", action="store_true",
                           help="search multiple top-level/project branches in parallel and merge findings")
            p.add_argument("--branch", action="append", default=[],
                           help="branch folder for --fanout (repeatable; default: auto-select)")
        p.set_defaults(role=role)

    for name, desc in (("ingest", "file everything waiting in the inbox, then stop"),
                       ("watch", "keep filing new inbox files as they arrive")):
        p = sub.add_parser(name, help=desc)
        p.add_argument("--vault", type=Path, default=default_vault, required=default_vault is None)
        p.add_argument("--config", type=Path, help="settings file (default: $BRAIN_CONFIG)")
        p.add_argument("--provider", help="override the configured provider")
        p.add_argument("--model", help="override the configured model")
        p.add_argument("--import-root", action="append", type=Path, default=[])
        if name == "watch":
            p.add_argument("--interval", type=float, default=float(os.environ.get("BRAIN_WATCH_INTERVAL", "10")))

    p = sub.add_parser("garden", help="tidy the vault once: refresh indexes, fix what the check finds")
    p.add_argument("--vault", type=Path, default=default_vault, required=default_vault is None)
    p.add_argument("--config", type=Path, help="settings file (default: $BRAIN_CONFIG)")
    p.add_argument("--provider", help="override the configured provider")
    p.add_argument("--model", help="override the configured model")
    p.add_argument("--dry-run", action="store_true", help="only say what a run would do")
    p.add_argument("--merge", action="store_true",
                   help="also consolidate tiny folders, merge duplicates, and check contradictions")

    p = sub.add_parser("import", help="bulk-import a folder of files with cost estimates and resume")
    p.add_argument("source", type=Path, nargs="?", help="folder of files to import")
    p.add_argument("--vault", type=Path, default=default_vault, required=default_vault is None)
    p.add_argument("--config", type=Path, help="settings file (default: $BRAIN_CONFIG)")
    p.add_argument("--provider", help="override the configured provider")
    p.add_argument("--model", help="override the configured model")
    p.add_argument("--estimate", action="store_true", help="only scan and estimate tokens and USD cost")
    p.add_argument("--resume", metavar="BATCH_ID", help="resume a previous bulk-import batch")
    p.add_argument("--list", action="store_true", help="list previous bulk-import batches")
    p.add_argument("--extract-only", action="store_true", help="only copy and extract text without calling an LLM")
    p.add_argument("--limit", type=int, help="maximum files to process in this invocation")
    p.add_argument("--max-cost", type=float, help="stop once estimated USD spend reaches this limit")
    p.add_argument("--json", action="store_true", help="print results as JSON")

    p = sub.add_parser("connect", help="give the app access to folders on this machine (the connector)")
    p.add_argument("url", nargs="?", help="the app's address, e.g. http://localhost:3000")
    p.add_argument("--code", help="the one-time code the app shows under Manage projects, Connect a computer")
    p.add_argument("--name", help="what the app calls this machine (default: its host name)")
    p.add_argument("--only", action="append", type=Path, default=[],
                   help="share only this folder with the app (repeatable); default: every folder you can open")
    p.add_argument("--background", action="store_true",
                   help="keep it connected without a terminal: started now and at every login")
    p.add_argument("--stop", action="store_true", help="stop the background connector, also at login")
    p.add_argument("--forget", action="store_true", help="forget this machine's connection")

    p = sub.add_parser("questions", help="measure navigation: put your test questions to the navigator and "
                                         "count the reads it takes to reach the right note")
    p.add_argument("--vault", type=Path, default=default_vault, required=default_vault is None)
    p.add_argument("--config", type=Path, help="settings file (default: $BRAIN_CONFIG)")
    p.add_argument("--file", type=Path, help="the questions (default: <vault>/.brain/questions.yaml)")
    p.add_argument("--max-reads", type=int, default=6, help="reads a question may take (default 6)")
    p.add_argument("--provider", help="override the configured provider")
    p.add_argument("--model", help="override the configured model")
    p.add_argument("--json", action="store_true", help="print the report as JSON")
    p.add_argument("--example", action="store_true", help="print an example questions file")

    p = sub.add_parser("misses", help="list the notes agents reached only through search, not by navigating")
    p.add_argument("--vault", type=Path, default=default_vault, required=default_vault is None)
    p.add_argument("--json", action="store_true", help="print the list as JSON")
    p.add_argument("--forget", metavar="NOTE", help="forget the misses of one note (name or path), or 'all'")

    p = sub.add_parser("chat", help="chat with an agent in the terminal (keeps the conversation)")
    p.add_argument("message")
    p.add_argument("--vault", type=Path, default=default_vault, required=default_vault is None)
    p.add_argument("--config", type=Path, help="settings file (default: $BRAIN_CONFIG)")
    p.add_argument("--recipe", default="standard", help="agent recipe for a new conversation")
    p.add_argument("--thread", help="continue this conversation (id)")
    p.add_argument("--yes", action="store_true", help="approve every action without asking (careful)")

    p = sub.add_parser("harness", help="run the harness API for the web UI")
    p.add_argument("--vault", type=Path, default=default_vault, required=default_vault is None)
    p.add_argument("--config", type=Path, help="settings file (default: $BRAIN_CONFIG)")
    p.add_argument("--host", default=os.environ.get("BRAIN_HARNESS_HOST", "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(os.environ.get("BRAIN_HARNESS_PORT", "8780")))

    sub.add_parser("recipe-example", help="print an example agent recipe")

    sub.add_parser("config-template", help="print a starter settings file")

    p = sub.add_parser("check", help="report convention problems")
    vault_arg(p)

    p = sub.add_parser("refresh", help="regenerate all indexes")
    vault_arg(p)

    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            for notice in init_vault(args.path, args.name, git=not args.no_git):
                print(f"note: {notice}", file=sys.stderr)
            print(f"created brain at {args.path.resolve()}")

        elif args.command == "serve":
            from .mcp_server import McpServer
            tools = [t.strip() for t in args.tools.split(",") if t.strip()] if args.tools else None
            unknown = set(tools or []) - set(TOOLS)
            if unknown:
                raise VaultError(f"unknown tool(s): {', '.join(sorted(unknown))}")
            ctx = Context(actor=args.actor or "agent:mcp", job=args.job, import_roots=args.import_root + _env_roots(),
                          blocked_paths=list(args.block_path))
            ctx.trail.trace = args.trace
            McpServer(Vault(args.vault), ctx, actor_fixed=bool(args.actor), tools=tools).serve()

        elif args.command == "serve-http":
            from .http_server import serve_http
            vault, roots = Vault(args.vault), args.import_root + _env_roots()
            if args.watch:
                from .librarian import start_watcher
                try:
                    start_watcher(vault, Settings.load(args.config), args.interval, roots)
                except SettingsError as e:
                    print(f"warning: inbox watcher not started: {e}", file=sys.stderr)
            if not args.harness:
                serve_http(vault, args.host, args.port, os.environ.get("BRAIN_TOKEN") or None, roots)
                return 0
            # One process, one Vault object: the MCP server runs in a thread, the harness in front.
            import threading
            from .harness.cli import runtime_for
            from .harness.server import serve
            runtime = runtime_for(vault, Settings.load(args.config))
            threading.Thread(target=serve_http, daemon=True, name="mcp",
                             args=(vault, args.host, args.port, os.environ.get("BRAIN_TOKEN") or None, roots)).start()
            serve(runtime, args.harness_host, args.harness_port)

        elif args.command in ("ask", "run"):
            from .agents import fanout_ask, run_agent
            from .engines import EngineError
            settings = Settings.load(args.config)
            try:
                if args.command == "ask" and getattr(args, "fanout", False):
                    result = fanout_ask(args.prompt, Vault(args.vault), settings, args.provider, args.model,
                                        branches=args.branch or None)
                else:
                    result = run_agent(args.role, args.prompt, Vault(args.vault), settings, args.provider,
                                       args.model, args.import_root + _env_roots())
            except EngineError as e:
                print(f"error: {e}", file=sys.stderr)
                return 1
            print(result.text)
            usage = ", ".join(f"{k}={v}" for k, v in result.usage.items())
            print(f"\n[{result.status}; turns={result.turns}; tools={len(result.tool_calls)}"
                  + (f"; {usage}" if usage else "") + "]", file=sys.stderr)
            return 0 if result.status == "done" else 1

        elif args.command in ("ingest", "watch"):
            from .librarian import Librarian
            librarian = Librarian(Vault(args.vault), Settings.load(args.config), args.provider, args.model,
                                  args.import_root + _env_roots())
            if args.command == "watch":
                librarian.watch(args.interval)
                return 0
            outcomes = librarian.run_once()
            for o in outcomes:
                print(f"{o.status:<10} {o.file}" + (f" -> [[{o.source}]]" if o.source else ""))
            if not outcomes:
                print("nothing to file")
            return 1 if any(o.status in ("failed", "incomplete") for o in outcomes) else 0

        elif args.command == "connect":
            from .connector import main as connect
            return connect(args.url, args.code, args.name, args.only, args.forget, args.background, args.stop)

        elif args.command == "questions":
            from . import questions
            from .engines import EngineError
            if args.example:
                print(questions.EXAMPLE, end="")
                return 0
            vault = Vault(args.vault)
            try:
                asked = questions.load(vault, args.file)
            except questions.QuestionsError as e:
                print(f"error: {e}", file=sys.stderr)
                return 1
            earlier = questions.previous(vault)

            def progress(n: int, row: dict) -> None:
                if args.json:
                    return
                reads = f"{row['reads']} read{'' if row['reads'] == 1 else 's'}"
                print(f"{n:>3}/{len(asked)}  {questions.OUTCOMES[row['outcome']]} ({reads}): {row['question']}",
                      flush=True)
                if row["outcome"] != "navigated":
                    print(f"        wanted {', '.join(row['notes'])}; opened {', '.join(row['opened']) or 'nothing'}"
                          + (f"; searched {row['searches']}x" if row["searches"] else ""), flush=True)

            try:
                report = questions.run(vault, Settings.load(args.config), asked, args.provider, args.model,
                                       max(1, args.max_reads), progress)
            except EngineError as e:
                print(f"error: {e}", file=sys.stderr)
                return 1
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=1))
            else:
                print(f"\n{report['passed']} of {report['total']} found by navigating in "
                      f"{report['max_reads']} reads or fewer"
                      + (f" (last run: {earlier[-1]['passed']} of {earlier[-1]['total']})" if earlier else ""))
                rest = [f"{n} {questions.OUTCOMES[o]}" for o, n in report["outcomes"].items()
                        if n and o != "navigated"]
                if rest:
                    print("; ".join(rest))
            return 0 if report["passed"] == report["total"] else 1

        elif args.command == "misses":
            from . import misses
            vault = Vault(args.vault)
            if args.forget:
                gone = misses.dismiss(vault, None if args.forget == "all" else vault.resolve(args.forget))
                print(f"forgot {gone} miss(es)")
                return 0
            rows = misses.summary(vault)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=1))
                return 0
            for row in rows:
                times = f"{row['count']}x" + ("" if row["navigated"] == row["count"]
                                              else f" ({row['navigated']} after navigating)")
                print(f"{times:<6} {row['note']}: searched for " + ", ".join(f'"{q}"' for q in row["queries"]))
                if row["tried"]:
                    print(f"       after reading {', '.join(row['tried'])}")
            if not rows:
                print("no misses: nothing was reached only through search")
            return 0

        elif args.command == "garden":
            from .gardener import Gardener
            gardener = Gardener(Vault(args.vault), Settings.load(args.config), args.provider, args.model)
            merge_mode = True if args.merge else None
            if args.dry_run:
                survey = gardener.survey(merge_mode=merge_mode)
                print(f"{survey['stale']} index(es) to refresh, {len(survey['work'])} problem(s) to fix")
                for i in survey["work"]:
                    print(f"  fix   [{i['kind']}] {i['path']}: {i['message']}")
                left, proposals = survey["left"], survey["proposals"]
            else:
                report = gardener.run_once(merge_mode=merge_mode)
                print(f"{report['status']}: {report['fixed']} of {report['found']} problem(s) fixed"
                      + (f" (run {report['run']})" if report["changed"] else ""))
                if report["detail"]:
                    print(report["detail"])
                left, proposals = report["left"], report["proposals"]
            for i in left:
                print(f"  left  [{i['kind']}] {i['path']}: {i['message']}" + (f" ({i['reason']})" if i.get("reason") else ""))
            for p_ in proposals:
                print(f"  look  {p_['message']}: {', '.join(p_['notes'])}")
            return 0 if args.dry_run or report["status"] in ("tidy", "fixed") else 1

        elif args.command == "import":
            from .bulk import BulkImporter, list_batches
            vault = Vault(args.vault)
            if args.list:
                batches = list_batches(vault)
                if args.json:
                    print(json.dumps(batches, ensure_ascii=False, indent=1))
                elif not batches:
                    print("no bulk import batches")
                else:
                    for b in batches:
                        summary = ", ".join(f"{k}={v}" for k, v in sorted(b["counts"].items()))
                        print(f"{b['id']}  {b['total']} files ({summary})  ${b['spent_usd']:.2f}  {b['source_dir']}")
                return 0
            importer = BulkImporter(vault, Settings.load(args.config), args.provider, args.model)
            if args.resume:
                batch_id = args.resume
                state = importer.load(batch_id)
            else:
                if not args.source:
                    print("error: pass a source folder, --resume <batch-id>, or --list", file=sys.stderr)
                    return 1
                state = importer.plan(args.source, save=not args.estimate)
                batch_id = state["id"]
            est = state["estimate"]
            if args.estimate:
                if args.json:
                    print(json.dumps({"id": batch_id, "model": state["model"], **est}, ensure_ascii=False, indent=1))
                else:
                    print(f"{est['total_files']} files ({est['to_import']} to import, {est['duplicates']} duplicates), "
                          f"~{(est['input_tokens'] + est['output_tokens']) / 1_000_000:.2f}M tokens, "
                          f"~${est['cost_usd']:.2f} with {state['model']}")
                return 0
            if not args.json:
                print(f"batch {batch_id}: {est['to_import']} to import ({est['duplicates']} duplicates), "
                      f"est. ~${est['cost_usd']:.2f} with {state['model']}", flush=True)

            def on_progress(idx: int, total: int, item: dict) -> None:
                if not args.json:
                    src = f" -> [[{item['source']}]]" if item.get("source") else ""
                    print(f"[{idx}/{total}] {item['status']:<10} {item['rel']}{src}", flush=True)

            result = importer.run(batch_id, extract_only=args.extract_only, max_cost_usd=args.max_cost,
                                  limit=args.limit, progress=on_progress)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=1))
            else:
                counts = ", ".join(f"{k}={v}" for k, v in sorted(result["counts"].items()))
                print(f"\nbatch {result['id']}: {counts} (spent ~${result['spent_usd']:.2f})"
                      + (f"; stopped: {result['stopped']}" if result["stopped"] else ""))
                if not result["done"]:
                    print(f"resume with: brain import --resume {result['id']}")
            return 0 if result["done"] or not result["stopped"] else 1

        elif args.command in ("chat", "harness"):
            from .harness.cli import run_chat, runtime_for
            runtime = runtime_for(Vault(args.vault), Settings.load(args.config))
            if args.command == "harness":
                from .harness.server import serve
                serve(runtime, args.host, args.port)
                return 0
            return run_chat(runtime, args.message, args.recipe, args.thread, args.yes)

        elif args.command == "recipe-example":
            from .harness.recipes import EXAMPLE
            print(EXAMPLE, end="")

        elif args.command == "config-template":
            print(TEMPLATE, end="")

        elif args.command == "check":
            issues = Vault(args.vault).check()
            for i in issues:
                print(f"[{i['kind']}] {i['path']}: {i['message']}")
            print(f"{len(issues)} problem(s)" if issues else "no problems found")
            return 1 if issues else 0

        elif args.command == "refresh":
            print(call(Vault(args.vault), "refresh_index", {"all": True}, Context(actor="human:cli")))

    except (VaultError, SettingsError, FileNotFoundError, FileExistsError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
