"""File and command work on one machine: what agents do to a project's folder.

The same code runs in two places. Inside the app it works on the app's own folders. In the connector
(`brain connect`, see ../connector.py) it works on the machine a user sits at, and the app asks for
each operation over the network (connectors.RemoteFiles). Both are used through `call(op, args)`,
so the toolbox and the projects code don't care where a folder lies.

Only the standard library is used here, so the connector stays small.
"""

from __future__ import annotations

import difflib
import os
import platform
import re
import shutil
import string
import subprocess
from collections import Counter
from pathlib import Path, PurePosixPath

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


def _git(folder: Path, *args: str, timeout: float = 15.0) -> str | None:
    """Output of a git command in `folder`, or None when it isn't a repository (or git fails). A folder
    that merely lies inside some other repository is not one: git would answer for the outer one."""
    if args[0] != "init" and not (folder / ".git").exists():
        return None
    try:
        done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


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

    def call(self, op: str, args: dict | None = None):
        handler = getattr(self, f"op_{op}", None)
        if handler is None:
            raise FilesError(f"unknown operation '{op}'")
        try:
            return handler(**(args or {}))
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

    def op_run(self, roots: list[str], command: str, cwd: str = ".", timeout: int = 120) -> str:
        where = self._path(roots, cwd)
        if not where.is_dir():
            raise FilesError(f"{where} is not a folder")
        timeout = min(int(timeout or 120), 900)
        env = {k: v for k, v in os.environ.items() if not SECRET_ENV_RE.search(k)}
        env["GIT_TERMINAL_PROMPT"] = "0"  # git fails instead of waiting for a password nobody can type
        bash = shutil.which("bash")
        shell = [bash, "-c", command] if bash else ["cmd", "/c", command] if os.name == "nt" else ["sh", "-c", command]
        try:
            proc = subprocess.run(shell, cwd=where, env=env, capture_output=True, text=True, timeout=timeout,
                                  stdin=subprocess.DEVNULL, errors="replace")
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or "") + (e.stderr or "") if isinstance(e.stdout, str) else ""
            return f"timed out after {timeout}s\n{clip(out, 10_000)}"
        out = proc.stdout + (("\n[stderr]\n" + proc.stderr) if proc.stderr.strip() else "")
        return f"exit code {proc.returncode}\n{clip(out.strip(), 20_000)}"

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
