"""Fallback full-text search backed by a rebuildable SQLite FTS5 cache in `.brain/cache/search.sqlite`.

Navigation through folder indexes is the primary way to find things; search is for when navigation
dead-ends. The index uses SQLite FTS5 (`porter unicode61 remove_diacritics 2`) for whole-word and
stemmed matching with BM25 ranking, synced incrementally by file mtime/size/inode. Deleting the cache
file simply rebuilds it on the next search; if the cache path isn't writable, search falls back to an
in-memory SQLite index automatically.
"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import markdown as md
from .privacy import is_local_only
from .vault import CONTENT_STEMS, INDEX, Vault

WORD_RE = re.compile(r"\w+", re.UNICODE)
SCHEMA_VERSION = "1"
CACHE_FILE = "search.sqlite"

SCHEMA_SQL = """
CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE docs (
    rel TEXT PRIMARY KEY,
    note TEXT NOT NULL,
    is_content INTEGER NOT NULL,
    is_index INTEGER NOT NULL,
    status TEXT NOT NULL,
    local_only INTEGER NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    tags TEXT NOT NULL,
    body TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    size INTEGER NOT NULL,
    ino INTEGER NOT NULL,
    meta_sig TEXT NOT NULL
);
CREATE VIRTUAL TABLE docs_fts USING fts5(
    title,
    summary,
    tags,
    body,
    content='docs',
    content_rowid='rowid',
    tokenize='porter unicode61 remove_diacritics 2'
);
CREATE TRIGGER docs_ai AFTER INSERT ON docs BEGIN
    INSERT INTO docs_fts(rowid, title, summary, tags, body)
    VALUES (new.rowid, new.title, new.summary, new.tags, new.body);
END;
CREATE TRIGGER docs_ad AFTER DELETE ON docs BEGIN
    INSERT INTO docs_fts(docs_fts, rowid, title, summary, tags, body)
    VALUES ('delete', old.rowid, old.title, old.summary, old.tags, old.body);
END;
CREATE TRIGGER docs_au AFTER UPDATE ON docs BEGIN
    INSERT INTO docs_fts(docs_fts, rowid, title, summary, tags, body)
    VALUES ('delete', old.rowid, old.title, old.summary, old.tags, old.body);
    INSERT INTO docs_fts(rowid, title, summary, tags, body)
    VALUES (new.rowid, new.title, new.summary, new.tags, new.body);
END;
"""


@dataclass
class Hit:
    path: str          # the note to open (for extracted text: its source note)
    title: str
    summary: str
    score: float
    snippet: str
    in_source_text: bool = False


def cache_path(vault: Vault) -> Path:
    return vault.root / ".brain" / "cache" / CACHE_FILE


def _terms(query: str) -> list[str]:
    return [t for t in WORD_RE.findall(query.lower()) if len(t) > 1]


def _term_pattern(term: str) -> re.Pattern[str]:
    stem = term[:-1] if len(term) > 4 and term.endswith("s") else term
    return re.compile(rf"\b{re.escape(stem)}", re.UNICODE)


def _snippet(text: str, terms: list[str], width: int = 200) -> str:
    lower = text.lower()
    positions: list[int] = []
    for t in terms:
        m = _term_pattern(t).search(lower)
        if m:
            positions.append(m.start())
    if not positions:
        positions = [lower.find(t) for t in terms if lower.find(t) >= 0]
    if not positions:
        return " ".join(text.split())[:width]
    start = max(0, min(positions) - width // 3)
    snippet = " ".join(text[start:start + width].split())
    return ("…" if start > 0 else "") + snippet + "…"


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    conn.execute("INSERT INTO meta(key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
    conn.commit()


def _schema_ok(conn: sqlite3.Connection) -> bool:
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        if not row or row[0] != SCHEMA_VERSION:
            return False
        conn.execute("SELECT rel FROM docs LIMIT 0")
        conn.execute("SELECT rowid FROM docs_fts LIMIT 0")
        return True
    except sqlite3.Error:
        return False


def _remove_db_files(path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        with contextlib.suppress(OSError):
            Path(f"{path}{suffix}").unlink(missing_ok=True)


def _open_db(vault: Vault) -> sqlite3.Connection:
    path = cache_path(vault)
    for attempt in range(2):
        conn: sqlite3.Connection | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(path), timeout=10.0)
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            if _schema_ok(conn):
                return conn
            conn.close()
            conn = None
            _remove_db_files(path)
            conn = sqlite3.connect(str(path), timeout=10.0)
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            _init_schema(conn)
            return conn
        except (sqlite3.Error, OSError):
            if conn is not None:
                with contextlib.suppress(sqlite3.Error):
                    conn.close()
            if attempt == 0:
                _remove_db_files(path)
            else:
                mem = sqlite3.connect(":memory:")
                _init_schema(mem)
                return mem
    mem = sqlite3.connect(":memory:")
    _init_schema(mem)
    return mem


def _tags_text(meta: dict) -> str:
    tags = meta.get("tags")
    if isinstance(tags, list):
        return " ".join(str(t) for t in tags if t)
    return str(tags or "")


def _sync(conn: sqlite3.Connection, vault: Vault) -> None:
    """Incrementally sync vault markdown files (notes + source/transcript text) into SQLite."""
    vault._fresh()
    existing = {
        row[0]: (row[1], row[2], row[3], row[4])
        for row in conn.execute("SELECT rel, mtime_ns, size, ino, meta_sig FROM docs")
    }
    seen: set[str] = set()
    upserts: list[tuple] = []

    for rel, full, (mtime_ns, size, ino) in vault._walk_markdown(include_content=True):
        seen.add(rel)
        is_content = PurePosixPath(rel).stem in CONTENT_STEMS
        if is_content:
            folder = PurePosixPath(rel).parent
            note = f"{folder}/{folder.name}.md"
            parent_meta = vault._entries[note].meta if note in vault._entries else {}
            title = str(parent_meta.get("title") or PurePosixPath(note).stem)
            summary = str(parent_meta.get("summary") or "")
            tags = _tags_text(parent_meta)
            status = str(parent_meta.get("status") or "")
            local_only = 1 if parent_meta.get("local_only") else 0
            meta_sig = json.dumps([title, summary, tags, status, local_only], ensure_ascii=False)
        else:
            note = rel
            meta_sig = ""

        if existing.get(rel) == (mtime_ns, size, ino, meta_sig):
            continue

        try:
            text = full.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            seen.discard(rel)
            continue

        if is_content:
            body = text
        else:
            try:
                doc = md.parse(text)
            except md.FormatError:
                seen.discard(rel)
                continue
            meta, body = doc.meta, doc.body
            title = str(meta.get("title") or PurePosixPath(note).stem)
            summary = str(meta.get("summary") or "")
            tags = _tags_text(meta)
            status = str(meta.get("status") or "")
            local_only = 1 if meta.get("local_only") else 0

        is_index = 1 if PurePosixPath(note).name == INDEX else 0
        upserts.append((rel, note, int(is_content), is_index, status, local_only,
                        title, summary, tags, body, mtime_ns, size, ino, meta_sig))

    removed = [rel for rel in existing if rel not in seen]
    if not removed and not upserts:
        return

    with conn:
        if removed:
            conn.executemany("DELETE FROM docs WHERE rel = ?", [(r,) for r in removed])
        if upserts:
            conn.executemany(
                """
                INSERT INTO docs (
                    rel, note, is_content, is_index, status, local_only,
                    title, summary, tags, body, mtime_ns, size, ino, meta_sig
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(rel) DO UPDATE SET
                    note = excluded.note,
                    is_content = excluded.is_content,
                    is_index = excluded.is_index,
                    status = excluded.status,
                    local_only = excluded.local_only,
                    title = excluded.title,
                    summary = excluded.summary,
                    tags = excluded.tags,
                    body = excluded.body,
                    mtime_ns = excluded.mtime_ns,
                    size = excluded.size,
                    ino = excluded.ino,
                    meta_sig = excluded.meta_sig
                """,
                upserts,
            )


def _fts_query(terms: list[str]) -> str:
    return " OR ".join(f'"{t}"' for t in terms)


def search(vault: Vault, query: str, scope: str = ".", limit: int = 10,
           blocked_paths: list[str] | tuple[str, ...] = ()) -> list[Hit]:
    terms = _terms(query)
    if not terms or limit <= 0:
        return []
    scope = vault.norm(scope)
    if blocked_paths and is_local_only(scope, blocked_paths):
        return []

    phrase = " ".join(terms)
    phrase_re = re.compile(rf"\b{re.escape(phrase)}\b", re.UNICODE) if len(terms) > 1 else None
    term_res = [_term_pattern(t) for t in terms]
    fts_expr = _fts_query(terms)

    conn = _open_db(vault)
    try:
        try:
            _sync(conn, vault)
        except sqlite3.DatabaseError:
            # Corrupted cache mid-run: rebuild in-memory for this query and wipe on disk.
            conn.close()
            _remove_db_files(cache_path(vault))
            conn = _open_db(vault)
            _sync(conn, vault)

        sql = [
            "SELECT d.rel, d.note, d.is_content, d.is_index, d.status, d.local_only,",
            "       d.title, d.summary, d.tags, d.body,",
            "       bm25(docs_fts, 8.0, 5.0, 3.0, 1.0) AS rank",
            "FROM docs_fts JOIN docs d ON d.rowid = docs_fts.rowid",
            "WHERE docs_fts MATCH ?",
        ]
        params: list = [fts_expr]
        if scope != ".":
            sql.append("AND (d.rel = ? OR d.rel LIKE ?)")
            params.extend([scope, f"{scope}/%"])
        if blocked_paths:
            sql.append("AND d.local_only = 0")
        sql.append("ORDER BY rank ASC LIMIT ?")
        params.append(max(limit * 8, 80))

        try:
            rows = conn.execute("\n".join(sql), params).fetchall()
        except sqlite3.OperationalError:
            return []
    finally:
        conn.close()

    hits: dict[str, Hit] = {}
    for rel, note, is_content, is_index, status, local_only, title, summary, tags, body, rank in rows:
        if blocked_paths and (local_only or is_local_only(rel, blocked_paths) or is_local_only(note, blocked_paths)):
            continue
        haystack = f"{title}\n{summary}\n{tags}\n{body}".lower()
        base = max(0.01, -float(rank))
        matched = max(1, sum(1 for rx in term_res if rx.search(haystack)))
        score = base * (matched / len(terms))
        if phrase_re and phrase_re.search(haystack):
            score *= 1.5
        if is_content:
            score *= 0.6                       # notes outrank raw source text
        if is_index:
            score *= 0.5                       # indexes are for navigating, not answers
        if status == "outdated":
            score *= 0.5

        hit = Hit(note, title, summary, round(score, 2), _snippet(body, terms), bool(is_content))
        if note not in hits or hits[note].score < hit.score:
            hits[note] = hit

    return sorted(hits.values(), key=lambda h: (-h.score, h.path))[:limit]
