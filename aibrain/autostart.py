"""Keep the connector running without a terminal: started at login, restarted if it stops.

Each system has its own way to run a program for a user in the background, and this uses it as it is:
a systemd user service on Linux, a LaunchAgent on macOS, an entry in the Startup folder on Windows.
Only the Linux way has been run for real so far.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

NAME = "ai-brain-connector"
UNPAIRED = 3  # the connector's exit code when the app no longer knows it: don't start it again


class AutostartError(RuntimeError):
    pass


def _command() -> list[str]:
    """How to start the connector with what was saved: the standalone binary when frozen, else this Python."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "aibrain.connector"]


def _run(*cmd: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise AutostartError(f"{cmd[0]} could not be run: {e}")


def _env() -> dict[str, str]:
    """Settings the connector was started with that the background one needs too."""
    return {k: os.environ[k] for k in ("BRAIN_CONNECTOR_CONFIG",) if os.environ.get(k)}


# ------------------------------------------------------------------------- Linux

def _unit(name: str) -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "systemd" / "user" / f"{name}.service"


def unit_text() -> str:
    quote = lambda s: '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'  # noqa: E731
    env = "".join(f"Environment={quote(f'{k}={v}')}\n" for k, v in _env().items())
    return ("[Unit]\nDescription=AI Brain connector: gives the app access to folders on this computer\n"
            "After=network-online.target\n\n[Service]\n"
            f"ExecStart={' '.join(quote(part) for part in _command())}\n{env}"
            f"Restart=always\nRestartSec=5\nRestartPreventExitStatus={UNPAIRED}\n\n"
            "[Install]\nWantedBy=default.target\n")


def _linux_on(name: str) -> str:
    if not shutil.which("systemctl"):
        raise AutostartError("this system has no systemd, so the connector can't be kept running by it")
    unit = _unit(name)
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text(unit_text(), encoding="utf-8")
    for args in (("daemon-reload",), ("enable", "--now", unit.name), ("restart", unit.name)):
        done = _run("systemctl", "--user", *args)
        if done.returncode != 0:
            raise AutostartError(f"systemctl --user {' '.join(args)} failed: {done.stderr.strip() or done.stdout.strip()}")
    return f"journalctl --user -u {name} shows what it says"


def _linux_off(name: str) -> bool:
    unit = _unit(name)
    if not unit.exists():
        return False
    _run("systemctl", "--user", "disable", "--now", unit.name)
    unit.unlink()
    _run("systemctl", "--user", "daemon-reload")
    return True


def _linux_status(name: str) -> str | None:
    if not _unit(name).exists():
        return None
    return _run("systemctl", "--user", "is-active", f"{name}.service").stdout.strip() or "unknown"


# ------------------------------------------------------------------------- macOS

def _plist(name: str) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"dev.sumiq.{name}.plist"


def plist_text(name: str) -> str:
    from xml.sax.saxutils import escape
    args = "".join(f"<string>{escape(part)}</string>" for part in _command())
    env = "".join(f"<key>{escape(k)}</key><string>{escape(v)}</string>" for k, v in _env().items())
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict>'
            f"<key>Label</key><string>dev.sumiq.{escape(name)}</string>"
            f"<key>ProgramArguments</key><array>{args}</array>"
            + (f"<key>EnvironmentVariables</key><dict>{env}</dict>" if env else "")
            + "<key>RunAtLoad</key><true/>"
            "<key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>"
            "</dict></plist>\n")


def _mac_on(name: str) -> str:
    plist = _plist(name)
    plist.parent.mkdir(parents=True, exist_ok=True)
    _run("launchctl", "unload", str(plist))
    plist.write_text(plist_text(name), encoding="utf-8")
    done = _run("launchctl", "load", "-w", str(plist))
    if done.returncode != 0:
        raise AutostartError(f"launchctl could not load it: {done.stderr.strip()}")
    return "Console.app shows what it says"


def _mac_off(name: str) -> bool:
    plist = _plist(name)
    if not plist.exists():
        return False
    _run("launchctl", "unload", "-w", str(plist))
    plist.unlink()
    return True


# ----------------------------------------------------------------------- Windows

def _startup(name: str) -> Path:
    return (Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
            / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / f"{name}.vbs")


def _windows_on(name: str) -> str:
    # A script the Startup folder runs at sign-in; it starts the connector without a window.
    command = " ".join(f'""{part}""' for part in _command())
    script = _startup(name)
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(f'CreateObject("WScript.Shell").Run "{command}", 0, False\r\n', encoding="utf-8")
    subprocess.Popen(_command(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), close_fds=True)
    return "it starts with every sign-in from now on"


def _windows_off(name: str) -> bool:
    script = _startup(name)
    if not script.exists():
        return False
    script.unlink()
    return True


# ------------------------------------------------------------------------ public

def enable(name: str = NAME) -> str:
    """Start the connector in the background now and at every login. Returns a hint on its messages."""
    system = platform.system()
    if system == "Linux":
        return _linux_on(name)
    if system == "Darwin":
        return _mac_on(name)
    if system == "Windows":
        return _windows_on(name)
    raise AutostartError(f"keeping it running in the background isn't supported on {system or 'this system'} yet")


def disable(name: str = NAME) -> bool:
    """Stop the background connector and don't start it at login any more. False: there was none."""
    system = platform.system()
    if system == "Linux":
        return _linux_off(name)
    if system == "Darwin":
        return _mac_off(name)
    if system == "Windows":
        return _windows_off(name)
    return False


def status(name: str = NAME) -> str | None:
    """None: not set up. Else what the system says about it ("active", ...), or "set up"."""
    system = platform.system()
    if system == "Linux":
        return _linux_status(name)
    if system == "Darwin":
        return "set up" if _plist(name).exists() else None
    if system == "Windows":
        return "set up" if _startup(name).exists() else None
    return None
