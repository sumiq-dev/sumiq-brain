"""The miss log: notes an agent reached only through search (docs/DESIGN.md §8.2).

Navigation through the indexes is how things are meant to be found. When an agent opens a note that a
search turned up, and nothing it had read before pointed there (no index listed it, no note linked to
it), the brain's structure did not lead to that note. That is a miss. It is recorded with the search
words and the indexes the agent had read, as evidence of where summaries or folders fall short.

Nothing is asked of the agent: the tools notice it themselves (tools.py), for every client of the
brain. The librarian and the gardener are left out: they search to check for duplicates, not to find
answers. The log is kept in .brain/cache/misses.jsonl, outside the vault's history, so reading never
makes a commit.
"""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path

from .vault import Vault

KEPT = 1000        # records looked at, newest
PAUSE = 30 * 60.0  # seconds without a tool call after which a trail starts over


def _file(vault: Vault) -> Path:
    return vault.root / ".brain" / "cache" / "misses.jsonl"


def record(vault: Vault, miss: dict) -> None:
    """Append one miss. Never fails the read it belongs to (a vault that can't be written, a full disk)."""
    now = dt.datetime.now().astimezone()
    try:
        path = _file(vault)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": now.isoformat(timespec="seconds"), **miss}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def load(vault: Vault) -> list[dict]:
    """The recorded misses, oldest first."""
    try:
        lines = _file(vault).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-KEPT:]:
        try:
            miss = json.loads(line)
        except json.JSONDecodeError:
            continue  # a line cut short by a crash
        if isinstance(miss, dict) and isinstance(miss.get("note"), str):
            out.append(miss)
    return out


def summary(vault: Vault) -> list[dict]:
    """The misses per note, the most often missed first. `navigated` counts the times the agent had read
    indexes before it searched: those say something about the structure, the others only that the agent
    searched straight away. Notes that are gone (moved, removed) are left out."""
    entries = {e.path: e for e in vault.entries()}
    notes: dict[str, dict] = {}
    for miss in load(vault):
        entry = entries.get(miss["note"])
        if entry is None:
            continue
        tried = [t for t in miss.get("tried") or [] if isinstance(t, str)]
        row = notes.setdefault(miss["note"], {"note": miss["note"], "title": entry.title, "summary": entry.summary,
                                              "count": 0, "navigated": 0, "queries": [], "tried": [], "last": ""})
        row["count"] += 1
        row["navigated"] += 1 if tried else 0
        row["last"] = max(row["last"], str(miss.get("ts") or ""))
        query = str(miss.get("query") or "").strip()
        if query and query not in row["queries"]:
            row["queries"].append(query)
        for index in tried:
            if index not in row["tried"]:
                row["tried"].append(index)
    for row in notes.values():
        row["queries"], row["tried"] = row["queries"][-5:], row["tried"][:8]
    return sorted(notes.values(), key=lambda r: (-r["navigated"], -r["count"], r["note"]))


def dismiss(vault: Vault, note: str | None = None) -> int:
    """Forget the misses of one note, or all of them. Returns how many records went."""
    with vault.lock:
        path = _file(vault)
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return 0
        keep = []
        if note is not None:
            for line in lines:
                try:
                    if json.loads(line).get("note") == note:
                        continue
                except (json.JSONDecodeError, AttributeError):
                    continue
                keep.append(line)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("".join(f"{line}\n" for line in keep), encoding="utf-8")
        tmp.replace(path)
        return len(lines) - len(keep)


class Trail:
    """What one agent has come across while it works: the notes its reading pointed to, and the notes
    only a search turned up. Kept with the tool context, so one trail is one agent run (or one client)."""

    def __init__(self) -> None:
        self._seen: set[str] = set()      # read, listed in an index that was read, or linked from a note that was
        self._found: dict[str, str] = {}  # turned up by search and nothing else: note -> the search words
        self._indexes: list[str] = []     # the indexes read, in order
        self.quiet = False                # maintenance work (filing, gardening): nothing is recorded
        self.trace: Path | None = None    # a file every step is written to, for the question runner (questions.py)
        self._last = 0.0

    def _step(self, **step) -> None:
        if self.trace is None:
            return
        try:
            with open(self.trace, "a", encoding="utf-8") as f:
                f.write(json.dumps(step, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _tick(self) -> None:
        now = time.monotonic()
        if self._last and now - self._last > PAUSE:  # a client that stays connected: this is new work
            self._seen.clear()
            self._found.clear()
            self._indexes.clear()
        self._last = now

    def searched(self, query: str, hits: list[str]) -> None:
        self._tick()
        self._step(search=query, hits=hits)
        for path in hits:
            if path not in self._seen:
                self._found.setdefault(path, query)

    def opened(self, vault: Vault, actor: str, rel: str, index: bool = False) -> None:
        """The agent read `rel` (and with it the links it holds). A miss if only a search led there."""
        self._tick()
        query = None
        if rel not in self._seen:
            self._seen.add(rel)
            query = self._found.pop(rel, None)
            if query is not None and not self.quiet:
                record(vault, {"note": rel, "query": query, "actor": actor, "tried": list(self._indexes)})
        if index and rel not in self._indexes:
            self._indexes.append(rel)
        try:
            shows = [path for _, path in vault.outgoing(rel) if path]
        except Exception:
            shows = []  # a note that can't be parsed: nothing learned from it
        self._step(open=rel, index=index, by_search=query is not None, shows=shows)
        self._mark(shows)

    def saw(self, paths) -> None:
        """The agent was shown these notes by something it read."""
        paths = list(paths)
        self._step(shown=paths)
        self._mark(paths)

    def _mark(self, paths) -> None:
        for path in paths:
            self._seen.add(path)
            self._found.pop(path, None)
