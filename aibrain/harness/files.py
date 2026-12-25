"""File and command work on one machine: what agents do to a project's folder.

The same code runs in two places. Inside the app it works on the app's own folders. In the connector
(`brain connect`, see ../connector.py) it works on the machine a user sits at, and the app asks for
each operation over the network (connectors.RemoteFiles). Both are used through `call(op, args)`,
so the toolbox and the projects code don't care where a folder lies.

Only the standard library is used here, so the connector stays small.
"""

from __future__ import annotations

import base64
import difflib
import os
import platform
import re
import shutil
import signal
import string
import subprocess
import threading
import time
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Callable

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache", ".ruff_cache",
             "dist", "build", "out", "target", ".next", ".cache", ".idea", ".vscode", "coverage"}
SECRET_DIRS = {".ssh", ".gnupg", ".aws", ".docker"}
SECRET_FILE_RE = re.compile(r"^(\.env(\..*)?|.*\.pem|.*\.key|id_rsa.*|id_ed25519.*|\.netrc|\.git-credentials)$")
SECRET_ENV_RE = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD)", re.I)
MAX_RESULT_CHARS = 30_000


class FilesError(Exception):
    """A refused or failed operation; the message is meant for the agent or the user."""


def clip(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n\n… [{len(text) - limit} characters omitted] …\n\n{text[-half:]}"


def _git_run(folder: Path, *args: str, timeout: float = 15.0) -> tuple[int, str, str] | None:
    """Run git in `folder` returning (returncode, stdout, stderr)."""
    if args[0] != "init" and not (folder / ".git").exists():
        return None
    try:
        done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=timeout,
                              errors="replace",
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.returncode, done.stdout, done.stderr


def _git_raw(folder: Path, *args: str, timeout: float = 15.0) -> tuple[int, str] | None:
    """Run git in `folder` returning (returncode, raw_stdout) without stripping leading spaces."""
    res = _git_run(folder, *args, timeout=timeout)
    return None if res is None else (res[0], res[1])


def _git(folder: Path, *args: str, timeout: float = 15.0) -> str | None:
    """Output of a git command in `folder`, or None when it isn't a repository (or git fails). A folder
    that merely lies inside some other repository is not one: git would answer for the outer one."""
    res = _git_raw(folder, *args, timeout=timeout)
    return res[1].strip() if res is not None and res[0] == 0 else None


def project_files(folder: Path, limit: int = 20_000) -> list[str]:
    """A project's files, as git knows them (so ignored files stay out), else by walking the folder."""
    listed = _git(folder, "ls-files", "--cached", "--others", "--exclude-standard")
    if listed is not None:
        return [line for line in listed.splitlines() if line][:limit]
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            out.append((Path(dirpath) / name).relative_to(folder).as_posix())
            if len(out) >= limit:
                return out
    return out


def survey(folder: Path, depth: int = 3, max_lines: int = 160) -> str:
    """The shape of a project in a few lines: its top-level files, and its folders down to `depth`
    with the number of files in each. What the mapping agent starts from, at no model cost."""
    files = project_files(folder) if folder.is_dir() else []
    if not files:
        return "(no files yet)"
    counts: Counter[str] = Counter()
    top: list[str] = []
    for f in files:
        parts = PurePosixPath(f).parts
        if len(parts) == 1:
            top.append(f)
        for n in range(1, min(len(parts), depth + 1)):
            counts["/".join(parts[:n])] += 1
    lines = [f"{len(files)} files"]
    lines += [f"  {name}" for name in sorted(top)[:40]]
    if len(top) > 40:
        lines.append(f"  … and {len(top) - 40} more files at the top")
    for path in sorted(counts):
        level = path.count("/")
        lines.append(f"{'  ' * (level + 1)}{PurePosixPath(path).name}/ ({counts[path]} files)")
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"  … {len(lines) - max_lines} more folders (use fs_list to see them)"]
    return "\n".join(lines)


def places() -> list[Path]:
    """Where a person's files usually are on this machine: the home folder, and the drives and volumes
    that are attached right now (a USB stick shows up here while it is plugged in)."""
    found = [Path.home()]
    system = platform.system()
    if system == "Windows":
        found += [Path(f"{letter}:\\") for letter in string.ascii_uppercase if Path(f"{letter}:\\").exists()]
    elif system == "Darwin":
        found += sorted(p for p in Path("/Volumes").glob("*") if p.is_dir())
    else:
        user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
        for base in (Path("/run/media") / user, Path("/media") / user, Path("/media"), Path("/mnt")):
            try:
                found += sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith("."))
            except OSError:
                continue
    seen, out = set(), []
    for place in found:
        if place not in seen and place.is_dir():
            seen.add(place)
            out.append(place)
    return out


class LocalFiles:
    """File and command work on the machine this runs on.

    `only`: folders this instance may touch at all, whatever a caller asks for (the connector's
    `--only`). Every operation names the `roots` it may work in: a project's folder."""

    def __init__(self, only: list[Path] | None = None):
        self.only = [Path(p).expanduser().resolve() for p in only or []]

    def call(self, op: str, args: dict | None = None, *,
             on_output: Callable[[str], None] | None = None,
             cancel: threading.Event | None = None):
        handler = getattr(self, f"op_{op}", None)
        if handler is None:
            raise FilesError(f"unknown operation '{op}'")
        kw = dict(args or {})
        if op == "run":
            kw["_on_output"] = on_output
            kw["_cancel"] = cancel
        try:
            return handler(**kw)
        except TypeError as e:
            raise FilesError(f"bad arguments for '{op}': {e}")
        except OSError as e:
            raise FilesError(f"{e.strerror or e}: {e.filename or ''}".strip(": "))

    # ----------------------------------------------------------------- paths

    def _allowed(self, path: Path) -> bool:
        return not self.only or any(path == o or path.is_relative_to(o) for o in self.only)

    def _folder(self, raw: str) -> Path:
        folder = Path(str(raw)).expanduser().resolve()
        if not self._allowed(folder):
            raise FilesError(f"'{raw}' is outside the folders this machine shares")
        return folder

    def _path(self, roots: list[str], raw: str | None) -> Path:
        bases = [self._folder(r) for r in roots]
        if not bases:
            raise FilesError("no folder to work in")
        p = Path(str(raw or ".")).expanduser()
        if not p.is_absolute():
            p = bases[0] / p
        p = p.resolve()
        if not any(p == r or p.is_relative_to(r) for r in bases):
            raise FilesError(f"'{raw}' is outside the workspace folders: {', '.join(map(str, bases))}")
        if any(part in SECRET_DIRS for part in p.parts) or SECRET_FILE_RE.match(p.name):
            raise FilesError(f"'{raw}' looks like a secret (keys, tokens, .env); agents may not access it")
        return p

    # ------------------------------------------------------------ file tools

    def op_list(self, roots: list[str], path: str = ".", depth: int = 2) -> str:
        base, depth = self._path(roots, path), min(int(depth or 2), 4)
        if not base.is_dir():
            raise FilesError(f"{base} is not a folder")
        out: list[str] = []

        def walk(d: Path, level: int):
            for child in sorted(d.iterdir(), key=lambda c: (c.is_file(), c.name.lower())):
                if len(out) >= 400 or child.name in SKIP_DIRS:
                    continue
                rel = child.relative_to(base).as_posix()
                out.append(f"{rel}/" if child.is_dir() else f"{rel}  ({child.stat().st_size} B)")
                if child.is_dir() and level < depth:
                    walk(child, level + 1)
        walk(base, 1)
        return f"[{base}]\n" + ("\n".join(out) or "(empty)") + ("\n… (truncated)" if len(out) >= 400 else "")

    def op_read_bytes(self, roots: list[str], path: str, max_bytes: int = 25_000_000) -> dict:
        """Read raw bytes of a file inside `roots` (base64-encoded), for filing remote files with add_source."""
        p = self._path(roots, path)
        if not p.is_file():
            raise FilesError(f"{p} is not a file")
        size = p.stat().st_size
        if size > max_bytes:
            raise FilesError(f"{p} is larger than {max_bytes // 1_000_000} MB")
        return {"name": p.name, "size": size, "data": base64.b64encode(p.read_bytes()).decode("ascii")}

    def op_read(self, roots: list[str], path: str, start_line: int = 1, max_lines: int = 500) -> str:
        p = self._path(roots, path)
        if not p.is_file():
            raise FilesError(f"{p} is not a file")
        data = p.read_bytes()[:4_000_000]
        if b"\x00" in data[:8000]:
            try:  # documents (pdf, docx, ...) still read as text, where the extractors are installed
                from ..extractors import extract_text
                text = extract_text(p)
            except Exception:
                text = None
            if text is None:
                raise FilesError(f"{p} is a binary file")
            return f"[{p}]\n{text}"
        lines = data.decode("utf-8", errors="replace").splitlines()
        start = max(1, int(start_line or 1))
        count = min(int(max_lines or 500), 2000)
        chunk = lines[start - 1:start - 1 + count]
        body = "\n".join(f"{i:>5}  {line}" for i, line in enumerate(chunk, start))
        more = f"\n… {len(lines) - (start - 1 + len(chunk))} more lines; continue with start_line={start + len(chunk)}" \
            if start - 1 + len(chunk) < len(lines) else ""
        return f"[{p} lines {start}-{start + len(chunk) - 1} of {len(lines)}]\n{body}{more}"

    def op_search(self, roots: list[str], pattern: str, path: str = ".", glob: str = "*") -> str:
        base = self._path(roots, path)
        try:
            rx = re.compile(pattern)
        except re.error as e:
            raise FilesError(f"invalid regular expression: {e}")
        hits: list[str] = []
        files = [base] if base.is_file() else (f for f in base.rglob(glob or "*") if f.is_file())
        for f in files:
            if any(part in SKIP_DIRS for part in f.relative_to(base if base.is_dir() else base.parent).parts):
                continue
            try:
                if f.stat().st_size > 2_000_000 or SECRET_FILE_RE.match(f.name):
                    continue
                for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                    if rx.search(line):
                        hits.append(f"{f}:{n}: {line.strip()[:200]}")
                        if len(hits) >= 200:
                            return "\n".join(hits) + "\n… (more matches; narrow the search)"
            except (UnicodeDecodeError, OSError):
                continue
        return "\n".join(hits) or "no matches"

    def op_write_preview(self, roots: list[str], path: str, content: str = "") -> str:
        """What a write would do, for the user who is asked to approve it."""
        p = self._path(roots, path)
        if p.exists():
            old = p.read_text(encoding="utf-8", errors="replace")
            diff = "".join(difflib.unified_diff(old.splitlines(True), content.splitlines(True), str(p), str(p), n=2))
            return f"Replace {p}:\n{clip(diff, 3000)}"
        return f"Create {p} ({len(content)} characters):\n{clip(content, 1500)}"

    def op_write(self, roots: list[str], path: str, content: str = "") -> str:
        p = self._path(roots, path)
        existed = p.exists()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"{'replaced' if existed else 'created'} {p}"

    def op_edit_preview(self, roots: list[str], path: str, find: str, replace: str = "") -> str | None:
        p = self._path(roots, path)
        if not p.is_file():
            return None  # the edit will fail anyway
        old = p.read_text(encoding="utf-8", errors="replace")
        new = old.replace(find, replace, 1)
        diff = "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), str(p), str(p), n=2))
        return f"Edit {p}:\n{clip(diff, 3000)}"

    def op_edit(self, roots: list[str], path: str, find: str, replace: str = "") -> str:
        p = self._path(roots, path)
        if not p.is_file():
            raise FilesError(f"{p} is not a file")
        text = p.read_text(encoding="utf-8")
        count = text.count(find)
        if count != 1:
            raise FilesError("text to find was not found" if count == 0 else
                             f"text to find occurs {count} times; include more context so it is unique")
        p.write_text(text.replace(find, replace, 1), encoding="utf-8")
        return f"edited {p}"

    # --------------------------------------------------------------- commands

    def op_run_preview(self, roots: list[str], command: str, cwd: str = ".") -> str:
        return f"Run in {self._path(roots, cwd)}:\n$ {command}"

    def op_run(self, roots: list[str], command: str, cwd: str = ".", timeout: int = 120,
               _on_output: Callable[[str], None] | None = None,
               _cancel: threading.Event | None = None) -> str:
        where = self._path(roots, cwd)
        if not where.is_dir():
            raise FilesError(f"{where} is not a folder")
        timeout = min(int(timeout or 120), 900)
        env = {k: v for k, v in os.environ.items() if not SECRET_ENV_RE.search(k)}
        env["GIT_TERMINAL_PROMPT"] = "0"  # git fails instead of waiting for a password nobody can type
        bash = shutil.which("bash")
        shell = [bash, "-c", command] if bash else ["cmd", "/c", command] if os.name == "nt" else ["sh", "-c", command]

        popen_kw: dict = dict(cwd=where, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, stdin=subprocess.DEVNULL, errors="replace")
        if os.name != "nt":
            popen_kw["start_new_session"] = True
        proc = subprocess.Popen(shell, **popen_kw)

        out_parts: list[str] = []
        err_parts: list[str] = []
        out_chars = [0]
        live_lock = threading.Lock()
        live_buf: list[str] = []
        last_flush = [time.monotonic()]
        max_keep = 200_000

        def flush_live(force: bool = False) -> None:
            if _on_output is None:
                return
            chunk = ""
            with live_lock:
                now = time.monotonic()
                if live_buf and (force or now - last_flush[0] >= 0.15 or sum(len(x) for x in live_buf) >= 2048):
                    chunk = "".join(live_buf)
                    live_buf.clear()
                    last_flush[0] = now
            if chunk:
                try:
                    _on_output(chunk)
                except Exception:
                    pass

        def reader(pipe, bucket: list[str]) -> None:
            try:
                while True:
                    chunk = pipe.read(4096)
                    if not chunk:
                        break
                    with live_lock:
                        if out_chars[0] < max_keep:
                            bucket.append(chunk[:max_keep - out_chars[0]])
                            out_chars[0] += len(chunk)
                        if _on_output is not None:
                            live_buf.append(chunk)
                    flush_live(force=False)
            finally:
                try:
                    pipe.close()
                except OSError:
                    pass

        t_out = threading.Thread(target=reader, args=(proc.stdout, out_parts), daemon=True)
        t_err = threading.Thread(target=reader, args=(proc.stderr, err_parts), daemon=True)
        t_out.start()
        t_err.start()

        def terminate_proc() -> None:
            try:
                if os.name != "nt":
                    os.killpg(proc.pid, signal.SIGTERM)
                else:
                    proc.terminate()
            except OSError:
                pass
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                try:
                    if os.name != "nt":
                        os.killpg(proc.pid, signal.SIGKILL)
                    else:
                        proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    pass

        deadline = time.monotonic() + timeout
        cancelled = False
        timed_out = False
        while proc.poll() is None:
            flush_live(force=False)
            if _cancel is not None and _cancel.is_set():
                cancelled = True
                terminate_proc()
                break
            if time.monotonic() >= deadline:
                timed_out = True
                terminate_proc()
                break
            time.sleep(0.05)

        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
        flush_live(force=True)

        stdout = "".join(out_parts)
        stderr = "".join(err_parts)
        combined = stdout + (("\n[stderr]\n" + stderr) if stderr.strip() else "")
        if cancelled:
            return f"cancelled\n{clip(combined.strip(), 20_000)}"
        if timed_out:
            return f"timed out after {timeout}s\n{clip(combined.strip(), 10_000)}"
        return f"exit code {proc.returncode}\n{clip(combined.strip(), 20_000)}"

    # ------------------------------------------------- projects: look, don't touch

    def op_machine(self) -> dict:
        """What this machine is, for telling the agent how to write commands for it."""
        return {"system": platform.system() or os.name, "name": platform.node(), "home": str(Path.home()),
                "shell": "bash" if shutil.which("bash") else "cmd" if os.name == "nt" else "sh",
                "only": [str(o) for o in self.only]}

    def op_browse(self, path: str | None = None, within: list[str] | None = None) -> dict:
        """The folders in `path`, for picking a project's folder; without a path, where to start:
        `within` when given (the folders the caller may use), else the places of this machine."""
        starts = [self._folder(w) for w in within] if within else (self.only or places())

        def entry(folder: Path) -> dict:
            return {"name": folder.name or str(folder), "path": str(folder), "git": (folder / ".git").exists()}

        if not path:
            return {"path": None, "parent": None, "can_add": False,
                    "folders": [{**entry(s), "name": str(s)} for s in starts if s.is_dir()]}
        here = self._folder(path)
        limits = [self._folder(w) for w in within] if within else self.only
        if limits and not any(here == s or here.is_relative_to(s) for s in limits):
            raise FilesError(f"'{path}' is not a folder that can be reached")
        if not here.is_dir():
            raise FilesError(f"'{path}' is not a folder")
        try:
            children = sorted((c for c in here.iterdir() if c.is_dir() and not c.name.startswith(".")
                               and c.name not in SKIP_DIRS), key=lambda c: c.name.lower())
        except OSError as e:
            raise FilesError(f"{here} can't be read: {e.strerror or e}")
        top = here in starts or here.parent == here  # a starting place, or the top of a drive
        return {**entry(here), "parent": None if top else str(here.parent),
                "can_add": here.parent != here and not (within and here in limits),
                "folders": [entry(c) for c in children[:500]]}

    def op_repo(self, folder: str, since: str | None = None) -> dict:
        """A project folder at a glance: is it there, is it a repository, where does it stand. `since`:
        a commit; the number of commits made after it is counted."""
        where = self._folder(folder)
        if not where.is_dir():
            return {"missing": True, "git": False}
        git = (where / ".git").exists()
        dirty = _git(where, "status", "--porcelain")
        behind = _git(where, "rev-list", "--count", f"{since}..HEAD") if since else None
        return {"missing": False, "git": git, "commit": _git(where, "rev-parse", "HEAD"),
                "branch": _git(where, "branch", "--show-current") or None,
                "remote": _git(where, "remote", "get-url", "origin"),
                "changed_files": len(dirty.splitlines()) if dirty is not None else None,
                "commits_since": int(behind) if behind and behind.isdigit() else None}

    def op_survey(self, folder: str) -> str:
        return survey(self._folder(folder))

    def op_changed_since(self, folder: str, since: str) -> str:
        """The files that changed after a commit (git's --stat), for bringing a code map up to date."""
        if not re.fullmatch(r"[0-9a-f]{7,64}", since or ""):
            return ""
        return _git(self._folder(folder), "diff", "--stat", f"{since}..HEAD") or ""

    def op_repo_changes(self, folder: str) -> dict:
        """Uncommitted changes in a git repository, with per-file line counts."""
        where = self._folder(folder)
        if not (where / ".git").exists():
            return {"git": False, "branch": None, "files": []}
        branch = _git(where, "branch", "--show-current") or None
        raw = _git_raw(where, "status", "--porcelain=v1", "-uall")
        if raw is None or raw[0] != 0:
            return {"git": True, "branch": branch, "files": []}

        stats: dict[str, list[int]] = {}
        for diff_args in (("diff", "--numstat"), ("diff", "--cached", "--numstat")):
            res = _git_raw(where, *diff_args)
            if res is None or res[0] != 0:
                continue
            for line in res[1].splitlines():
                parts = line.split("\t")
                if len(parts) < 3:
                    continue
                add_s, rem_s, rel = parts[0], parts[1], parts[-1]
                cur = stats.setdefault(rel, [0, 0])
                if add_s.isdigit():
                    cur[0] += int(add_s)
                if rem_s.isdigit():
                    cur[1] += int(rem_s)

        files: list[dict] = []
        for line in raw[1].splitlines():
            if len(line) < 4:
                continue
            xy = line[:2]
            path = line[3:]
            if " -> " in path:
                path = path.split(" -> ", 1)[1]
            if path.startswith('"') and path.endswith('"'):
                path = path[1:-1]
            if xy == "??":
                status, staged = "untracked", False
            elif "D" in xy:
                status, staged = "deleted", xy[0] == "D"
            elif "A" in xy:
                status, staged = "added", xy[0] == "A"
            elif "R" in xy:
                status, staged = "renamed", xy[0] == "R"
            else:
                status, staged = "modified", xy[0] not in (" ", "?")
            added, removed = stats.get(path, [0, 0])
            if status == "untracked" and added == 0:
                p = where / path
                try:
                    if p.is_file() and p.stat().st_size <= 500_000 and not SECRET_FILE_RE.match(p.name):
                        data = p.read_bytes()
                        if b"\x00" not in data[:4096]:
                            added = len(data.decode("utf-8", errors="replace").splitlines())
                except OSError:
                    pass
            files.append({"path": path, "status": status, "staged": staged, "added": added, "removed": removed})
            if len(files) >= 200:
                break
        return {"git": True, "branch": branch, "files": files}

    def op_repo_diff(self, folder: str, path: str) -> str:
        """Unified diff for one uncommitted file in a git repository."""
        where = self._folder(folder)
        if not (where / ".git").exists():
            raise FilesError("this folder is not a git repository")
        target = self._path([str(where)], path)
        rel = target.relative_to(where).as_posix()
        tracked = _git(where, "ls-files", "--error-unmatch", "--", rel) is not None
        has_head = _git(where, "rev-parse", "--verify", "HEAD") is not None
        if tracked:
            res = _git_raw(where, "diff", "HEAD", "--", rel) if has_head else _git_raw(where, "diff", "--cached", "--", rel)
            diff = res[1] if res is not None and res[0] == 0 else ""
            if not diff and not has_head:
                res2 = _git_raw(where, "diff", "--", rel)
                diff = res2[1] if res2 is not None and res2[0] == 0 else ""
            return clip(diff or "(no diff)", MAX_RESULT_CHARS)
        if not target.is_file():
            return "(file removed)"
        data = target.read_bytes()[:500_000]
        if b"\x00" in data[:4096]:
            return f"Binary file {rel} ({target.stat().st_size} bytes)"
        lines = data.decode("utf-8", errors="replace").splitlines(True)
        diff = "".join(difflib.unified_diff([], lines, "/dev/null", f"b/{rel}", n=3))
        return clip(diff or "(empty new file)", MAX_RESULT_CHARS)

    def op_repo_revert(self, folder: str, path: str | None = None) -> dict:
        """Revert one uncommitted file (or all uncommitted files when path is None) back to HEAD."""
        where = self._folder(folder)
        if not (where / ".git").exists():
            raise FilesError("this folder is not a git repository")
        has_head = _git(where, "rev-parse", "--verify", "HEAD") is not None

        def revert_one(raw_path: str) -> str:
            target = self._path([str(where)], raw_path)
            rel = target.relative_to(where).as_posix()
            in_head = has_head and _git(where, "cat-file", "-e", f"HEAD:{rel}") is not None
            if in_head:
                _git_raw(where, "reset", "-q", "HEAD", "--", rel)
                res = _git_raw(where, "checkout", "HEAD", "--", rel)
                if res is None or res[0] != 0:
                    raise FilesError(f"could not revert {rel}")
            else:
                _git_raw(where, "rm", "-f", "--cached", "--ignore-unmatch", "--", rel)
                if target.is_file() or target.is_symlink():
                    target.unlink()
                    parent = target.parent
                    while parent != where and parent.is_dir() and not any(parent.iterdir()):
                        parent.rmdir()
                        parent = parent.parent
            return rel

        if path is not None:
            return {"reverted": [revert_one(path)], "skipped": []}
        reverted, skipped = [], []
        for item in self.op_repo_changes(folder)["files"]:
            try:
                reverted.append(revert_one(item["path"]))
            except FilesError:
                skipped.append(item["path"])
        return {"reverted": reverted, "skipped": skipped}

    def op_repo_commit(self, folder: str, message: str, paths: list[str] | None = None) -> dict:
        """Stage changes (all or selected paths) and create a git commit under the user's git identity."""
        where = self._folder(folder)
        if not (where / ".git").exists():
            raise FilesError("this folder is not a git repository")
        msg = " ".join(str(message or "").strip().splitlines()).strip()
        if not msg:
            raise FilesError("commit message cannot be empty")
        if paths:
            rels = [self._path([str(where)], p).relative_to(where).as_posix() for p in paths]
            add_res = _git_run(where, "add", "--", *rels)
        else:
            add_res = _git_run(where, "add", "-A")
        if add_res is None or add_res[0] != 0:
            raise FilesError((add_res[2] if add_res else "git add failed").strip() or "git add failed")
        staged = _git_run(where, "diff", "--cached", "--name-only")
        if staged is None or not staged[1].strip():
            raise FilesError("nothing to commit")
        res = _git_run(where, "commit", "-m", msg)
        if res is None or res[0] != 0:
            err = ((res[2] or res[1]) if res else "git commit failed").strip()
            raise FilesError(clip(err or "git commit failed", 1000))
        sha = _git(where, "rev-parse", "--short", "HEAD") or ""
        branch = _git(where, "branch", "--show-current") or None
        return {"commit": sha, "branch": branch, "subject": msg,
                "summary": clip((res[1] or "").strip(), 1000)}

    def op_repo_push(self, folder: str, remote: str = "origin", branch: str | None = None) -> dict:
        """Push the repository's current branch to `remote` using existing git credentials."""
        where = self._folder(folder)
        if not (where / ".git").exists():
            raise FilesError("this folder is not a git repository")
        cur_branch = branch or _git(where, "branch", "--show-current")
        if not cur_branch:
            raise FilesError("HEAD is detached; specify a branch to push")
        remote_name = (remote or "origin").strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]+", remote_name):
            raise FilesError(f"invalid remote name '{remote_name}'")
        res = _git_run(where, "push", "-u", remote_name, cur_branch, timeout=120.0)
        if res is None or res[0] != 0:
            err = ((res[2] or res[1]) if res else "git push failed").strip()
            raise FilesError(clip(err or "git push failed", 1000))
        out = ((res[1] or "") + ("\n" + res[2] if res[2] else "")).strip()
        return {"remote": remote_name, "branch": cur_branch, "output": clip(out or "pushed", 1000)}
