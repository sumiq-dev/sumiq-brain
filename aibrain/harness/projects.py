"""Projects: code an agent works on, each with its own folder and its own place in the brain.

A project is a folder of code (a repository, usually) plus the brain folder projects/<id>. The folder
lies in the workspaces root, where new and cloned projects are made, or anywhere inside the other
folders the app was given (`roots`), or on a machine of the user's that runs the connector
(`machine`, see connectors.py): then every look at the folder is an operation that machine carries out. A conversation in a project can read, change and run things in that one folder and
nowhere else, so several projects stay apart. What keeps the agent from getting lost in the code is
the project's code map: a note in the brain that says what the project is, how to run it and where
things are, one line per folder and key file. An agent writes it by reading the project (see
Runtime.map_project); every conversation in the project starts with it.

Which folders are projects is kept in <config dir>/projects.yaml (paths relative to the workspaces
root, or absolute for folders elsewhere): the brain itself never holds machine paths.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import yaml

from .. import tools as brain_tools
from ..vault import Vault, VaultError
from .connectors import Connectors
from .files import FilesError, LocalFiles, survey  # noqa: F401  (survey: also used by the tests)
from .recipes import ID_RE, Recipe

RECIPE_PREFIX = "project-"
URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:\d+)?/[A-Za-z0-9._~%/+-]+$")
MAP_CHARS = 8000   # of the code map, put in front of every conversation in the project
SHELL_ALLOW = ["git status", "git diff", "git log", "git branch", "git show"]


class ProjectError(ValueError):
    pass


@dataclass
class Project:
    id: str                 # lowercase kebab-case; the brain folder is projects/<id>
    name: str
    folder: Path            # absolute: inside one of the roots, or a path on `machine`
    machine: str | None = None  # the connected machine the folder is on (None: where the app runs)
    mapped: dict = field(default_factory=dict)  # the last mapping: {"at", "commit", "thread"}

    @property
    def brain_folder(self) -> str:
        return f"projects/{self.id}"

    @property
    def map_note(self) -> str:
        return f"projects/{self.id}/{self.id}-code-map.md"


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


class Projects:
    def __init__(self, vault: Vault, root: Path, file: Path, roots: list[Path] | None = None,
                 connectors: Connectors | None = None):
        self.vault = vault
        self.connectors = connectors or Connectors(file.with_name("connectors.json"))
        self.local = LocalFiles()
        self.root = root.expanduser().resolve()   # the workspaces root: new and cloned projects go here
        # Every folder a project may lie in: the workspaces root and the other folders the app was given.
        self.roots = [self.root]
        for extra in roots or []:
            extra = Path(extra).expanduser().resolve()
            if extra not in self.roots and extra.is_dir():
                self.roots.append(extra)
        self.file = file
        self._lock = threading.RLock()

    def _inside(self, folder: Path) -> bool:
        """Whether a folder may be a project: below one of the roots, not a root itself."""
        return any(folder != root and folder.is_relative_to(root) for root in self.roots)

    def files(self, machine: str | None):
        """Where to do file and command work for a folder: here, or on the machine it is on."""
        return self.connectors.files(machine) if machine else self.local

    def _repo(self, project: Project, since: str | None = None) -> dict:
        """The project's folder at a glance (files.op_repo). A machine that isn't connected: `offline`."""
        try:
            return self.files(project.machine).call("repo", {"folder": str(project.folder), "since": since})
        except FilesError as e:
            return {"missing": False, "offline": True, "git": False, "problem": str(e)}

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
                machine = str(entry["machine"]) if entry.get("machine") else None
                if machine:  # a path on that machine, taken as it is written
                    folder = Path(str(entry.get("folder") or ""))
                else:
                    folder = (self.root / str(entry.get("folder") or pid)).resolve()  # an absolute entry stays as it is
                    if not self._inside(folder):
                        continue  # points outside the folders the app was given: not a project
                mapped = entry.get("mapped") if isinstance(entry.get("mapped"), dict) else {}
                out.append(Project(str(pid), str(entry.get("name") or pid), folder, machine, mapped))
            return sorted(out, key=lambda p: p.name.lower())

    def get(self, pid: str) -> Project:
        for project in self.list():
            if project.id == pid:
                return project
        raise KeyError(f"unknown project '{pid}'")

    def unused_folders(self) -> list[str]:
        """Folders in the workspaces root that aren't projects yet."""
        taken = {p.folder for p in self.list() if not p.machine}
        try:
            children = sorted(self.root.iterdir())
        except OSError:
            return []
        return [c.name for c in children if c.is_dir() and not c.name.startswith(".") and c.resolve() not in taken]

    def browse(self, path: str | None = None, machine: str | None = None) -> dict:
        """The folders in `path`, for picking a project's folder in the web UI. Here, only what lies
        inside the roots can be looked at; on a connected machine, whatever its user can open (or what
        its connector was limited to). Without a path: where to start."""
        taken = {str(p.folder): p.name for p in self.list() if p.machine == machine}
        try:
            found = self.files(machine).call("browse", {"path": path or None,
                                                        **({} if machine else {"within": [str(r) for r in self.roots]})})
        except FilesError as e:
            raise ProjectError(str(e))
        for entry in [found, *found["folders"]]:
            entry["project"] = taken.get(str(entry.get("path")))
        return found

    def add(self, name: str, folder: str | None = None, git_url: str | None = None,
            machine: str | None = None) -> Project:
        """Make a project of an existing folder (in the workspaces root by name, anywhere inside the
        roots by its full path, or on a connected `machine`), of a repository cloned from `git_url`, or
        (neither given) of a new empty repository."""
        name = " ".join(str(name or "").split())
        if machine:
            return self._add_on_machine(name, folder, machine)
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
                target = (self.root / Path(folder).expanduser()).resolve()
                if not self._inside(target) or not target.is_dir():
                    raise ProjectError(f"'{folder}' is not a folder in {', '.join(map(str, self.roots))}")
                if any(p.folder == target and not p.machine for p in self.list()):
                    raise ProjectError(f"'{folder}' is a project already")
            else:
                target = self.root / pid
                if target.exists():
                    raise ProjectError(f"the folder {target} exists already: add it as a folder instead")
                target.mkdir(parents=True)
                subprocess.run(["git", "-C", str(target), "init", "-q"], capture_output=True)
            self._brain_folder(pid, name)
            data[pid] = {"name": name, "folder": target.relative_to(self.root).as_posix()
                         if target.is_relative_to(self.root) else str(target)}
            self._write(data)
            return self.get(pid)

    def _add_on_machine(self, name: str, folder: str | None, machine: str) -> Project:
        if not self.connectors.known(machine):
            raise ProjectError("that computer is not connected to the app")
        if not folder:
            raise ProjectError("pick the folder on that computer")
        try:
            repo = self.connectors.files(machine).call("repo", {"folder": folder})
        except FilesError as e:
            raise ProjectError(str(e))
        if repo.get("missing"):
            raise ProjectError(f"'{folder}' is not a folder on {self.connectors.name(machine)}")
        pid = slug(name)
        if not pid or not ID_RE.match(pid):
            raise ProjectError("a project needs a name with letters or digits")
        with self._lock:
            data = self._read()
            if pid in data:
                raise ProjectError(f"there is a project '{pid}' already")
            if any(p.machine == machine and str(p.folder) == folder for p in self.list()):
                raise ProjectError(f"'{folder}' is a project already")
            self._brain_folder(pid, name)
            data[pid] = {"name": name, "folder": folder, "machine": machine}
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
                                   "commit": self._repo(project).get("commit"), "thread": thread}
            self._write(data)

    def changes(self, pid: str) -> dict:
        """Uncommitted file changes in a project's repository."""
        project = self.get(pid)
        try:
            return self.files(project.machine).call("repo_changes", {"folder": str(project.folder)})
        except FilesError as e:
            raise ProjectError(str(e))

    def diff(self, pid: str, path: str) -> str:
        """Unified diff for one uncommitted file in a project's repository."""
        project = self.get(pid)
        try:
            return self.files(project.machine).call("repo_diff", {"folder": str(project.folder), "path": path})
        except FilesError as e:
            raise ProjectError(str(e))

    def revert(self, pid: str, path: str | None = None) -> dict:
        """Revert one uncommitted file (or all uncommitted files) in a project's repository."""
        project = self.get(pid)
        try:
            return self.files(project.machine).call("repo_revert", {"folder": str(project.folder), "path": path})
        except FilesError as e:
            raise ProjectError(str(e))

    def commit(self, pid: str, message: str, paths: list[str] | None = None) -> dict:
        """Stage and commit changes in a project's repository."""
        project = self.get(pid)
        try:
            return self.files(project.machine).call("repo_commit", {
                "folder": str(project.folder), "message": message, "paths": paths})
        except FilesError as e:
            raise ProjectError(str(e))

    def push(self, pid: str, remote: str = "origin", branch: str | None = None) -> dict:
        """Push a project's current branch to its remote."""
        project = self.get(pid)
        try:
            return self.files(project.machine).call("repo_push", {
                "folder": str(project.folder), "remote": remote, "branch": branch})
        except FilesError as e:
            raise ProjectError(str(e))

    # -------------------------------------------------------------- what is shown

    def has_map(self, project: Project) -> bool:
        return self.vault.abs(project.map_note).is_file()

    def status(self, project: Project) -> dict:
        """What the Projects window shows for one project."""
        mapped = self.has_map(project)
        repo = self._repo(project, project.mapped.get("commit") if mapped else None)
        return {"id": project.id, "name": project.name, "folder": str(project.folder),
                "machine": project.machine,
                "machine_name": self.connectors.name(project.machine) if project.machine else None,
                "offline": bool(repo.get("offline")), "missing": bool(repo.get("missing")),
                "remote": repo.get("remote"),
                "recipe": RECIPE_PREFIX + project.id, "brain_folder": project.brain_folder,
                "git": bool(repo.get("git")), "branch": repo.get("branch"),
                "changed_files": repo.get("changed_files"),
                "map": project.map_note if mapped else None,
                "mapped_at": project.mapped.get("at") if mapped else None,
                "map_thread": project.mapped.get("thread"),
                "commits_since_map": repo.get("commits_since") if mapped else None}

    def recipe(self, project: Project) -> Recipe:
        """The agent setup of a conversation in this project: its folder and nothing else."""
        where = f" on {self.connectors.name(project.machine)}" if project.machine else ""
        return Recipe(id=RECIPE_PREFIX + project.id, name=project.name,
                      description=f"Works on the {project.name} project in {project.folder}{where}.",
                      files=True, shell=True, web=True, workspaces=[project.folder],
                      shell_allow=list(SHELL_ALLOW), approve_writes=True, project=project.id,
                      machine=project.machine)

    def context(self, project: Project, git: dict | None = None) -> str:
        """What every conversation in the project is told at its start, code map included. `git`: who
        commits are made as and whether GitHub is signed in (Accounts.git_identity), for projects here."""
        head = f"You are working on the project \"{project.name}\". "
        if project.machine:
            about = self.connectors.machine(project.machine)
            system = f", which runs {about['system']}" if about.get("system") else ""
            shell = f" Commands run there in {about['shell']}." if about.get("shell") else ""
            head += (f"Its files are on the user's computer \"{self.connectors.name(project.machine)}\"{system}, in "
                     f"{project.folder}: that is the only folder you can read, change or run commands in.{shell}\n")
        else:
            head += (f"Its files are in {project.folder}: that is the only folder you can read, change or run "
                     "commands in.\n")
        repo = self._repo(project)
        if repo.get("git"):
            branch, remote = repo.get("branch"), repo.get("remote")
            head += (f"It is a git repository{f' on branch {branch}' if branch else ''}"
                     f"{f', with the remote {remote}' if remote else ', with no remote'}. Use git with run_command: "
                     "commit when a piece of work is done and the user wants it kept, pull and push when they ask. "
                     "Write commit messages that say what changed and why, and never add yourself as author or "
                     "co-author. ")
            if project.machine:
                head += "Git there uses that computer's own sign-in, as when the user runs it.\n"
            elif git is not None and remote and "github.com" in remote:
                head += ("GitHub is signed in, so pull and push work.\n" if git.get("github") else
                         "GitHub is not signed in: pull and push will fail until the user signs in under Accounts.\n")
            else:
                head += "\n"
        head += (f"What is known about this project is in the brain under {project.brain_folder}: its code map, "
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
        files = self.files(project.machine)
        try:
            shape = files.call("survey", {"folder": str(project.folder)})
            mapped_commit = project.mapped.get("commit")
            stat = files.call("changed_since", {"folder": str(project.folder), "since": mapped_commit}) \
                if self.has_map(project) and mapped_commit else ""
        except FilesError as e:
            raise ProjectError(str(e))
        changed = ""
        if stat:
            changed = ("\n\nThe map exists. Since it was written these files changed (bring the map up to "
                       "date for them, and check the rest still holds):\n" + "\n".join(stat.splitlines()[-60:]))
        exists = ("The note exists already: read it, then correct it with edit_note, or replace it with write_note "
                  "at the same path." if self.has_map(project) else "")
        return MAP_TASK.format(name=project.name, folder=project.folder, survey=shape,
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
