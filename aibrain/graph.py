"""The brain as a graph, for drawing it: folders and notes as nodes, "contains" edges for the folder
tree and "link" edges for wikilinks between notes."""

from __future__ import annotations

from pathlib import PurePosixPath

from .vault import INDEX, Vault, VaultError

MAX_NODES = 2000


def _parent_index(path: str, known: set[str]) -> str | None:
    """The index of the nearest folder above a note (or above a folder's own index)."""
    p = PurePosixPath(path)
    folder = p.parent.parent if p.name == INDEX else p.parent
    while True:
        candidate = INDEX if str(folder) == "." else f"{folder}/{INDEX}"
        if candidate in known and candidate != path:
            return candidate
        if str(folder) == ".":
            return None
        folder = folder.parent


def build_graph(vault: Vault, limit: int = MAX_NODES) -> dict:
    """Nodes and edges of the whole vault. Above `limit` notes, folders are kept and the most recently
    updated notes fill the rest; `total` says how many there are."""
    with vault.lock:
        entries = [e for e in vault.entries() if e.error is None]
        total = len(entries)
        is_folder = lambda e: PurePosixPath(e.path).name == INDEX  # noqa: E731
        if total > limit:
            folders = [e for e in entries if is_folder(e)]
            notes = sorted((e for e in entries if not is_folder(e)),
                           key=lambda e: str(e.meta.get("updated") or ""), reverse=True)
            entries = (folders + notes)[:limit]
        known = {e.path for e in entries}
        parents = {e.path: _parent_index(e.path, known) for e in entries}

        nodes, edges, seen = [], [], set()
        for e in sorted(entries, key=lambda e: e.path):
            parts = PurePosixPath(e.path).parts
            kind = "root" if e.path == INDEX else "folder" if is_folder(e) else "note"
            nodes.append({
                "id": e.path, "kind": kind, "title": e.title, "summary": e.summary,
                "type": str(e.meta.get("type") or ""), "status": str(e.meta.get("status") or ""),
                "updated": str(e.meta.get("updated") or ""),
                "area": parts[0] if len(parts) > 1 else "", "parent": parents[e.path],
            })
            if parents[e.path]:
                edges.append({"source": parents[e.path], "target": e.path, "kind": "contains"})
        for e in entries:
            for link in e.links:
                target = vault.resolve_link(link.target)
                if target is None or target == e.path or target not in known:
                    continue
                # An index lists its children and a note may point at its folder: the tree shows that already.
                if parents.get(target) == e.path or parents.get(e.path) == target:
                    continue
                pair = (min(e.path, target), max(e.path, target))
                if pair not in seen:
                    seen.add(pair)
                    edges.append({"source": e.path, "target": target, "kind": "link"})
        return {"nodes": nodes, "edges": edges, "total": total, "truncated": total > len(nodes)}


def read_note(vault: Vault, ref: str) -> dict:
    """One note for the detail panel: its text without the frontmatter. `ref` is a note's path, or what
    a wikilink says: a note's name, or a folder's path (its index)."""
    with vault.lock:
        vault.entries()  # pick up edits made outside the app
        path = vault.resolve(ref)
        entry = vault.entry(path)  # only registered notes: no other file can be read through this
        if entry.error:
            raise VaultError(f"'{path}' can't be read: {entry.error}")
        return {"id": path, "title": entry.title, "summary": entry.summary, "body": vault.load(path).body,
                "type": str(entry.meta.get("type") or ""), "updated": str(entry.meta.get("updated") or "")}
