"""The connector: gives the app access to folders on the machine it runs on.

    brain connect http://localhost:3000 --code ABCD-EFGH     connect this machine (the code is shown in the app)
    brain connect                                            connect again later, with what was saved
    brain connect --background                               keep it connected without a terminal, from every login on
    brain connect --stop                                     end that again

The app runs somewhere else (a container, a server) and can't see this machine's files. The connector
can: it asks the app for work, does it here with harness/files.py, and sends the result back. The
connection always starts here, so no port is opened on this machine. What the agents may do with a
folder (which project, which approvals) is decided in the app; `--only` limits the folders the app can
reach at all.

Only the standard library is used.
"""

from __future__ import annotations

import json
import os
import platform
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from .autostart import UNPAIRED, AutostartError, disable, enable, status
from .harness.files import FilesError, LocalFiles

VERSION = 1  # of the conversation between connector and app; the app refuses one it doesn't speak


class ConnectError(RuntimeError):
    pass


def config_path() -> Path:
    env = os.environ.get("BRAIN_CONNECTOR_CONFIG")
    if env:
        return Path(env)
    base = Path(os.environ["APPDATA"]) if os.name == "nt" and os.environ.get("APPDATA") else Path.home() / ".config"
    return base / "ai-brain" / "connector.json"


def load_config() -> dict:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_config(config: dict) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(config, indent=1), encoding="utf-8")
    try:
        tmp.chmod(0o600)  # it holds this machine's token
    except OSError:
        pass
    tmp.replace(path)


def post(url: str, path: str, body: dict, token: str | None = None, timeout: float = 60.0) -> dict:
    request = urllib.request.Request(url.rstrip("/") + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail")
        except Exception:
            detail = None
        error = ConnectError(str(detail or f"the app answered {e.code}"))
        error.status = e.code  # type: ignore[attr-defined]
        raise error
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        raise ConnectError(f"can't reach the app at {url}: {getattr(e, 'reason', e)}")


def pair(url: str, code: str, name: str | None = None) -> dict:
    """Trade the one-time code from the app for this machine's own token, and keep it."""
    answer = post(url, "/api/connector/pair", {"code": code, "name": name or platform.node() or "A computer",
                                               "system": platform.system(), "version": VERSION})
    config = {"url": url.rstrip("/"), "id": answer["id"], "name": answer["name"], "token": answer["token"]}
    save_config(config)
    return config


def pair_browser(url: str, name: str | None = None, *, send=post, open_browser=webbrowser.open,
                 stop: threading.Event | None = None, poll_interval: float = 1.5,
                 timeout: float = 600.0, log=None) -> dict:
    """One-click pairing in the browser ('Allow this computer?'): no code to copy or paste."""
    base = url.rstrip("/")
    log = log or (lambda m: print(m, file=sys.stderr, flush=True))
    req = send(base, "/api/connector/request", {"name": name or platform.node() or "A computer",
                                                "system": platform.system(), "version": VERSION})
    rid, secret = req["request_id"], req["secret"]
    approve_url = f"{base}/?pair={rid}"
    log(f"Open {approve_url} in your browser and click Allow to connect this computer.")
    try:
        open_browser(approve_url)
    except Exception:
        pass
    waiter = stop or threading.Event()
    waited = 0.0
    while waited < timeout and not waiter.is_set():
        ans = send(base, "/api/connector/claim", {"request_id": rid, "secret": secret})
        st = ans.get("status")
        if st == "approved":
            config = {"url": base, "id": ans["id"], "name": ans["name"], "token": ans["token"]}
            save_config(config)
            return config
        if st == "denied":
            raise ConnectError("connection request was denied in the app")
        waiter.wait(poll_interval)
        waited += poll_interval
    raise ConnectError("timed out waiting for approval in the browser")


class Connector:
    def __init__(self, url: str, token: str, files: LocalFiles | None = None, send=post, log=None):
        self.url, self.token = url, token
        self.files = files or LocalFiles()
        self.send = send
        self.log = log or (lambda message: print(message, file=sys.stderr, flush=True))
        self.stop = threading.Event()
        self._cancels: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def _do(self, job: dict) -> None:
        jid = job["id"]
        cancel = threading.Event()
        with self._lock:
            self._cancels[jid] = cancel

        def send_output(chunk: str) -> None:
            try:
                self.send(self.url, "/api/connector/output", {"id": jid, "chunk": chunk}, self.token, timeout=15.0)
            except ConnectError:
                pass  # streaming chunks are best-effort; the full result still goes back at the end

        try:
            ok, value = True, self.files.call(
                job["op"], job.get("args") or {},
                on_output=send_output if job["op"] == "run" else None,
                cancel=cancel if job["op"] == "run" else None,
            )
        except FilesError as e:
            ok, value = False, str(e)
        except Exception as e:  # one bad operation must not end the connection
            ok, value = False, f"{type(e).__name__}: {e}"
        finally:
            with self._lock:
                self._cancels.pop(jid, None)
        try:
            self.send(self.url, "/api/connector/result", {"id": jid, "ok": ok, "value": value}, self.token)
        except ConnectError as e:
            self.log(f"could not send a result back: {e}")

    def step(self, wait: float | None = None) -> int:
        """Ask the app for work once and start on it. Returns how many operations it handed over."""
        body = {"version": VERSION, "machine": self.files.call("machine")}
        if wait is not None:
            body["wait"] = wait
        jobs = self.send(self.url, "/api/connector/poll", body, self.token, timeout=35.0).get("jobs") or []
        dispatched = 0
        for job in jobs:
            if job.get("op") == "_cancel":
                target = str((job.get("args") or {}).get("job_id") or "")
                with self._lock:
                    ev = self._cancels.get(target)
                if ev is not None:
                    ev.set()
                continue
            dispatched += 1
            threading.Thread(target=self._do, args=(job,), daemon=True, name=f"job-{job.get('id')}").start()
        return dispatched

    def run(self) -> int:
        """Stay connected until stopped. Returns the exit code."""
        delay, connected = 0.5, False
        while not self.stop.is_set():
            try:
                # First poll after start/reconnect returns immediately so the app sees us online at once.
                self.step(wait=0.0 if not connected else None)
                if not connected:
                    self.log(f"connected to {self.url}")
                connected, delay = True, 0.5
            except ConnectError as e:
                if getattr(e, "status", None) in (401, 403):
                    self.log("this machine is no longer paired with the app. Connect it again with a new code:\n"
                             f"  brain connect {self.url} --code <code from the app>")
                    return UNPAIRED  # a background connector is not started again after this
                if getattr(e, "status", None) == 426:
                    self.log(f"{e}")
                    return UNPAIRED
                if connected or delay == 0.5:
                    self.log(f"{e}; trying again")
                connected = False
                self.stop.wait(delay)
                delay = min(delay * 2, 5.0)
        return 0


def main(url: str | None, code: str | None, name: str | None, only: list[Path], forget: bool = False,
         background: bool = False, stop: bool = False) -> int:
    if stop or forget:
        was_on = disable()
        if stop:
            print("the background connector is stopped and no longer starts at login" if was_on
                  else "no background connector was set up")
            return 0
    if forget:
        try:
            config_path().unlink()
            print("forgot this machine's connection")
        except OSError:
            print("nothing to forget")
        return 0
    config = load_config()
    try:
        if code:
            if not url:
                print("error: give the app's address with the code: brain connect <address> --code <code>",
                      file=sys.stderr)
                return 1
            config = pair(url, code, name)
            print(f"paired as \"{config['name']}\"", file=sys.stderr)
        elif not config.get("token") or (url and url.rstrip("/") != config.get("url")):
            print("error: this machine isn't connected to that app yet. In the app: Manage projects, "
                  "Connect a computer, then run the command it shows.", file=sys.stderr)
            return 1
    except ConnectError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    for folder in only:
        if not folder.expanduser().is_dir():
            print(f"error: --only {folder}: not a folder", file=sys.stderr)
            return 1
    if only or code:  # what is shared is remembered, so a later start (also the background one) shares the same
        config["only"] = [str(folder.expanduser().resolve()) for folder in only]
        save_config(config)
    shared = [Path(folder) for folder in config.get("only") or []]
    sharing = ", ".join(map(str, shared)) if shared else "every folder you can open"
    if not config["url"].startswith("https://") and "//localhost" not in config["url"] \
            and "//127.0.0.1" not in config["url"]:
        print("warning: the connection to the app is not encrypted (http to another machine)", file=sys.stderr)
    if background:
        try:
            hint = enable()
        except AutostartError as e:
            print(f"can't keep it running in the background: {e}\nStaying connected in this terminal instead.",
                  file=sys.stderr)
        else:
            print(f"connected in the background, sharing {sharing} with the app. It starts again at every login "
                  f"({hint}). End it with: brain connect --stop", file=sys.stderr)
            return 0
    elif status() == "active":
        print("the background connector is already running for this machine (end it with: brain connect --stop)",
              file=sys.stderr)
        return 0
    connector = Connector(config["url"], config["token"], LocalFiles(shared))
    print(f"sharing {sharing} with the app. Press Ctrl+C to stop.", file=sys.stderr)
    try:
        return connector.run()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":  # how the background connector is started: python -m aibrain.connector
    sys.exit(Connector(c["url"], c["token"], LocalFiles([Path(f) for f in c.get("only") or []])).run()
             if (c := load_config()).get("token") else UNPAIRED)
