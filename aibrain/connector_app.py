"""Standalone entrypoint for the packaged connector binary (Windows, macOS, Linux).

Double-clicking the binary with no arguments handles everything without a terminal:
1. If not paired yet, opens the browser to "Allow this computer?" (one-click pairing).
2. Registers itself to start at login (`aibrain.autostart.enable()`).
3. Stays connected to the app.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from aibrain.autostart import UNPAIRED, AutostartError, disable, enable
from aibrain.connector import VERSION, ConnectError, Connector, config_path, load_config, pair, pair_browser, save_config
from aibrain.harness.files import LocalFiles

DEFAULT_APP_URL = "http://localhost:3000"


def discover_url(explicit: str | None = None) -> str:
    if explicit:
        return explicit.rstrip("/")
    env = os.environ.get("BRAIN_URL")
    if env:
        return env.rstrip("/")
    # Optional sidecar file next to the binary for pre-configured deployments.
    here = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path.cwd()
    sidecar = here / "connector-url.txt"
    if sidecar.is_file():
        text = sidecar.read_text(encoding="utf-8").strip()
        if text:
            return text.rstrip("/")
    return DEFAULT_APP_URL


def run_standalone(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="sumiq-brain-connector",
                                 description="Connect this computer's folders to AI Brain.")
    ap.add_argument("--url", help=f"App address (default {DEFAULT_APP_URL})")
    ap.add_argument("--code", help="Optional one-time pairing code (skips browser prompt)")
    ap.add_argument("--name", help="Name shown in the app")
    ap.add_argument("--only", action="append", default=[], help="Restrict access to this folder (repeatable)")
    ap.add_argument("--no-autostart", action="store_true", help="Do not register to start at login")
    ap.add_argument("--stop", action="store_true", help="Stop background autostart")
    ap.add_argument("--forget", action="store_true", help="Forget saved connection")
    ap.add_argument("--version", action="store_true", help="Print connector protocol version and exit")
    args = ap.parse_args(argv)

    if args.version:
        print(f"sumiq-brain-connector protocol v{VERSION}")
        return 0
    if args.stop or args.forget:
        disable()
        if args.forget:
            try:
                config_path().unlink()
            except OSError:
                pass
        return 0

    config = load_config()
    try:
        if args.code:
            config = pair(discover_url(args.url), args.code, args.name)
        elif not config.get("token"):
            config = pair_browser(discover_url(args.url), args.name)
    except ConnectError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    if args.only:
        only_paths = [str(Path(p).expanduser().resolve()) for p in args.only]
        config["only"] = only_paths
        save_config(config)

    if not args.no_autostart and getattr(sys, "frozen", False):
        try:
            enable()
        except AutostartError as e:
            print(f"note: could not register login autostart ({e}); continuing in foreground.", file=sys.stderr)

    shared = [Path(f) for f in config.get("only") or []]
    conn = Connector(config["url"], config["token"], LocalFiles(shared))
    try:
        return conn.run()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    code = run_standalone()
    sys.exit(code if code != UNPAIRED else UNPAIRED)
