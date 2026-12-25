"""What an agent changed in one piece of work (the librarian filing a conversation, the gardener tidying
the vault), and taking that back.

Every change to the vault is a git commit by whoever made it. Such work starts with a "start <job>"
commit (the librarian: "start filing <name>"), and each change made for it carries "[<job>]". So the work
can be read from the history, and nothing has to be recorded anywhere else: it is there after a restart,
and for a conversation the inbox watcher filed. Other work going on at the same time (another filing, a
chat that writes notes) is not part of it. Without git in the vault there is nothing to show or undo.

Undoing puts each note back as it was before the filing, in a new commit. A note that was changed again
since the filing is left alone and reported, so nobody's later work is lost.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from . import markdown as md
from .librarian import ACTOR, MAX_ATTEMPTS, filing_job
from .vault import INDEX, Vault, VaultError, today

MAX_DIFF_CHARS = 20_000


@dataclass
class Work:
    start: str                         # the "start <job>" commit
    spans: dict[str, tuple[str, str]]  # vault file -> (the commit before its first change, its last change)


def find_job(vault: Vault, actor: str, job: str) -> Work | None:
    """The last time `actor` did `job`, or None if the vault's history doesn't have it."""
    git = vault.git
    if not git.enabled():
        return None
    log = git._run("log", "--format=%H%x09%s", "--fixed-strings", f"--grep={job}", check=False).stdout
    start, commits = None, []
    for line in log.splitlines():  # newest first
        sha, _, subject = line.partition("\t")
        if subject == f"{actor}: start {job}":
            start = sha
            break
        if subject.startswith(f"{actor}: ") and subject.endswith(f" [{job}]"):
            commits.append(sha)
    if start is None:
        return None
    spans: dict[str, tuple[str, str]] = {}
    for sha in reversed(commits):  # oldest first
        touched = git._run("diff-tree", "--no-commit-id", "--name-only", "-r", "--no-renames", sha, check=False).stdout
        for path in touched.splitlines():
            if path and not path.startswith("."):
                spans[path] = (spans[path][0] if path in spans else f"{sha}~1", sha)
    return Work(start, spans)


def find(vault: Vault, name: str) -> Work | None:
    """The last filing of a saved conversation (or source)."""
    return find_job(vault, ACTOR, filing_job(name))


def _folder(vault: Vault, name: str) -> str:
    """The saved conversation's own folder: its transcript and folder note are not "what was filed"."""
    return vault.parent(vault.resolve(name)) + "/"


def _meta(data: bytes | None) -> dict:
    try:
        return md.parse(data.decode("utf-8")).meta if data else {}
    except (md.FormatError, UnicodeDecodeError):
        return {}


def _current(vault: Vault, path: str) -> bytes | None:
    file = vault.abs(path)
    return file.read_bytes() if file.is_file() else None


def _moved_from(vault: Vault, work: Work, path: str) -> tuple[str, str] | None:
    """Where a note that appeared at `path` was before, if the same work took it away elsewhere: its old
    path and the commit that still had it. Names are unique in a vault, so the same file name is the
    same note."""
    name = PurePosixPath(path).name
    for other, (before, after) in work.spans.items():
        if other != path and PurePosixPath(other).name == name and vault.git.blob(after, other) is None \
                and vault.git.blob(before, other) is not None:
            return other, before
    return None


def _numstat(vault: Vault, old: str, new: str, *paths: str) -> tuple[int, int]:
    out = vault.git._run("diff", "--numstat", "--no-renames", old, new, *(("--", *paths) if paths else ()),
                         check=False).stdout.split("\t")
    added, removed = (int(n) if n.isdigit() else 0 for n in (out + ["", ""])[:2])
    return added, removed


def _rows(vault: Vault, work: Work, leave_out: str = "", moves: bool = False) -> list[dict]:
    """The notes a piece of work created, updated or removed. Folder indexes are left out: they follow
    from the notes. With `moves`, a note that went from one folder to another is one row ("moved", with
    `from`; its line counts say what else changed in it)."""
    rows, moved_away = [], set()
    for path, (before, after) in sorted(work.spans.items()):
        if not path.endswith(".md") or PurePosixPath(path).name == INDEX or (leave_out and path.startswith(leave_out)):
            continue
        old, new = vault.git.blob(before, path), vault.git.blob(after, path)
        if old == new:
            continue
        meta = _meta(new if new is not None else old)
        added, removed = _numstat(vault, before, after, path)
        row = {
            "path": path, "name": PurePosixPath(path).stem,
            "title": str(meta.get("title") or PurePosixPath(path).stem), "type": str(meta.get("type") or ""),
            "change": "created" if old is None else "removed" if new is None else "updated",
            "added": added, "removed": removed,
            "changed_since": _current(vault, path) != new,  # undo would leave it alone
        }
        source = _moved_from(vault, work, path) if moves and old is None else None
        if source:
            added, removed = _numstat(vault, f"{source[1]}:{source[0]}", f"{after}:{path}")
            row.update(change="moved", added=added, removed=removed, **{"from": source[0]})
            moved_away.add(source[0])
        rows.append(row)
    return [r for r in rows if r["path"] not in moved_away]


def _diff(vault: Vault, work: Work | None, path: str) -> str:
    """What a piece of work changed in one note, as a unified diff without its file header. For a note
    that was moved: what changed in it on the way."""
    if work is None or path not in work.spans:
        raise VaultError(f"'{path}' was not changed there")
    before, after = work.spans[path]
    source = _moved_from(vault, work, path) if vault.git.blob(before, path) is None else None
    revs = (f"{source[1]}:{source[0]}", f"{after}:{path}") if source else (before, after, "--", path)
    out = vault.git._run("diff", "--no-color", "--no-renames", "-U2", *revs, check=False).stdout
    start = out.find("\n@@")
    text = out[start + 1:] if start >= 0 else ""
    text = re.sub(r"^(@@ [^@\n]+ @@).*$", r"\1", text, flags=re.M)  # without git's guess at the section
    return text if len(text) <= MAX_DIFF_CHARS else text[:MAX_DIFF_CHARS] + "\n…"


def _put_back(vault: Vault, work: Work, keep: str = "") -> tuple[list[str], list[str]]:
    """Restore every file a piece of work touched to what it was before (inside the caller's transaction),
    except `keep` and files that changed again since. Returns (restored, skipped)."""
    git, restored, skipped, new_folders = vault.git, [], [], []
    for path, (before, after) in sorted(work.spans.items()):
        old, new = git.blob(before, path), git.blob(after, path)
        if old == new or path == keep:
            continue
        if PurePosixPath(path).name == INDEX:
            if old is None:
                new_folders.append(path)
            continue  # an index that was there before follows from its notes: refreshed below
        if _current(vault, path) != new:
            skipped.append(path)
            continue
        vault.restore(path, old)
        restored.append(path)
    for path in sorted(new_folders, key=lambda p: p.count("/"), reverse=True):
        folder = vault.abs(path).parent  # a folder the work made goes when nothing else is in it
        if folder.is_dir() and [f.name for f in folder.iterdir()] == [INDEX]:
            vault.restore(path, None)
    vault.refresh_all()
    return restored, skipped


# ------------------------------------------------------------ a filed conversation

def changes(vault: Vault, name: str) -> list[dict] | None:
    """The notes the last filing created, updated or removed, for the user to look over."""
    with vault.lock:
        work = find(vault, name)
        return None if work is None else _rows(vault, work, leave_out=_folder(vault, name))


def diff(vault: Vault, name: str, path: str) -> str:
    with vault.lock:
        return _diff(vault, find(vault, name), path)


def undo_note(vault: Vault, name: str, path: str, actor: str = "user") -> dict:
    """Take back a single note from the last filing, leaving the rest of the filing intact."""
    with vault.lock, vault.transaction(actor, f"undo filing of {name} ({path})"):
        work = find(vault, name)
        if work is None:
            raise VaultError("this filing can't be undone: the brain's history doesn't have it")
        note = vault.resolve(name)
        rel = vault.norm(path)
        if rel == note or rel.startswith(_folder(vault, name)):
            raise VaultError("use full Undo filing to take back the conversation itself")
        if rel not in work.spans:
            raise VaultError(f"'{rel}' was not changed by this filing")
        before, after = work.spans[rel]
        old, new = vault.git.blob(before, rel), vault.git.blob(after, rel)
        if old == new:
            return {"restored": [], "skipped": []}
        if _current(vault, rel) != new:
            return {"restored": [], "skipped": [rel]}
        vault.restore(rel, old)
        vault.refresh_all()
        vault.sync_source_notes(name)
    return {"restored": [rel], "skipped": []}


def undo(vault: Vault, name: str, actor: str = "user") -> dict:
    """Take the last filing back: every note it touched is as before, the conversation is unfiled again
    (its transcript stays), and it is not filed again until the user asks. Returns the notes put back
    (`restored`) and the ones left alone because they changed since (`skipped`)."""
    with vault.lock, vault.transaction(actor, f"undo filing of {name}"):
        work = find(vault, name)
        if work is None:
            raise VaultError("this filing can't be undone: the brain's history doesn't have it")
        note = vault.resolve(name)
        if vault.entry(note).meta.get("filing_undone"):
            raise VaultError("this filing was undone already")
        unfiled = vault.git.blob(f"{work.start}~1", note)  # the conversation's own note: a draft, not summarized
        if unfiled is not None:
            vault.restore(note, unfiled)
        restored, skipped = _put_back(vault, work, keep=note)
        # A draft with no attempts left: the inbox watcher leaves it alone until it is saved again.
        vault.set_meta(name, status="draft", filing_since=None, ingest_attempts=MAX_ATTEMPTS, filing_undone=today())
        vault.sync_source_notes(name)
    return {"restored": restored, "skipped": skipped}


# ------------------------------------------------------------------ any other job

def job_changes(vault: Vault, actor: str, job: str) -> list[dict] | None:
    with vault.lock:
        work = find_job(vault, actor, job)
        return None if work is None else _rows(vault, work, moves=True)


def job_diff(vault: Vault, actor: str, job: str, path: str) -> str:
    with vault.lock:
        return _diff(vault, find_job(vault, actor, job), path)


def undo_job(vault: Vault, actor: str, job: str, by: str = "user") -> dict:
    """Take a piece of work back; see `undo`."""
    with vault.lock, vault.transaction(by, f"undo {job}"):
        work = find_job(vault, actor, job)
        if work is None:
            raise VaultError("this can't be undone: the brain's history doesn't have it")
        restored, skipped = _put_back(vault, work)
    return {"restored": restored, "skipped": skipped}
