"""What the librarian changed when it filed a saved conversation, and taking that back.

Every change to the vault is a git commit by whoever made it. The librarian starts a filing with a
"start filing <name>" commit, and each change it then makes carries "[filing <name>]". So a filing can
be read from the history, and nothing has to be recorded anywhere else: it is there after a restart,
and for a conversation the inbox watcher filed. Other work going on at the same time (another filing, a
chat that writes notes) is not part of it. Without git in the vault there is nothing to show or undo.

Undoing puts each note back as it was before the filing, in a new commit. A note that was changed again
since the filing is left alone and reported, so nobody's later work is lost.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from .. import markdown as md
from ..librarian import ACTOR, MAX_ATTEMPTS, filing_job
from ..vault import INDEX, Vault, VaultError, today

MAX_DIFF_CHARS = 20_000


@dataclass
class Filing:
    start: str                         # the librarian's "start filing" commit
    spans: dict[str, tuple[str, str]]  # vault file -> (the commit before its first change, its last change)

    @property
    def paths(self) -> list[str]:
        return sorted(self.spans)


def find(vault: Vault, name: str) -> Filing | None:
    """The last filing of a saved conversation (or source), or None if the vault's history doesn't have it."""
    git = vault.git
    if not git.enabled():
        return None
    job = filing_job(name)
    log = git._run("log", "--format=%H%x09%s", "--fixed-strings", f"--grep={job}", check=False).stdout
    start, commits = None, []
    for line in log.splitlines():  # newest first
        sha, _, subject = line.partition("\t")
        if subject == f"{ACTOR}: start {job}":
            start = sha
            break
        if subject.startswith(f"{ACTOR}: ") and subject.endswith(f" [{job}]"):
            commits.append(sha)
    if start is None:
        return None
    spans: dict[str, tuple[str, str]] = {}
    for sha in reversed(commits):  # oldest first
        touched = git._run("diff-tree", "--no-commit-id", "--name-only", "-r", "--no-renames", sha, check=False).stdout
        for path in touched.splitlines():
            if path and not path.startswith("."):
                spans[path] = (spans[path][0] if path in spans else f"{sha}~1", sha)
    return Filing(start, spans)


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


def changes(vault: Vault, name: str) -> list[dict] | None:
    """The notes the last filing created, updated or removed, for the user to look over. Folder indexes
    are left out: they follow from the notes."""
    with vault.lock:
        filing = find(vault, name)
        if filing is None:
            return None
        own = _folder(vault, name)
        rows = []
        for path, (before, after) in sorted(filing.spans.items()):
            if not path.endswith(".md") or PurePosixPath(path).name == INDEX or path.startswith(own):
                continue
            old, new = vault.git.blob(before, path), vault.git.blob(after, path)
            if old == new:
                continue
            meta = _meta(new if new is not None else old)
            stat = vault.git._run("diff", "--numstat", "--no-renames", before, after, "--", path,
                                  check=False).stdout.split("\t")
            added, removed = (int(n) if n.isdigit() else 0 for n in (stat + ["", ""])[:2])
            rows.append({
                "path": path, "name": PurePosixPath(path).stem,
                "title": str(meta.get("title") or PurePosixPath(path).stem), "type": str(meta.get("type") or ""),
                "change": "created" if old is None else "removed" if new is None else "updated",
                "added": added, "removed": removed,
                "changed_since": _current(vault, path) != new,  # undo would leave it alone
            })
        return rows


def diff(vault: Vault, name: str, path: str) -> str:
    """What the last filing changed in one note, as a unified diff without its file header."""
    with vault.lock:
        filing = find(vault, name)
        if filing is None or path not in filing.spans:
            raise VaultError(f"the filing of '{name}' didn't change '{path}'")
        before, after = filing.spans[path]
        out = vault.git._run("diff", "--no-color", "--no-renames", "-U2", before, after, "--", path,
                             check=False).stdout
    start = out.find("\n@@")
    text = out[start + 1:] if start >= 0 else ""
    text = re.sub(r"^(@@ [^@\n]+ @@).*$", r"\1", text, flags=re.M)  # without git's guess at the section
    return text if len(text) <= MAX_DIFF_CHARS else text[:MAX_DIFF_CHARS] + "\n…"


def undo(vault: Vault, name: str, actor: str = "user") -> dict:
    """Take the last filing back: every note it touched is as before, the conversation is unfiled again
    (its transcript stays), and it is not filed again until the user asks. Returns the notes put back
    (`restored`) and the ones left alone because they changed since (`skipped`)."""
    with vault.lock, vault.transaction(actor, f"undo filing of {name}"):
        filing = find(vault, name)
        if filing is None:
            raise VaultError("this filing can't be undone: the brain's history doesn't have it")
        note = vault.resolve(name)
        if vault.entry(note).meta.get("filing_undone"):
            raise VaultError("this filing was undone already")
        git, restored, skipped, new_folders = vault.git, [], [], []
        for path, (before, after) in sorted(filing.spans.items()):
            old, new = git.blob(before, path), git.blob(after, path)
            if old == new or path == note:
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
        unfiled = git.blob(f"{filing.start}~1", note)  # the conversation's own note: a draft, not summarized
        if unfiled is not None:
            vault.restore(note, unfiled)
        for path in sorted(new_folders, key=lambda p: p.count("/"), reverse=True):
            folder = vault.abs(path).parent  # a folder the filing made goes when nothing else is in it
            if folder.is_dir() and [f.name for f in folder.iterdir()] == [INDEX]:
                vault.restore(path, None)
        vault.refresh_all()
        # A draft with no attempts left: the inbox watcher leaves it alone until it is saved again.
        vault.set_meta(name, status="draft", filing_since=None, ingest_attempts=MAX_ATTEMPTS, filing_undone=today())
        vault.sync_source_notes(name)
    return {"restored": restored, "skipped": skipped}
