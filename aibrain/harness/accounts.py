"""Sign in to the subscription CLIs (Claude Code, Codex, Antigravity) and to GitHub from the web UI.

The CLIs run their own, unmodified sign-in flows; this module only starts them and shows the user
what they print. Codex uses device sign-in (open OpenAI's page, enter a code there); nothing passes
through this app. Claude and Antigravity show the vendor's sign-in page, and the code displayed
afterwards is handed straight to the waiting CLI's input. It is never stored or logged. The CLIs
keep their credentials in their own config folders, as they always do.

GitHub is what lets agents pull and push in a project. The GitHub CLI (`gh`) runs its device sign-in:
the user enters a one-time code on github.com. Afterwards git is set up to use that sign-in for
github.com, also for repositories that were cloned over SSH, and commits get the account's name.
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
URL_RE = re.compile(r"https://\S+")
DEVICE_CODE_RE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4,6}\b")
LOGIN_TIMEOUT = 15 * 60
STATUS_TTL = 20.0

ACCOUNTS = {
    "claude": {"label": "Claude subscription", "binary": "claude", "provider_kind": "claude_code"},
    "codex": {"label": "ChatGPT subscription", "binary": "codex", "provider_kind": "codex"},
    "antigravity": {"label": "Antigravity subscription", "binary": "agy", "provider_kind": "antigravity"},
    "github": {"label": "GitHub", "binary": "gh", "provider_kind": None},
}
GITHUB_ACCOUNT_RE = re.compile(r"Logged in to github\.com (?:account|as) (\S+)")
# Remotes written for SSH (git@github.com:owner/repo) are fetched and pushed over https with the
# sign-in instead: the container has no SSH keys, and should not have them.
GITHUB_SSH_FORMS = ("git@github.com:", "ssh://git@github.com/")


class AccountError(ValueError):
    pass


def _stop(proc: subprocess.Popen) -> None:
    """Stop a sign-in and any helper processes it started (the codex launcher runs a native binary)."""
    try:
        if os.name != "nt":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except OSError:
        return
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            if os.name != "nt":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            pass


@dataclass
class Login:
    id: str
    kind: str
    status: str = "starting"      # starting | waiting | verifying | done | failed | cancelled
    url: str | None = None        # the vendor's sign-in page
    user_code: str | None = None  # Codex / GitHub: code to enter on the vendor's page
    needs_code: bool = False      # Claude / Antigravity: paste the vendor's code back here
    message: str = ""
    started: float = field(default_factory=time.monotonic)
    proc: subprocess.Popen | None = None
    output: list[str] = field(default_factory=list)

    def public(self) -> dict:
        return {"id": self.id, "kind": self.kind, "status": self.status, "url": self.url,
                "user_code": self.user_code, "needs_code": self.needs_code, "message": self.message}


class Accounts:
    def __init__(self, commands: dict[str, str] | None = None):
        self.commands = commands or {}  # kind -> CLI path override (from provider settings)
        self.logins: dict[str, Login] = {}
        self._status: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    def cli(self, kind: str) -> str | None:
        if kind not in ACCOUNTS:
            raise AccountError(f"unknown account '{kind}'")
        return self.commands.get(kind) or shutil.which(ACCOUNTS[kind]["binary"])

    # ----------------------------------------------------------------- status

    def status(self, kind: str, fresh: bool = False) -> dict:
        """Signed in or not (cached briefly: it runs the CLI)."""
        cli = self.cli(kind)  # also rejects unknown account names
        with self._lock:
            hit = self._status.get(kind)
        if hit and not fresh and time.monotonic() - hit[0] < STATUS_TTL:
            return hit[1]
        info = {"kind": kind, "label": ACCOUNTS[kind]["label"], "installed": False, "signed_in": False,
                "detail": None}
        if cli:
            info["installed"] = True
            try:
                if kind == "github":
                    token = subprocess.run([cli, "auth", "token", "--hostname", "github.com"],
                                           capture_output=True, text=True, timeout=20)
                    info["signed_in"] = token.returncode == 0 and bool(token.stdout.strip())
                    if info["signed_in"]:
                        p = subprocess.run([cli, "auth", "status", "--hostname", "github.com"],
                                           capture_output=True, text=True, timeout=20)
                        account = GITHUB_ACCOUNT_RE.search(ANSI_RE.sub("", p.stdout + p.stderr))
                        info["detail"] = account.group(1) if account else None
                elif kind == "claude":
                    p = subprocess.run([cli, "auth", "status"], capture_output=True, text=True, timeout=20)
                    data = json.loads(p.stdout) if p.stdout.strip().startswith("{") else {}
                    info["signed_in"] = bool(data.get("loggedIn"))
                    if info["signed_in"]:
                        parts = [data.get("email"), data.get("orgName"), data.get("subscriptionType")]
                        info["detail"] = " · ".join(str(x) for x in parts if x)
                elif kind == "antigravity":
                    p = subprocess.run([cli, "login", "--status"], capture_output=True, text=True, timeout=20)
                    text = ANSI_RE.sub("", p.stdout + p.stderr).strip().splitlines()
                    info["signed_in"] = p.returncode == 0
                    if info["signed_in"] and text:
                        info["detail"] = text[-1].removeprefix("Signed in as ").rstrip(".")
                else:
                    p = subprocess.run([cli, "login", "status"], capture_output=True, text=True, timeout=20)
                    text = ANSI_RE.sub("", p.stdout + p.stderr).strip().splitlines()
                    info["signed_in"] = p.returncode == 0
                    info["detail"] = text[-1] if info["signed_in"] and text else None
            except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError) as e:
                info["detail"] = f"couldn't check: {e}"
        with self._lock:
            self._status[kind] = (time.monotonic(), info)
        return info

    def all(self) -> list[dict]:
        return [self.status(k) for k in ACCOUNTS]

    # ------------------------------------------------------------------ login

    def start_login(self, kind: str) -> Login:
        cli = self.cli(kind)
        if not cli:
            raise AccountError(f"the {ACCOUNTS[kind]['binary']} CLI is not installed")
        with self._lock:
            for login in self.logins.values():
                if login.kind == kind and login.status in ("starting", "waiting", "verifying"):
                    return login  # one sign-in per account at a time
            login = Login(uuid.uuid4().hex[:12], kind)
            self.logins[login.id] = login
        cmd = {"claude": [cli, "auth", "login", "--claudeai"], "codex": [cli, "login", "--device-auth"],
               "antigravity": [cli, "login", "--no-browser"],
               # The token is kept in a file in the CLI's config folder: a container has no keyring.
               "github": [cli, "auth", "login", "--hostname", "github.com", "--git-protocol", "https", "--web",
                          "--insecure-storage"]}[kind]
        login.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      text=True, env={**os.environ, "BROWSER": "true", "NO_COLOR": "1"},
                                      start_new_session=(os.name != "nt"))  # own process group on POSIX
        threading.Thread(target=self._follow, args=(login,), daemon=True, name=f"login-{kind}").start()
        threading.Thread(target=self._expire, args=(login,), daemon=True).start()
        return login

    def _follow(self, login: Login) -> None:
        """Read what the CLI prints: find the sign-in link (and Codex's code), then wait for it to finish."""
        proc = login.proc
        assert proc and proc.stdout
        buffer = ""
        chunks: queue.Queue[str | None] = queue.Queue()

        def reader() -> None:
            fd = proc.stdout.fileno()
            try:
                while True:
                    raw = os.read(fd, 4096)
                    if not raw:
                        break
                    chunks.put(raw.decode("utf-8", errors="replace"))
            except OSError:
                pass
            finally:
                chunks.put(None)

        threading.Thread(target=reader, daemon=True).start()

        def flush(text: str) -> None:
            line = ANSI_RE.sub("", text).replace("\r", "").strip()
            if line:
                login.output.append(line)
                self._parse(login, line)

        while True:
            # Prompts and messages don't always end with a newline: treat a pause as the end of a line.
            try:
                data = chunks.get(timeout=0.3)
            except queue.Empty:
                if buffer:
                    flush(buffer)
                    buffer = ""
                if proc.poll() is not None:
                    break
                continue
            if data is None:
                break
            buffer += data
            *lines, buffer = buffer.split("\n")
            for line in lines:
                flush(line)
        if buffer:
            flush(buffer)
        proc.wait()
        if login.status == "cancelled":
            return
        self.status(login.kind, fresh=True)
        signed_in = self._status[login.kind][1]["signed_in"]
        if proc.returncode == 0 and signed_in:
            if login.kind == "github":
                self._setup_git()
            login.status, login.message = "done", "Signed in."
        else:
            login.status = "failed"
            hint = next((line for line in reversed(login.output)
                         if "error" in line.lower() or "invalid" in line.lower() or "failed" in line.lower()), "")
            login.message = hint or "Sign-in didn't complete. Start again if needed."

    @staticmethod
    def _parse(login: Login, line: str) -> None:
        if login.status in ("done", "failed", "cancelled"):
            return  # finished: late output must not reopen it
        url = URL_RE.search(line)
        if url and not login.url:
            login.url = url.group(0).rstrip(".,)")
        if login.kind == "github":  # the code comes first, the page after it
            code = DEVICE_CODE_RE.search(line)
            if code and not login.user_code:
                login.user_code = code.group(0)
            if login.url and login.user_code:
                login.status = "waiting"
        elif login.kind == "codex":
            code = DEVICE_CODE_RE.search(line)
            if code and login.url and not login.user_code:
                login.user_code = code.group(0)
            if login.url and login.user_code:
                login.status = "waiting"
        elif "invalid code" in line.lower():  # the CLI keeps waiting for another try
            login.message = line
            login.status = "waiting"
        elif ("paste code" in line.lower() or "paste the authorization code" in line.lower()
              or (login.url and login.status == "starting")):
            login.needs_code = True
            login.status = "waiting"

    def _expire(self, login: Login) -> None:
        while login.proc and login.proc.poll() is None:
            if time.monotonic() - login.started > LOGIN_TIMEOUT:
                login.status, login.message = "failed", "Sign-in timed out."
                _stop(login.proc)
                return
            time.sleep(2)

    def submit_code(self, login_id: str, code: str) -> Login:
        login = self.get(login_id)
        if login.kind not in ("claude", "antigravity") or not login.needs_code or login.status != "waiting":
            raise AccountError("this sign-in isn't waiting for a code")
        code = code.strip()
        if not code or "\n" in code or len(code) > 2048:
            vendor = "Google" if login.kind == "antigravity" else "Anthropic"
            raise AccountError(f"paste the code exactly as {vendor} shows it")
        assert login.proc and login.proc.stdin
        login.status, login.message = "verifying", ""
        login.proc.stdin.write(code + "\n")  # handed straight to the CLI; never stored
        login.proc.stdin.flush()
        return login

    def cancel(self, login_id: str) -> Login:
        login = self.get(login_id)
        if login.proc and login.proc.poll() is None:
            login.status, login.message = "cancelled", "Sign-in cancelled."
            _stop(login.proc)
        return login

    def get(self, login_id: str) -> Login:
        login = self.logins.get(login_id)
        if login is None:
            raise AccountError("unknown sign-in")
        return login

    def logout(self, kind: str) -> dict:
        cli = self.cli(kind)
        if not cli:
            raise AccountError(f"the {ACCOUNTS[kind]['binary']} CLI is not installed")
        cmd = {"claude": [cli, "auth", "logout"], "codex": [cli, "logout"], "antigravity": [cli, "logout"],
               "github": [cli, "auth", "logout", "--hostname", "github.com"]}[kind]
        subprocess.run(cmd, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        if kind == "github":
            for form in GITHUB_SSH_FORMS:
                self._git("config", "--global", "--unset-all", "url.https://github.com/.insteadOf", f"^{re.escape(form)}$")
        return self.status(kind, fresh=True)

    # ----------------------------------------------------------- git and GitHub

    @staticmethod
    def _git(*args: str) -> str | None:
        try:
            done = subprocess.run(["git", *args], capture_output=True, text=True, timeout=20,
                                  stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    def _setup_git(self) -> None:
        """After a GitHub sign-in: git uses it for github.com, and commits carry the account's name
        (unless a name is set already). Failing here leaves the sign-in itself intact."""
        cli = self.cli("github")
        try:
            subprocess.run([cli, "auth", "setup-git", "--hostname", "github.com"], capture_output=True, text=True,
                           timeout=30, stdin=subprocess.DEVNULL)
            for form in GITHUB_SSH_FORMS:
                if form not in (self._git("config", "--global", "--get-all", "url.https://github.com/.insteadOf") or ""):
                    self._git("config", "--global", "--add", "url.https://github.com/.insteadOf", form)
            if not self._git("config", "--global", "user.email"):
                user = subprocess.run([cli, "api", "user"], capture_output=True, text=True, timeout=30,
                                      stdin=subprocess.DEVNULL)
                data = json.loads(user.stdout) if user.returncode == 0 else {}
                if data.get("login") and data.get("id"):
                    self._git("config", "--global", "user.name", str(data.get("name") or data["login"]))
                    self._git("config", "--global", "user.email",
                              f"{data['id']}+{data['login']}@users.noreply.github.com")
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            pass

    def git_identity(self) -> dict:
        """Who commits are made as, and whether pushing to GitHub is signed in."""
        return {"name": self._git("config", "--global", "user.name"),
                "email": self._git("config", "--global", "user.email"),
                "github": self.status("github")["signed_in"] if self.cli("github") else False}
