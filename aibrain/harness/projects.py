"""Projects: code an agent works on, each with its own folder and its own place in the brain.

A project is a folder under the workspaces root (a repository, usually) plus the brain folder
projects/<id>. A conversation in a project can read, change and run things in that one folder and
nowhere else, so several projects stay apart. What keeps the agent from getting lost in the code is
the project's code map: a note in the brain that says what the project is, how to run it and where
things are, one line per folder and key file. An agent writes it by reading the project (see
Runtime.map_project); every conversation in the project starts with it.

Which folders are projects is kept in <config dir>/projects.yaml, with paths relative to the root:
the brain itself never holds machine paths.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import yaml

from .. import tools as brain_tools
from ..vault import Vault, VaultError
from .recipes import ID_RE, Recipe

RECIPE_PREFIX = "project-"
URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:\d+)?/[A-Za-z0-9._~%/+-]+$")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "out", "target",
             ".next", ".cache", ".idea", ".vscode", "coverage", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
MAP_CHARS = 8000   # of the code map, put in front of every conversation in the project
SHELL_ALLOW = ["git status", "git diff", "git log", "git branch", "git show"]


class ProjectError(ValueError):
    pass


@dataclass
class Project:
    id: str                 # lowercase kebab-case; the brain folder is projects/<id>
    name: str
    folder: Path            # absolute, inside the workspaces root
    mapped: dict = field(default_factory=dict)  # the last mapping: {"at", "commit", "thread"}

    @property
    def brain_folder(self) -> str:
        return f"projects/{self.id}"

    @property
    def map_note(self) -> str:
        return f"projects/{self.id}/{self.id}-code-map.md"


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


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


def _files(folder: Path, limit: int = 20_000) -> list[str]:
    """The project's files, as git knows them (so ignored files stay out), else by walking the folder."""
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
    files = _files(folder)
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


class Projects:
    def __init__(self, vault: Vault, root: Path, file: Path):
        self.vault = vault
        self.root = root.expanduser().resolve()
        self.file = file
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ registry

    def _read(self) -> dict:
        try:
            data = yaml.safe_load(self.file.read_text(encoding="utf-8")) or {}
        except OSError:
            return {}
        except yaml.YAMLError as e:
            raise ProjectError(f"{self.file} is not valid YAML: {e}")
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_name(self.file.name + ".tmp")
        tmp.write_text(yaml.safe_dump(data, sort_keys=True, allow_unicode=True), encoding="utf-8")
        tmp.replace(self.file)

    def list(self) -> list[Project]:
        with self._lock:
            out = []
            for pid, entry in self._read().items():
                if not isinstance(entry, dict) or not ID_RE.match(str(pid)):
                    continue
                folder = (self.root / str(entry.get("folder") or pid)).resolve()
                if folder == self.root or not folder.is_relative_to(self.root):
                    continue  # a hand-edited entry that points outside the root: not a project
                mapped = entry.get("mapped") if isinstance(entry.get("mapped"), dict) else {}
                out.append(Project(str(pid), str(entry.get("name") or pid), folder, mapped))
            return sorted(out, key=lambda p: p.name.lower())

    def get(self, pid: str) -> Project:
        for project in self.list():
            if project.id == pid:
                return project
        raise KeyError(f"unknown project '{pid}'")

    def unused_folders(self) -> list[str]:
        """Folders in the workspaces root that aren't projects yet."""
        taken = {p.folder for p in self.list()}
        try:
            children = sorted(self.root.iterdir())
        except OSError:
            return []
        return [c.name for c in children if c.is_dir() and not c.name.startswith(".") and c.resolve() not in taken]

    def add(self, name: str, folder: str | None = None, git_url: str | None = None) -> Project:
        """Make a project of an existing folder in the root, of a repository cloned from `git_url`, or
        (neither given) of a new empty repository."""
        name = " ".join(str(name or "").split())
        pid = slug(name)
        if not pid or not ID_RE.match(pid):
            raise ProjectError("a project needs a name with letters or digits")
        with self._lock:
            data = self._read()
            if pid in data:
                raise ProjectError(f"there is a project '{pid}' already")
            if git_url:
                git_url = git_url.strip()
                if not URL_RE.match(git_url):
                    raise ProjectError("only https:// repository addresses can be cloned")
                target = self.root / pid
                if target.exists():
                    raise ProjectError(f"the folder {target} exists already: add it as a folder instead")
                self.root.mkdir(parents=True, exist_ok=True)
                self._clone(git_url, target)
            elif folder:
                target = (self.root / folder).resolve()
                if target == self.root or not target.is_relative_to(self.root) or not target.is_dir():
                    raise ProjectError(f"'{folder}' is not a folder in {self.root}")
                if any(p.folder == target for p in self.list()):
                    raise ProjectError(f"'{folder}' is a project already")
            else:
                target = self.root / pid
                if target.exists():
                    raise ProjectError(f"the folder {target} exists already: add it as a folder instead")
                target.mkdir(parents=True)
                _git(target, "init", "-q")
            self._brain_folder(pid, name)
            data[pid] = {"name": name, "folder": target.relative_to(self.root).as_posix()}
            self._write(data)
            return self.get(pid)

    def _clone(self, url: str, target: Path) -> None:
        # Only https, no other transport even through a redirect or a submodule: a repository address
        # comes from the web UI, and git's "ext::" transport runs commands.
        cmd = ["git", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "clone", "-q",
               "--no-recurse-submodules", "--", url, str(target)]
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=600,
                                  env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        except subprocess.TimeoutExpired:
            raise ProjectError("cloning took longer than ten minutes and was stopped")
        except OSError as e:
            raise ProjectError(f"git could not be run: {e}")
        if done.returncode != 0:
            reason = (done.stderr.strip().splitlines() or ["git clone failed"])[-1]
            raise ProjectError(f"could not clone: {reason[:300]}")

    def _brain_folder(self, pid: str, name: str) -> None:
        """The project's folder in the brain: made when missing, used as it is when the brain has one."""
        with self.vault.lock:
            if self.vault.abs(f"projects/{pid}").is_dir():
                return
        try:
            brain_tools.call(self.vault, "create_folder",
                             {"path": f"projects/{pid}", "title": name, "summary": f"The {name} project: code map, decisions and notes."},
                             brain_tools.Context(actor="human:web"))
        except VaultError as e:
            raise ProjectError(f"the brain folder projects/{pid} could not be made: {e}")

    def remove(self, pid: str) -> None:
        """Stop treating a folder as a project. The folder and the brain's notes stay as they are."""
        with self._lock:
            data = self._read()
            if pid not in data:
                raise KeyError(f"unknown project '{pid}'")
            del data[pid]
            self._write(data)

    def record_map(self, pid: str, thread: str) -> None:
        """A mapping run ended: remember when, and at which commit, so later changes can be counted."""
        with self._lock:
            data = self._read()
            if pid not in data:
                return
            project = self.get(pid)
            data[pid]["mapped"] = {"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                                   "commit": _git(project.folder, "rev-parse", "HEAD"), "thread": thread}
            self._write(data)

    # -------------------------------------------------------------- what is shown

    def has_map(self, project: Project) -> bool:
        return self.vault.abs(project.map_note).is_file()

    def status(self, project: Project) -> dict:
        """What the Projects window shows for one project."""
        missing = not project.folder.is_dir()
        commit = None if missing else _git(project.folder, "rev-parse", "HEAD")
        behind = None
        mapped_commit = project.mapped.get("commit")
        if commit and mapped_commit and self.has_map(project):
            count = _git(project.folder, "rev-list", "--count", f"{mapped_commit}..HEAD")
            behind = int(count) if count and count.isdigit() else None
        dirty = None if missing else _git(project.folder, "status", "--porcelain")
        return {"id": project.id, "name": project.name, "folder": str(project.folder), "missing": missing,
                "recipe": RECIPE_PREFIX + project.id, "brain_folder": project.brain_folder,
                "git": not missing and (project.folder / ".git").exists(),
                "branch": None if missing else _git(project.folder, "branch", "--show-current") or None,
                "changed_files": len(dirty.splitlines()) if dirty is not None else None,
                "map": project.map_note if self.has_map(project) else None,
                "mapped_at": project.mapped.get("at") if self.has_map(project) else None,
                "map_thread": project.mapped.get("thread"),
                "commits_since_map": behind}

    def recipe(self, project: Project) -> Recipe:
        """The agent setup of a conversation in this project: its folder and nothing else."""
        return Recipe(id=RECIPE_PREFIX + project.id, name=project.name,
                      description=f"Works on the {project.name} project in {project.folder}.",
                      files=True, shell=True, web=True, workspaces=[project.folder],
                      shell_allow=list(SHELL_ALLOW), approve_writes=True, project=project.id)

    def context(self, project: Project) -> str:
        """What every conversation in the project is told at its start, code map included."""
        head = (f"You are working on the project \"{project.name}\". Its files are in {project.folder}: that is "
                "the only folder you can read, change or run commands in.\n"
                f"What is known about this project is in the brain under {project.brain_folder}: its code map, "
                "decisions and conventions. Write what is worth remembering about the project there. ")
        with self.vault.lock:
            if not self.has_map(project):
                return head + ("\nThis project has no code map yet, so find your way with fs_list and fs_search. "
                               "Tell the user once that mapping it (Projects, then Map) makes this faster.")
            body = self.vault.load(project.map_note).body.strip()
        note = f"[[{PurePosixPath(project.map_note).stem}]]"
        if len(body) > MAP_CHARS:
            body = body[:MAP_CHARS] + f"\n… (cut here; read_note {note} for the rest)"
        return head + (f"Use the code map below to go straight to the right files instead of searching the "
                       f"whole folder. When you add, move or remove something the map names, correct the map "
                       f"({note}) so it stays true.\n\nCode map ({note}, as it was when this conversation "
                       f"started):\n{body}")

    def map_prompt(self, project: Project) -> str:
        """The task of a mapping run (the first message of its conversation)."""
        stem = PurePosixPath(project.map_note).stem
        changed = ""
        mapped_commit = project.mapped.get("commit")
        if self.has_map(project) and mapped_commit:
            stat = _git(project.folder, "diff", "--stat", f"{mapped_commit}..HEAD")
            if stat:
                lines = stat.splitlines()
                changed = ("\n\nThe map exists. Since it was written these files changed (bring the map up to "
                           "date for them, and check the rest still holds):\n" + "\n".join(lines[-60:]))
        exists = ("The note exists already: read it, then correct it with edit_note, or replace it with write_note "
                  "at the same path." if self.has_map(project) else "")
        return MAP_TASK.format(name=project.name, folder=project.folder, survey=survey(project.folder),
                               path=project.map_note, stem=stem, brain=project.brain_folder, id=project.id,
                               exists=exists, changed=changed).strip()


MAP_TASK = """\
Map this project, so that you and other agents can find your way in it later without reading everything.

The project "{name}" is in {folder}. Its shape (folders with the number of files in them):
{survey}

Write one note into the brain: path {path}, title "{name} code map", with a one-line summary that says what the project is. {exists}
The body, in this order:
- What it is and what it is built with, in two or three sentences.
- "Run, test, build": the actual commands, taken from the README, the package files or the scripts.
- "Where things are": one line per folder that matters and per key file (entry points, configuration, the main modules), as `path`: what it holds. Go one level deeper where a folder holds many different things.
- "Conventions": what a newcomer would trip over (naming, layout, generated files that must not be edited by hand).

Read what you need to be accurate: the README, the manifests, and enough of the main files to describe them. Don't read every file and don't copy code into the note. Keep it under about 150 lines. If one area needs more, give it its own note in {brain} named {id}-map-<area> and link it from the code map.
Call `conventions` before you write. Don't change any file of the project. When you are done, say in two sentences what you mapped.{changed}"""
