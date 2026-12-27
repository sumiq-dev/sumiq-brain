"use client";

// Organized 3-pane folder & note workspace for the Brain view:
// Left: collapsible folder tree with per-area color dots and recursive counts.
// Middle: searchable, sortable note cards with summaries, dates, and subfolder pills.
// Right: live note reader with clickable links, back navigation, and "Show on map".

import { useEffect, useMemo, useState } from "react";
import { api, Note } from "@/lib/api";
import { areaSlot, BrainGraph, GraphNode, linked, matches, resolveNote } from "@/lib/graph";
import { Markdown, NoteLinks } from "./Notes";

type SortKey = "updated" | "title" | "links";

const pad = (n: number) => String(n).padStart(2, "0");
const kindOf = (n: GraphNode) => (n.kind === "note" ? n.type || "note" : n.kind === "root" ? "brain" : "folder");

export function BrainBrowser({
  graph,
  initialFolder,
  initialNote,
  onShowOnMap,
  onSync,
  onGarden,
}: {
  graph: BrainGraph;
  initialFolder: string | null; // folder index id, or null for All notes
  initialNote: string | null; // note id to open initially
  onShowOnMap: (id: string) => void;
  onSync: () => void;
  onGarden: () => void;
}) {
  const byId = useMemo(() => new Map(graph.nodes.map((n) => [n.id, n])), [graph]);
  const root = useMemo(() => graph.nodes.find((n) => n.kind === "root") ?? null, [graph]);

  const linkCounts = useMemo(() => {
    const m = new Map<string, number>();
    for (const e of graph.edges) {
      if (e.kind !== "link") continue;
      m.set(e.source, (m.get(e.source) ?? 0) + 1);
      m.set(e.target, (m.get(e.target) ?? 0) + 1);
    }
    return m;
  }, [graph]);

  // Direct child folders per parent id, ordered by canonical area slot then title.
  const childFolders = useMemo(() => {
    const m = new Map<string, GraphNode[]>();
    for (const n of graph.nodes) {
      if (n.kind !== "folder" || !n.parent) continue;
      m.set(n.parent, [...(m.get(n.parent) ?? []), n]);
    }
    for (const list of m.values()) {
      list.sort(
        (a, b) =>
          (areaSlot(a.area) || 99) - (areaSlot(b.area) || 99) ||
          a.title.localeCompare(b.title) ||
          a.id.localeCompare(b.id),
      );
    }
    return m;
  }, [graph]);

  // Recursive note counts per folder id.
  const subtreeCounts = useMemo(() => {
    const directNotes = new Map<string, number>();
    for (const n of graph.nodes) {
      if (n.kind === "note" && n.parent) directNotes.set(n.parent, (directNotes.get(n.parent) ?? 0) + 1);
    }
    const memo = new Map<string, number>();
    const count = (fid: string): number => {
      const hit = memo.get(fid);
      if (hit !== undefined) return hit;
      let total = directNotes.get(fid) ?? 0;
      for (const sub of childFolders.get(fid) ?? []) total += count(sub.id);
      memo.set(fid, total);
      return total;
    };
    for (const n of graph.nodes) if (n.kind !== "note") count(n.id);
    return memo;
  }, [graph, childFolders]);

  // All descendant folder ids (including self) for filtering notes inside a folder.
  const descendants = useMemo(() => {
    const collect = (fid: string, acc: Set<string>) => {
      acc.add(fid);
      for (const sub of childFolders.get(fid) ?? []) collect(sub.id, acc);
    };
    const m = new Map<string, Set<string>>();
    for (const n of graph.nodes) {
      if (n.kind !== "note") {
        const set = new Set<string>();
        collect(n.id, set);
        m.set(n.id, set);
      }
    }
    return m;
  }, [graph, childFolders]);

  const [folder, setFolder] = useState<string | null>(initialFolder);
  const [recentOnly, setRecentOnly] = useState(false);
  const [expanded, setExpanded] = useState<Set<string>>(() => {
    const init = new Set<string>();
    if (root) {
      for (const top of childFolders.get(root.id) ?? []) {
        if ((childFolders.get(top.id) ?? []).length > 0 && (subtreeCounts.get(top.id) ?? 0) > 0) init.add(top.id);
      }
    }
    if (initialFolder) {
      let cur: string | null = initialFolder;
      while (cur) {
        init.add(cur);
        cur = byId.get(cur)?.parent ?? null;
      }
    }
    return init;
  });
  const [filter, setFilter] = useState("");
  const [sort, setSort] = useState<SortKey>("updated");
  const [history, setHistory] = useState<string[]>(initialNote ? [initialNote] : []);
  const [noteBody, setNoteBody] = useState<Note | null>(null);

  const activeNoteId = history.length ? history[history.length - 1] : null;
  const activeNote = activeNoteId ? (byId.get(activeNoteId) ?? null) : null;

  useEffect(() => {
    if (!activeNoteId) {
      setNoteBody(null);
      return;
    }
    let alive = true;
    setNoteBody(null);
    api
      .note(activeNoteId)
      .then((n) => alive && setNoteBody(n))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [activeNoteId]);

  const openNote = (id: string, push = true) => {
    const node = byId.get(id);
    if (!node) return;
    if (node.kind === "folder") {
      setFolder(node.id);
      setRecentOnly(false);
      return;
    }
    setHistory((prev) => (push ? [...prev.filter((x) => x !== id), id] : [id]));
  };

  const toggleExpand = (fid: string) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(fid)) next.delete(fid);
      else next.add(fid);
      return next;
    });
  };

  const breadcrumbs = useMemo(() => {
    const chain: GraphNode[] = [];
    let cur = folder ? byId.get(folder) : null;
    while (cur && cur.kind === "folder") {
      chain.unshift(cur);
      cur = cur.parent ? byId.get(cur.parent) : null;
    }
    return chain;
  }, [folder, byId]);

  const visibleNotes = useMemo(() => {
    const allowed = folder ? descendants.get(folder) : null;
    const list = graph.nodes.filter((n) => {
      if (n.kind !== "note") return false;
      if (allowed && (!n.parent || !allowed.has(n.parent))) return false;
      if (filter.trim() && !matches(n, filter)) return false;
      return true;
    });
    const effSort: SortKey = recentOnly ? "updated" : sort;
    list.sort((a, b) => {
      if (effSort === "title") return a.title.localeCompare(b.title);
      if (effSort === "links") {
        return (linkCounts.get(b.id) ?? 0) - (linkCounts.get(a.id) ?? 0) || a.title.localeCompare(b.title);
      }
      return b.updated.localeCompare(a.updated) || a.title.localeCompare(b.title);
    });
    return recentOnly ? list.slice(0, 25) : list;
  }, [graph, folder, descendants, filter, sort, recentOnly, linkCounts]);

  const currentFolder = folder ? (byId.get(folder) ?? null) : null;
  const subFolders = folder ? (childFolders.get(folder) ?? []) : [];
  const totalNotes = useMemo(() => graph.nodes.filter((n) => n.kind === "note").length, [graph]);
  const topFolders = root ? (childFolders.get(root.id) ?? []) : [];

  const renderTree = (folders: GraphNode[], depth: number) =>
    folders.map((f) => {
      const subs = childFolders.get(f.id) ?? [];
      const isOpen = expanded.has(f.id);
      const count = subtreeCounts.get(f.id) ?? 0;
      const active = !recentOnly && folder === f.id;
      return (
        <div key={f.id} className="br-branch">
          <div className={`br-tree-row${active ? " is-active" : ""}`} style={{ paddingLeft: 8 + depth * 14 }}>
            {subs.length > 0 ? (
              <button
                type="button"
                className="br-caret"
                aria-label={`${isOpen ? "Collapse" : "Expand"} ${f.title}`}
                aria-expanded={isOpen}
                onClick={() => toggleExpand(f.id)}
              >
                {isOpen ? "▾" : "▸"}
              </button>
            ) : (
              <span className="br-caret-gap" aria-hidden />
            )}
            <button
              type="button"
              className="br-tree-btn"
              onClick={() => {
                setFolder(f.id);
                setRecentOnly(false);
                if (subs.length > 0 && !isOpen) toggleExpand(f.id);
              }}
            >
              <span className="area-dot" data-area={areaSlot(f.area)} aria-hidden />
              <span className="br-tree-label">{f.title}</span>
              <span className="br-count">{pad(count)}</span>
            </button>
          </div>
          {subs.length > 0 && isOpen && <div className="br-children">{renderTree(subs, depth + 1)}</div>}
        </div>
      );
    });

  const activeLinks = activeNote ? linked(graph, activeNote.id) : { to: [], from: [] };
  const titleOf = (id: string) => byId.get(id)?.title ?? id;

  return (
    <div className="br-shell">
      <aside className="br-tree" aria-label="Vault folders">
        <div className="br-tree-scroll">
          <div className="br-section-label">Library</div>
          <button
            type="button"
            className={`br-quick${!folder && !recentOnly ? " is-active" : ""}`}
            onClick={() => {
              setFolder(null);
              setRecentOnly(false);
            }}
          >
            <span>All notes</span>
            <span className="br-count">{pad(totalNotes)}</span>
          </button>
          <button
            type="button"
            className={`br-quick${recentOnly ? " is-active" : ""}`}
            onClick={() => {
              setFolder(null);
              setRecentOnly(true);
            }}
          >
            <span>Recently updated</span>
            <span className="br-count">{pad(Math.min(25, totalNotes))}</span>
          </button>

          <div className="br-section-label" style={{ marginTop: 14 }}>
            Folders
          </div>
          {renderTree(topFolders, 0)}
        </div>

        <div className="br-tree-foot">
          <button type="button" className="hud-btn-text" onClick={onSync}>
            ↻ Sync
          </button>
          <button type="button" className="hud-btn-text" onClick={onGarden}>
            ❋ Gardener
          </button>
        </div>
      </aside>

      <section className="br-list" aria-label="Notes list">
        <div className="br-list-head">
          <div className="br-crumbs">
            <button
              type="button"
              className="br-crumb"
              onClick={() => {
                setFolder(null);
                setRecentOnly(false);
              }}
            >
              {recentOnly ? "Recent" : "All notes"}
            </button>
            {breadcrumbs.map((b) => (
              <span key={b.id} className="br-crumb-sep">
                <span>/</span>
                <button type="button" className="br-crumb" onClick={() => setFolder(b.id)}>
                  {b.title}
                </button>
              </span>
            ))}
          </div>
          {currentFolder?.summary && <p className="br-folder-summary">{currentFolder.summary}</p>}
          {subFolders.length > 0 && (
            <div className="br-subchips">
              {subFolders.map((sf) => (
                <button
                  key={sf.id}
                  type="button"
                  className="br-subchip"
                  onClick={() => {
                    setFolder(sf.id);
                    setExpanded((prev) => new Set(prev).add(sf.id));
                  }}
                >
                  <span className="area-dot" data-area={areaSlot(sf.area)} aria-hidden />
                  <span>{sf.title}</span>
                  <span className="br-subchip-n">{subtreeCounts.get(sf.id) ?? 0}</span>
                </button>
              ))}
            </div>
          )}
          <div className="br-controls">
            <input
              className="hud-field"
              type="search"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder={currentFolder ? `Filter in ${currentFolder.title}…` : "Filter notes…"}
              aria-label="Filter notes"
            />
            {!recentOnly && (
              <select
                className="br-sort"
                aria-label="Sort notes"
                value={sort}
                onChange={(e) => setSort(e.target.value as SortKey)}
              >
                <option value="updated">Updated</option>
                <option value="title">A–Z</option>
                <option value="links">Most linked</option>
              </select>
            )}
          </div>
        </div>

        <div className="br-list-scroll">
          {visibleNotes.length === 0 ? (
            <p className="br-empty">{filter.trim() ? "No notes match this filter." : "No notes in this folder yet."}</p>
          ) : (
            visibleNotes.map((n) => {
              const lc = linkCounts.get(n.id) ?? 0;
              const parentTitle = n.parent ? byId.get(n.parent)?.title : null;
              return (
                <button
                  key={n.id}
                  type="button"
                  className={`br-card${activeNoteId === n.id ? " is-active" : ""}`}
                  onClick={() => openNote(n.id, false)}
                >
                  <div className="br-card-top">
                    <span className="area-dot" data-area={areaSlot(n.area)} aria-hidden />
                    <span className="br-card-title">{n.title}</span>
                    {n.status && n.status !== "current" && <span className="br-status">{n.status}</span>}
                  </div>
                  {n.summary && <p className="br-card-summary">{n.summary}</p>}
                  <div className="br-card-meta">
                    {(!folder || recentOnly) && parentTitle && <span>{parentTitle}</span>}
                    {n.updated && <span>{n.updated}</span>}
                    {lc > 0 && (
                      <span>
                        {lc} {lc === 1 ? "link" : "links"}
                      </span>
                    )}
                  </div>
                </button>
              );
            })
          )}
        </div>
      </section>

      <main className="br-reader" aria-label="Note reader">
        {activeNote ? (
          <article className="br-article" key={activeNote.id}>
            <div className="br-reader-bar">
              {history.length > 1 && (
                <button type="button" className="hud-btn-text" onClick={() => setHistory((prev) => prev.slice(0, -1))}>
                  ← Back
                </button>
              )}
              <span className="br-path">{activeNote.id}</span>
              <button type="button" className="hud-btn-text br-map-btn" onClick={() => onShowOnMap(activeNote.id)}>
                Show on 3D map →
              </button>
            </div>

            <h2>{activeNote.title}</h2>
            {activeNote.summary && <p className="hud-summary">{activeNote.summary}</p>}

            <dl className="hud-facts">
              <dt>Area</dt>
              <dd className="br-area-val">
                <span className="area-dot" data-area={areaSlot(activeNote.area)} aria-hidden />
                {activeNote.area || "root"}
              </dd>
              <dt>Type</dt>
              <dd>{kindOf(activeNote)}</dd>
              <dt>Updated</dt>
              <dd>{activeNote.updated || "—"}</dd>
              <dt>Links</dt>
              <dd>
                {pad(activeLinks.to.length)} out · {pad(activeLinks.from.length)} in
              </dd>
            </dl>

            {activeLinks.to.length > 0 && (
              <div>
                <div className="hud-bracket">Links to</div>
                <div className="hud-tagrow">
                  {activeLinks.to.map((id) => (
                    <button key={id} type="button" className="hud-tag" onClick={() => openNote(id, true)}>
                      {titleOf(id)}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {activeLinks.from.length > 0 && (
              <div>
                <div className="hud-bracket">Linked from</div>
                <div className="hud-tagrow">
                  {activeLinks.from.map((id) => (
                    <button key={id} type="button" className="hud-tag" onClick={() => openNote(id, true)}>
                      {titleOf(id)}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="hud-body">
              {noteBody ? (
                <NoteLinks
                  value={(target) => {
                    const id = resolveNote(graph, target);
                    if (id) openNote(id, true);
                  }}
                >
                  <Markdown text={noteBody.body} />
                </NoteLinks>
              ) : (
                <span className="hud-hint">Reading…</span>
              )}
            </div>
          </article>
        ) : (
          <div className="br-empty-reader">
            <div className="br-empty-inner">
              <span className="hud-status">
                {currentFolder ? currentFolder.title : `${totalNotes} notes organized in ${topFolders.length} areas`}
              </span>
              <h2>{currentFolder ? currentFolder.title : "Browse your brain"}</h2>
              <p className="hud-summary">
                {currentFolder?.summary ||
                  "Select a note on the left to read it here with its summary, links, and backlinks, or jump to its cluster on the 3D map."}
              </p>
              {currentFolder && (
                <button type="button" className="hud-btn-text" onClick={() => onShowOnMap(currentFolder.id)}>
                  Show folder on 3D map →
                </button>
              )}
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
