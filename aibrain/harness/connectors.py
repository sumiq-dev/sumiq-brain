"""Connectors: the user's machines, as the app sees them.

A connector is `brain connect` running on a machine (see ../connector.py). It gives agents that
machine's folders, by its own paths, with whatever is plugged into it. Nothing is mounted: the
connector keeps a connection open to the app, takes one operation at a time from it (read this file,
run this command), does it and sends the result back. The connection always starts at the connector,
so the machine opens no port.

Pairing: the app shows a one-time code; the connector trades it for a token of its own and keeps that.
The app stores only a hash of the token (<config dir>/connectors.json).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import queue
import secrets
import threading
import time
import uuid
from pathlib import Path

from .files import FilesError

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I
CODE_TTL = 10 * 60.0
REQUEST_TTL = 10 * 60.0
MAX_PENDING_REQUESTS = 10
MAX_WRONG_CODES = 10
POLL_SECONDS = 25.0      # how long a connector's request for work is held open
ONLINE_WITHIN = 40.0     # a connector that asked for work this recently is connected
CALL_TIMEOUT = 30.0


class ConnectorError(ValueError):
    pass


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class _Job:
    def __init__(self, op: str, args: dict, on_output=None):
        self.id = uuid.uuid4().hex[:12]
        self.op, self.args = op, args
        self.on_output = on_output
        self.done = threading.Event()
        self.ok, self.value = False, None


class Connectors:
    def __init__(self, file: Path):
        self.file = file
        self._lock = threading.RLock()
        self._codes: dict[str, float] = {}           # pairing code -> when it expires
        self._requests: dict[str, dict] = {}         # one-click browser pairing requests
        self._wrong = 0
        self._queues: dict[str, queue.Queue] = {}    # connector id -> jobs waiting for it
        self._jobs: dict[str, _Job] = {}             # job id -> job handed out, result pending
        self._seen: dict[str, float] = {}            # connector id -> when it last asked for work
        self._machine: dict[str, dict] = {}          # connector id -> what it said about itself

    # ---------------------------------------------------------------- registry

    def _read(self) -> dict:
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_name(self.file.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.file)

    def list(self) -> list[dict]:
        with self._lock:
            return [{"id": cid, "name": c.get("name") or cid, "system": c.get("system") or "",
                     "paired": c.get("paired"), "online": self.online(cid)}
                    for cid, c in sorted(self._read().items(), key=lambda kv: str(kv[1].get("name")).lower())]

    def name(self, cid: str) -> str:
        return str((self._read().get(cid) or {}).get("name") or cid)

    def known(self, cid: str) -> bool:
        return cid in self._read()

    def remove(self, cid: str) -> None:
        """Forget a machine: its token stops working at once."""
        with self._lock:
            data = self._read()
            if cid not in data:
                raise KeyError(f"unknown machine '{cid}'")
            del data[cid]
            self._write(data)
            self._seen.pop(cid, None)
            self._queues.pop(cid, None)

    # ----------------------------------------------------------------- pairing

    def new_code(self) -> dict:
        """A one-time code for connecting a machine, valid for ten minutes."""
        raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
        code = f"{raw[:4]}-{raw[4:]}"
        with self._lock:
            now = time.monotonic()
            self._codes = {c: t for c, t in self._codes.items() if t > now}
            self._codes[code] = now + CODE_TTL
        return {"code": code, "minutes": int(CODE_TTL // 60)}

    def pair(self, code: str, name: str, system: str = "") -> dict:
        """Trade a pairing code for a connector's own token. The token is returned once, never stored."""
        code = str(code or "").strip().upper()
        with self._lock:
            now = time.monotonic()
            expires = self._codes.pop(code, None)
            if expires is None or expires < now:
                self._wrong += 1
                if self._wrong >= MAX_WRONG_CODES:  # someone is guessing: every open code is withdrawn
                    self._codes.clear()
                    self._wrong = 0
                raise ConnectorError("that code is wrong or has expired: get a new one in the app")
            self._wrong = 0
            cid, token = uuid.uuid4().hex[:10], secrets.token_urlsafe(32)
            data = self._read()
            name = " ".join(str(name or "").split())[:60] or "A computer"
            taken = {str(c.get("name")) for c in data.values()}
            base, n = name, 2
            while name in taken:
                name, n = f"{base} ({n})", n + 1
            data[cid] = {"name": name, "system": str(system or "")[:40], "token": _hash(token),
                         "paired": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
            self._write(data)
        return {"id": cid, "name": name, "token": token}

    def _register_machine(self, name: str, system: str = "") -> dict:
        cid, token = uuid.uuid4().hex[:10], secrets.token_urlsafe(32)
        data = self._read()
        name = " ".join(str(name or "").split())[:60] or "A computer"
        taken = {str(c.get("name")) for c in data.values()}
        base, n = name, 2
        while name in taken:
            name, n = f"{base} ({n})", n + 1
        data[cid] = {"name": name, "system": str(system or "")[:40], "token": _hash(token),
                     "paired": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
        self._write(data)
        return {"id": cid, "name": name, "token": token}

    def _prune_requests(self) -> None:
        now = time.monotonic()
        self._requests = {rid: r for rid, r in self._requests.items() if r["expires"] > now}

    def request_pair(self, name: str, system: str = "") -> dict:
        """Start a one-click browser pairing request ('Allow this computer?')."""
        with self._lock:
            self._prune_requests()
            pending = [r for r in self._requests.values() if r["status"] == "pending"]
            if len(pending) >= MAX_PENDING_REQUESTS:
                raise ConnectorError("too many pending pairing requests; approve or wait for them to expire")
            rid = uuid.uuid4().hex[:12]
            secret = secrets.token_urlsafe(24)
            clean_name = " ".join(str(name or "").split())[:60] or "A computer"
            clean_sys = str(system or "")[:40]
            self._requests[rid] = {
                "id": rid, "secret": _hash(secret), "name": clean_name, "system": clean_sys,
                "status": "pending", "result": None,
                "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                "expires": time.monotonic() + REQUEST_TTL,
            }
        return {"request_id": rid, "secret": secret, "minutes": int(REQUEST_TTL // 60)}

    def pending_requests(self) -> list[dict]:
        """Unexpired one-click pairing requests waiting for the user's decision."""
        with self._lock:
            self._prune_requests()
            return [{"id": r["id"], "name": r["name"], "system": r["system"], "created": r["created"]}
                    for r in self._requests.values() if r["status"] == "pending"]

    def approve_request(self, request_id: str) -> dict:
        """Approve a browser pairing request and mint the machine's token for one-time pickup."""
        with self._lock:
            self._prune_requests()
            req = self._requests.get(request_id)
            if req is None or req["status"] != "pending":
                raise KeyError("that pairing request is no longer pending")
            created = self._register_machine(req["name"], req["system"])
            req["status"] = "approved"
            req["result"] = created
            return {"id": created["id"], "name": created["name"]}

    def deny_request(self, request_id: str) -> None:
        with self._lock:
            self._prune_requests()
            req = self._requests.get(request_id)
            if req is None or req["status"] != "pending":
                raise KeyError("that pairing request is no longer pending")
            req["status"] = "denied"

    def claim_request(self, request_id: str, secret: str) -> dict:
        """Called by the waiting connector: check whether the user approved or denied it."""
        with self._lock:
            self._prune_requests()
            req = self._requests.get(request_id)
            if req is None:
                raise ConnectorError("that pairing request expired or does not exist")
            if not secret or not hmac.compare_digest(req["secret"], _hash(secret)):
                raise ConnectorError("invalid pairing secret")
            if req["status"] == "pending":
                return {"status": "pending"}
            self._requests.pop(request_id, None)
            if req["status"] == "denied":
                return {"status": "denied"}
            return {"status": "approved", **req["result"]}

    def authenticate(self, token: str) -> str | None:
        """The connector this token belongs to."""
        if not token:
            return None
        digest = _hash(token)
        for cid, c in self._read().items():
            if hmac.compare_digest(str(c.get("token") or ""), digest):
                return cid
        return None

    # -------------------------------------------------------------------- work

    def online(self, cid: str) -> bool:
        seen = self._seen.get(cid)
        return seen is not None and time.monotonic() - seen < ONLINE_WITHIN

    def _queue(self, cid: str) -> queue.Queue:
        with self._lock:
            return self._queues.setdefault(cid, queue.Queue())

    def poll(self, cid: str, machine: dict | None = None, wait: float = POLL_SECONDS) -> list[dict]:
        """Called by the connector: the work waiting for it. Held open until there is some."""
        self._seen[cid] = time.monotonic()
        if machine:
            self._machine[cid] = machine
        jobs, q = [], self._queue(cid)
        try:
            jobs.append(q.get(timeout=max(0.0, wait)))
            while True:
                jobs.append(q.get_nowait())
        except queue.Empty:
            pass
        self._seen[cid] = time.monotonic()
        live = [j for j in jobs if not j.done.is_set()]  # not the ones whose caller gave up waiting
        with self._lock:
            for job in live:
                if job.op != "_cancel":
                    self._jobs[job.id] = job
        return [{"id": j.id, "op": j.op, "args": j.args} for j in live]

    def output(self, cid: str, job_id: str, chunk: str) -> None:
        """Called by the connector: a live output chunk from a running command."""
        self._seen[cid] = time.monotonic()
        with self._lock:
            job = self._jobs.get(job_id)
        if job is not None and job.on_output is not None and chunk:
            try:
                job.on_output(chunk)
            except Exception:
                pass

    def result(self, cid: str, job_id: str, ok: bool, value) -> None:
        """Called by the connector: what an operation came to."""
        self._seen[cid] = time.monotonic()
        with self._lock:
            job = self._jobs.pop(job_id, None)
        if job is not None:
            job.ok, job.value = bool(ok), value
            job.done.set()

    def cancel_job(self, cid: str, job_id: str) -> None:
        """Ask a connected machine to stop a running command immediately."""
        self._queue(cid).put(_Job("_cancel", {"job_id": job_id}))

    def call(self, cid: str, op: str, args: dict | None = None, timeout: float = CALL_TIMEOUT,
             on_output=None, cancel: threading.Event | None = None):
        """Have a machine do one operation (see files.LocalFiles) and wait for the result."""
        if not self.known(cid):
            raise FilesError("the computer this folder is on was removed from the app")
        if not self.online(cid):
            raise FilesError(f"{self.name(cid)} is not connected: start `brain connect` on it")
        job = _Job(op, args or {}, on_output=on_output)
        self._queue(cid).put(job)
        deadline = time.monotonic() + timeout
        sent_cancel = False
        while not job.done.wait(0.15):
            if cancel is not None and cancel.is_set() and not sent_cancel:
                sent_cancel = True
                self.cancel_job(cid, job.id)
                deadline = min(deadline, time.monotonic() + 3.0)
            if time.monotonic() >= deadline:
                job.done.set()  # late results are dropped, and a job not yet handed out is skipped
                with self._lock:
                    self._jobs.pop(job.id, None)
                if sent_cancel:
                    return "cancelled"
                raise FilesError(f"{self.name(cid)} did not answer in {int(timeout)}s")
        if not job.ok:
            raise FilesError(str(job.value))
        return job.value

    def machine(self, cid: str) -> dict:
        """What the machine said about itself when it last asked for work (system, shell, home)."""
        return self._machine.get(cid) or {}

    def files(self, cid: str) -> "RemoteFiles":
        return RemoteFiles(self, cid)


class RemoteFiles:
    """files.LocalFiles on another machine: every operation is carried out by its connector."""

    def __init__(self, connectors: Connectors, cid: str):
        self.connectors, self.cid = connectors, cid

    def call(self, op: str, args: dict | None = None, *, on_output=None, cancel: threading.Event | None = None):
        args = args or {}
        # A command may run for as long as it was allowed to; give the answer time to come back.
        timeout = min(int(args.get("timeout") or 120), 900) + 30 if op == "run" else CALL_TIMEOUT
        return self.connectors.call(self.cid, op, args, timeout, on_output=on_output, cancel=cancel)
