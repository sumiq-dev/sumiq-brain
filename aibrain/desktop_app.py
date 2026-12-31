"""All-in-one standalone entrypoint for sumiq-brain (Windows, macOS, Linux).

Double-clicking the packaged binary (or running `sumiq-brain` with no arguments) starts the complete
platform locally with zero Docker or terminal setup:
  - Plain-markdown vault in ~/sumiq-brain/vault (auto-initialized on first run; readable in any editor)
  - MCP HTTP server on http://127.0.0.1:8765/mcp (Bearer token auto-generated in config/mcp_token.txt)
  - Librarian inbox watcher (files documents dropped into vault/inbox/)
  - Chat + Brain Web UI on http://127.0.0.1:3000 (bundled static export, opens in your browser)
  - Direct local folder access in Projects (no separate connector needed on this machine)

The same binary also supports every CLI subcommand, including:
  - `sumiq-brain serve [vault]`       stdio MCP server (for Codex / local MCP clients)
  - `sumiq-brain connect [args...]`   standalone connector mode (to link a second computer)
  - `sumiq-brain ask|run|garden|...`  full `brain` CLI
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from aibrain import __version__
from aibrain.config import CONFIG_FILE
from aibrain.scaffold import init_vault
from aibrain.settings import TEMPLATE, Settings, SettingsError
from aibrain.vault import Vault

CLI_SUBCOMMANDS = frozenset({
    "init", "serve", "serve-http", "ask", "run", "ingest", "watch", "garden",
    "import", "questions", "misses", "chat", "harness", "recipe-example",
    "config-template", "check", "refresh",
})

DEFAULT_UI_PORT = 3000
DEFAULT_MCP_PORT = 8765


def default_data_dir() -> Path:
    env = os.environ.get("BRAIN_DATA_DIR")
    return Path(env).expanduser() if env else Path.home() / "sumiq-brain"


def ensure_token(token_file: Path) -> str:
    env_tok = os.environ.get("BRAIN_TOKEN", "").strip()
    if env_tok:
        return env_tok
    if token_file.is_file():
        saved = token_file.read_text(encoding="utf-8").strip()
        if saved:
            return saved
    token_file.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(32)
    token_file.write_text(token + "\n", encoding="utf-8")
    if os.name != "nt":
        try:
            token_file.chmod(0o600)
        except OSError:
            pass
    return token


def prepare_workspace(data_dir: Path, brain_name: str = "brain") -> dict[str, Path | str | bool]:
    """Create the local sumiq-brain folder layout on first launch without touching existing data."""
    root = data_dir.expanduser().resolve()
    vault_dir = root / "vault"
    config_dir = root / "config"
    config_file = config_dir / "config.yaml"
    recipes_dir = config_dir / "recipes"
    workspaces_dir = root / "workspaces"
    harness_dir = root / "harness"
    token_file = config_dir / "mcp_token.txt"

    for folder in (root, config_dir, recipes_dir, workspaces_dir, harness_dir):
        folder.mkdir(parents=True, exist_ok=True)

    first_run = False
    if not (vault_dir / CONFIG_FILE).is_file():
        vault_dir.mkdir(parents=True, exist_ok=True)
        if not any(p for p in vault_dir.iterdir() if p.name != ".git"):
            init_vault(vault_dir, name=brain_name)
            first_run = True

    if not config_file.is_file():
        config_file.write_text(TEMPLATE, encoding="utf-8")

    token = ensure_token(token_file)
    return {
        "root": root,
        "vault": vault_dir,
        "config": config_file,
        "recipes": recipes_dir,
        "workspaces": workspaces_dir,
        "harness": harness_dir,
        "token_file": token_file,
        "token": token,
        "first_run": first_run,
    }


def _open_when_ready(health_url: str, ui_url: str, open_fn=webbrowser.open, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.5) as resp:
                if resp.status == 200:
                    open_fn(ui_url)
                    return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.25)


def run_desktop(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)

    # Allow the single all-in-one binary to double as a standalone connector or full `brain` CLI.
    if args_list:
        first = args_list[0]
        if first == "connect":
            from aibrain.connector_app import run_standalone
            return run_standalone(args_list[1:])
        if first in CLI_SUBCOMMANDS:
            from aibrain.cli import main as cli_main
            return cli_main(args_list)

    ap = argparse.ArgumentParser(
        prog="sumiq-brain",
        description="sumiq-brain: portable second brain, MCP hub, and web UI (all-in-one).",
    )
    ap.add_argument("--data-dir", type=Path, default=default_data_dir(),
                    help="folder for vault, config, and chat history (default: ~/sumiq-brain)")
    ap.add_argument("--name", default=os.environ.get("BRAIN_NAME", "brain"),
                    help="brain name used on first-run vault init (default: brain)")
    ap.add_argument("--host", default=os.environ.get("BRAIN_HARNESS_HOST", "127.0.0.1"),
                    help="host interface for the web UI and MCP server (default: 127.0.0.1)")
    ap.add_argument("--port", type=int, default=int(os.environ.get("HARNESS_PORT", str(DEFAULT_UI_PORT))),
                    help=f"web UI port (default: {DEFAULT_UI_PORT})")
    ap.add_argument("--mcp-port", type=int, default=int(os.environ.get("BRAIN_PORT", str(DEFAULT_MCP_PORT))),
                    help=f"MCP HTTP port (default: {DEFAULT_MCP_PORT})")
    ap.add_argument("--no-browser", action="store_true", help="do not open the web UI in a browser automatically")
    ap.add_argument("--no-watch", action="store_true", help="do not start the background inbox watcher")
    ap.add_argument("--require-token", action="store_true",
                    help="also require BRAIN_TOKEN to sign in to the local web UI on 127.0.0.1")
    ap.add_argument("--version", action="store_true", help="print version and exit")
    args = ap.parse_args(args_list)

    if args.version:
        print(f"sumiq-brain v{__version__}")
        return 0

    ws = prepare_workspace(args.data_dir, brain_name=args.name)
    vault_path = Path(ws["vault"])
    config_path = Path(ws["config"])
    token = str(ws["token"])
    token_file = Path(ws["token_file"])
    first_run = bool(ws["first_run"])

    os.environ.setdefault("BRAIN_VAULT", str(vault_path))
    os.environ.setdefault("BRAIN_CONFIG", str(config_path))
    os.environ.setdefault("BRAIN_RECIPES", str(ws["recipes"]))
    os.environ.setdefault("BRAIN_WORKSPACES", str(ws["workspaces"]))
    os.environ.setdefault("BRAIN_HARNESS_DIR", str(ws["harness"]))
    os.environ.setdefault("BRAIN_TOKEN", token)
    os.environ.setdefault("BRAIN_PROJECT_ROOTS", str(Path.home()))

    is_loopback = args.host in ("127.0.0.1", "localhost", "::1")
    if is_loopback and not args.require_token and not os.environ.get("BRAIN_HARNESS_TOKEN"):
        os.environ["BRAIN_HARNESS_NO_AUTH"] = "1"
    else:
        os.environ.pop("BRAIN_HARNESS_NO_AUTH", None)

    vault = Vault(vault_path)
    settings = Settings.load(config_path)

    if not args.no_watch:
        from aibrain.librarian import start_watcher
        try:
            start_watcher(vault, settings, interval=float(os.environ.get("BRAIN_WATCH_INTERVAL", "10")),
                          import_roots=[Path.home()])
        except SettingsError as e:
            print(f"note: inbox watcher paused until a model provider is configured ({e})", file=sys.stderr)

    from aibrain.harness.cli import runtime_for
    from aibrain.harness.server import serve
    from aibrain.http_server import serve_http

    runtime = runtime_for(vault, settings)
    threading.Thread(
        target=serve_http,
        daemon=True,
        name="mcp",
        args=(vault, args.host, args.mcp_port, token, [Path.home()]),
    ).start()

    browser_host = "127.0.0.1" if args.host in ("0.0.0.0", "::", "") else args.host
    ui_base = f"http://{browser_host}:{args.port}"
    ui_open_url = f"{ui_base}/?tour=1" if first_run else f"{ui_base}/"
    mcp_url = f"http://{browser_host}:{args.mcp_port}/mcp"

    print(f"sumiq-brain v{__version__}", flush=True)
    print(f"  Web UI:  {ui_base}", flush=True)
    print(f"  MCP:     {mcp_url}  (token in {token_file})", flush=True)
    print(f"  Vault:   {vault_path}  (plain markdown — open in any editor anytime)", flush=True)
    print("", flush=True)
    print("  Connect Claude Code:", flush=True)
    print(f'    claude mcp add --transport http sumiq-brain {mcp_url} --header "Authorization: Bearer {token}"',
          flush=True)
    print("", flush=True)
    print("Press Ctrl+C (or close this window) to stop sumiq-brain.", flush=True)

    if not args.no_browser:
        threading.Thread(
            target=_open_when_ready,
            args=(f"{ui_base}/api/health", ui_open_url),
            daemon=True,
            name="open-browser",
        ).start()

    try:
        serve(runtime, args.host, args.port)
    except KeyboardInterrupt:
        return 0
    return 0


def main() -> int:
    return run_desktop()


if __name__ == "__main__":
    sys.exit(main())
