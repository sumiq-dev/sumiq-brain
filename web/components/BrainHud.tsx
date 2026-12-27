"use client";

// The Brain view: the vault as a constellation in space (BrainScene), with readouts at the margins.
// Notes can be reached without the mouse through the index, the search results and a folder's notes.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, Note } from "@/lib/api";
import {
  areaSlot,
  BrainGraph as Graph,
  counts,
  GraphNode,
  linked,
  matches,
  neighborhood,
  resolveNote,
} from "@/lib/graph";
import { layout3d } from "@/lib/graph3d";
import { scramble } from "@/lib/motion";
import { BrainBrowser } from "./BrainBrowser";
import { BrainLoader } from "./BrainLoader";
import { BrainScene, type SceneHandle } from "./BrainScene";
import { Clock } from "./Clock";
import { GardenerDialog } from "./Gardener";
import { Mark } from "./Mark";
import { Markdown, NoteLinks } from "./Notes";
import { ThemeToggle } from "./ThemeToggle";
import "./hud.css";

const ZOOMS = [1, 1.7, 2.9, 4.8];
const pad = (n: number) => String(n).padStart(2, "0");
const kindOf = (n: GraphNode) => (n.kind === "note" ? n.type || "note" : n.kind === "root" ? "brain" : "folder");

/** Text that scrambles into place whenever it changes. */
function Decode({ text }: { text: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => (ref.current ? scramble(ref.current, text) : undefined), [text]);
  return <span ref={ref} aria-label={text} />;
}

function NoteSheet({
  graph,
  node,
  onSelect,
  onClose,
}: {
  graph: Graph;
  node: GraphNode;
  onSelect: (id: string) => void;
  onClose: () => void;
}) {
  const [note, setNote] = useState<Note | null>(null);
  useEffect(() => {
    let current = true;
    setNote(null);
    api
      .note(node.id)
      .then((n) => current && setNote(n))
      .catch(() => {});
    return () => {
      current = false;
    };
  }, [node.id]);
  const title = (id: string) => graph.nodes.find((n) => n.id === id)?.title ?? id;
  const links = linked(graph, node.id);
  const tags = (label: string, ids: string[]) =>
    ids.length > 0 && (
      <div>
        <div className="hud-bracket">{label}</div>
        <div className="hud-tagrow">
          {ids.map((id) => (
            <button key={id} className="hud-tag" onClick={() => onSelect(id)}>
              {title(id)}
            </button>
          ))}
        </div>
      </div>
    );
  return (
    <>
      <div className="hud-veil" />
      <article className="hud-note" key={node.id}>
        <div>
          <button className="hud-btn-text" onClick={onClose}>
            ← To map
          </button>
          <h2>{node.title}</h2>
          {node.summary && <p className="hud-summary">{node.summary}</p>}
        </div>
        <dl className="hud-facts">
          <dt>Path</dt>
          <dd>{node.id}</dd>
          <dt>Type</dt>
          <dd>{kindOf(node)}</dd>
          <dt>Updated</dt>
          <dd>{node.updated || "—"}</dd>
          <dt>Links</dt>
          <dd>
            {pad(links.to.length)} out · {pad(links.from.length)} in
          </dd>
        </dl>
        {tags("Links to", links.to)}
        {tags("Linked from", links.from)}
        <div>
          <div className="hud-bracket">Note</div>
          <div className="hud-body">
            {note ? (
              // A link in the note's text goes to that note, when the map has it.
              <NoteLinks
                value={(target) => {
                  const id = resolveNote(graph, target);
                  if (id) onSelect(id);
                }}
              >
                <Markdown text={note.body} />
              </NoteLinks>
            ) : (
              <span className="hud-hint">Reading_</span>
            )}
          </div>
        </div>
      </article>
    </>
  );
}

export function BrainHud({
  onFail,
  onChat,
  open,
  forcedMode,
  skipLoader,
}: {
  onFail: (e: unknown) => void;
  onChat: () => void;
  open?: string | null; // a note to start on, opened for reading (its path or name)
  forcedMode?: "map" | "folders" | null;
  skipLoader?: boolean;
}) {
  const [graph, setGraph] = useState<Graph | null>(null);
  const [entered, setEntered] = useState(Boolean(skipLoader));
  const [mode, setMode] = useState<"map" | "folders">(() => {
    if (forcedMode) return forcedMode;
    if (typeof window === "undefined") return "map";
    return new URLSearchParams(window.location.search).get("mode") === "folders" ? "folders" : "map";
  });
  const [showLinks, setShowLinks] = useState(true);
  const [indexCollapsed, setIndexCollapsed] = useState(false);
  const [browseFolder, setBrowseFolder] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const [hover, setHover] = useState<string | null>(null);
  const [area, setArea] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [zoomK, setZoomK] = useState(1);
  const [pointer, setPointer] = useState({ x: 0.5, y: 0.5 });
  const [calloutTop, setCalloutTop] = useState(0);
  const [narrow, setNarrow] = useState(false);
  const [gardening, setGardening] = useState(false); // the gardener's window is open
  const scene = useRef<SceneHandle>(null);
  const calloutBox = useRef<HTMLDivElement>(null);

  const refresh = useCallback(() => api.graph().then(setGraph).catch(onFail), [onFail]);
  useEffect(() => {
    refresh();
  }, [refresh]);
  useEffect(() => {
    try {
      if (localStorage.getItem("sumiq-brain-index-collapsed") === "1") setIndexCollapsed(true);
    } catch {
      // ignore storage errors
    }
  }, []);
  const toggleIndexCollapsed = () => {
    setIndexCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem("sumiq-brain-index-collapsed", next ? "1" : "0");
      } catch {
        // ignore storage errors
      }
      return next;
    });
  };
  useEffect(() => {
    if (forcedMode) setMode(forcedMode);
  }, [forcedMode]);
  useEffect(() => {
    if (skipLoader) setEntered(true);
  }, [skipLoader]);
  useEffect(() => {
    const id = graph && open ? resolveNote(graph, open) : null;
    if (!id) return;
    setSelected(id);
    setReading(true);
  }, [graph, open]);
  useEffect(() => {
    const query = matchMedia("(max-width: 767px)");
    const update = () => setNarrow(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);

  // The callout is docked bottom-left; its top edge is where the leader line from the point ends.
  // Measured whenever it changes height (the title decodes in, fonts load, the window resizes).
  useEffect(() => {
    const el = calloutBox.current;
    if (!el) {
      setCalloutTop(0);
      return;
    }
    const measure = () => setCalloutTop(el.offsetTop);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [selected, reading, graph, entered]);

  const space = useMemo(() => (graph ? layout3d(graph) : null), [graph]);
  const active = hover ?? selected;
  const near = useMemo(() => (graph && active ? neighborhood(graph, active) : null), [graph, active]);
  const searching = query.trim() !== "";
  const hits = useMemo(
    () => (space && searching ? space.nodes.filter((n) => matches(n, query)) : []),
    [space, searching, query],
  );
  const focus = useMemo<Set<string> | null>(() => {
    if (!space) return null;
    if (near) return near;
    if (area) return new Set(space.nodes.filter((n) => n.area === area).map((n) => n.id));
    return searching ? new Set(hits.map((n) => n.id)) : null;
  }, [space, near, area, searching, hits]);
  const labelled = useMemo(() => {
    const ids = new Set<string>();
    if (!space) return ids;
    for (const n of space.nodes) if (n.kind !== "note") ids.add(n.id);
    for (const id of near ?? []) ids.add(id);
    if (searching && hits.length <= 30) for (const n of hits) ids.add(n.id);
    return ids;
  }, [space, near, searching, hits]);

  const loader = !entered && <BrainLoader ready={!!graph} onDone={() => setEntered(true)} />;
  if (!graph || !space) return <div className="hud">{loader}</div>;

  const total = counts(graph);
  const root = graph.nodes.find((n) => n.kind === "root");
  const vault = root?.title ?? "brain";
  const areas = graph.nodes
    .filter((n) => n.kind === "folder" && n.parent === root?.id)
    .sort((a, b) => (areaSlot(a.area) || 99) - (areaSlot(b.area) || 99));
  const inArea = (a: string) => graph.nodes.filter((n) => n.kind === "note" && n.area === a).length;
  const selectedNode = selected ? space.byId.get(selected) : null;
  // What a folder holds, the most recently changed first.
  const inside = selected
    ? graph.nodes
        .filter((n) => n.parent === selected)
        .sort((a, b) => b.updated.localeCompare(a.updated) || a.title.localeCompare(b.title))
    : [];
  const level = ZOOMS.reduce((best, z, i) => (Math.abs(z - zoomK) < Math.abs(ZOOMS[best] - zoomK) ? i : best), 0);
  const select = (id: string | null, read = false) => {
    setSelected(id);
    setReading(read && !!id);
    setHover(null);
  };
  const openFolders = (folderId: string | null = null) => {
    setBrowseFolder(folderId);
    setReading(false);
    setMode("folders");
  };

  return (
    <div className={`hud${mode === "folders" ? " is-folders" : ""}`}>
      {mode === "map" && (
        <BrainScene
          ref={scene}
          graph={graph}
          space={space}
          selected={selected}
          active={active}
          focus={focus}
          labelled={labelled}
          showLinks={showLinks}
          leaderTo={selectedNode && calloutTop > 0 && !reading ? { x: narrow ? 20 : 32, y: calloutTop - 16 } : null}
          onSelect={(id) => select(id)}
          onHover={setHover}
          onPointer={(x, y) => setPointer({ x, y })}
          onZoom={setZoomK}
        />
      )}

      <div className="hud-layer">
        {mode === "map" && reading && selectedNode && (
          <NoteSheet
            graph={graph}
            node={selectedNode}
            onSelect={(id) => select(id, true)}
            onClose={() => setReading(false)}
          />
        )}

        <header className="hud-grid hud-top">
          <nav className="hud-group" style={{ gridColumn: "1" }} aria-label="Views">
            <Mark className="hud-mark" />
            <button className="hud-item" onClick={onChat}>
              Chat
            </button>
            <button className="hud-item is-active" aria-current="page">
              Brain
            </button>
          </nav>

          <div className="hud-group hud-mode" role="group" aria-label="Brain layout">
            <button
              type="button"
              className={`hud-item${mode === "map" ? " is-active" : ""}`}
              aria-pressed={mode === "map"}
              onClick={() => setMode("map")}
            >
              3D Map
            </button>
            <button
              type="button"
              className={`hud-item${mode === "folders" ? " is-active" : ""}`}
              aria-pressed={mode === "folders"}
              onClick={() =>
                openFolders(selectedNode?.kind === "folder" ? selectedNode.id : (selectedNode?.parent ?? null))
              }
            >
              Folders
            </button>
            <ThemeToggle className="hud-theme-btn" />
          </div>

          {mode === "map" && (
            <>
              <div
                className={`hud-group hud-index${indexCollapsed ? " is-collapsed" : ""}`}
                style={{ gridColumn: "2 / span 3" }}
                onPointerLeave={() => setArea(null)}
              >
                <button
                  type="button"
                  className="hud-bracket hud-index-toggle"
                  aria-expanded={!indexCollapsed}
                  aria-label={indexCollapsed ? "Expand index" : "Collapse index"}
                  onClick={toggleIndexCollapsed}
                >
                  <span>Index</span>
                  <span className="hud-index-meta" aria-hidden>
                    {indexCollapsed ? `${pad(total.notes)} ▸` : "▾"}
                  </span>
                </button>
                {!indexCollapsed &&
                  areas.map((a) => (
                    <button
                      key={a.id}
                      className={`hud-item marked${(area ?? selectedNode?.area) === a.area ? " is-active" : ""}`}
                      data-area={areaSlot(a.area)}
                      onPointerEnter={() => setArea(a.area)}
                      onFocus={() => setArea(a.area)}
                      onBlur={() => setArea(null)}
                      onClick={() => select(a.id)}
                    >
                      {a.title}
                      <span className="n">{pad(inArea(a.area))}</span>
                    </button>
                  ))}
              </div>

              <div className="hud-group hud-search" style={{ gridColumn: "6 / span 2" }}>
                <span className="hud-bracket">Search</span>
                <input
                  className="hud-field"
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search notes…"
                  aria-label="Search notes"
                />
                {searching && (
                  <>
                    <span className="hud-hint">
                      {pad(hits.length)} {hits.length === 1 ? "match" : "matches"}
                    </span>
                    <div className="hud-results">
                      {hits.slice(0, 8).map((n) => (
                        <button
                          key={n.id}
                          className={`hud-item marked${n.id === selected ? " is-active" : ""}`}
                          data-area={areaSlot(n.area)}
                          onClick={() => select(n.id)}
                        >
                          {n.title}
                        </button>
                      ))}
                    </div>
                  </>
                )}
              </div>
            </>
          )}

          <div className="hud-group hud-tagline" style={{ gridColumn: "9 / span 3" }}>
            <span>Second brain,</span>
            <span>kept by agents</span>
          </div>
        </header>
        <button className="hud-btn" onClick={onChat}>
          Ask the brain →
        </button>

        {mode === "folders" ? (
          <BrainBrowser
            graph={graph}
            initialFolder={browseFolder}
            initialNote={selectedNode?.kind === "note" ? selectedNode.id : null}
            onShowOnMap={(id) => {
              setMode("map");
              select(id, false);
            }}
            onSync={refresh}
            onGarden={() => setGardening(true)}
          />
        ) : (
          <>
            <div className="hud-pager" aria-label="Zoom level">
              {ZOOMS.map((z, i) => (
                <button
                  key={z}
                  className={i === level ? "on" : ""}
                  aria-label={`Zoom level ${i + 1}`}
                  aria-pressed={i === level}
                  onClick={() => scene.current?.setZoom(z)}
                />
              ))}
            </div>

            {selectedNode && !reading ? (
              <div className="hud-callout" ref={calloutBox}>
                <div className="tags">
                  <span className="hud-tag">{kindOf(selectedNode)}</span>
                  {selectedNode.area && <span className="hud-tag">{selectedNode.area}</span>}
                  {selectedNode.links > 0 && <span className="hud-tag">{pad(selectedNode.links)} links</span>}
                </div>
                <div className="hud-display">
                  <Decode text={selectedNode.title} />
                </div>
                {selectedNode.summary && <p className="hud-summary">{selectedNode.summary}</p>}
                {selectedNode.kind === "note" ? (
                  <button className="hud-btn-text" onClick={() => setReading(true)}>
                    → Open note
                  </button>
                ) : (
                  <>
                    <div className="hud-tagrow">
                      {inside.slice(0, 12).map((n) => (
                        <button key={n.id} className="hud-tag" onClick={() => select(n.id)}>
                          {n.title}
                        </button>
                      ))}
                      {inside.length > 12 && <span className="hud-hint">+ {inside.length - 12} more</span>}
                    </div>
                    <button className="hud-btn-text" onClick={() => openFolders(selectedNode.id)}>
                      Browse folder →
                    </button>
                  </>
                )}
              </div>
            ) : (
              !reading && (
                <div className="hud-vault">
                  <span className={`hud-status${total.notes === 0 ? " warn" : ""}`}>
                    {total.notes === 0 ? "No notes yet · drop files into the inbox" : "Brain online"}
                  </span>
                  <div className="hud-display">
                    <Decode text={vault} />
                  </div>
                </div>
              )
            )}

            <footer className="hud-grid hud-bottom">
              <div className="hud-tools" style={{ gridColumn: "1 / span 4" }}>
                <button className="hud-btn-text" onClick={() => scene.current?.zoomBy(1.5)} aria-label="Zoom in">
                  + Zoom
                </button>
                <button className="hud-btn-text" onClick={() => scene.current?.zoomBy(1 / 1.5)} aria-label="Zoom out">
                  − Zoom
                </button>
                <button className="hud-btn-text" onClick={() => scene.current?.fit()}>
                  ⌖ Fit
                </button>
                <button
                  className={`hud-btn-text${showLinks ? " is-on" : ""}`}
                  aria-pressed={showLinks}
                  onClick={() => setShowLinks((v) => !v)}
                >
                  {showLinks ? "◌ Links" : "◌ Tree"}
                </button>
                <button className="hud-btn-text" onClick={refresh}>
                  ↻ Sync
                </button>
                <button className="hud-btn-text" onClick={() => setGardening(true)}>
                  ❋ Gardener
                </button>
              </div>
              <div className="hud-count" style={{ gridColumn: "5 / span 4" }}>
                {pad(total.notes)} notes · {pad(total.folders)} folders · {pad(total.links)} links
              </div>
              <div className="hud-coords" style={{ gridColumn: "9 / span 2" }}>
                X {pointer.x.toFixed(3)} · Y {pointer.y.toFixed(3)}
              </div>
              <div className="hud-clockbox" style={{ gridColumn: "11 / span 2" }}>
                <Clock place={vault} />
              </div>
            </footer>
          </>
        )}
      </div>
      {gardening && (
        <GardenerDialog
          onClose={() => setGardening(false)}
          onNote={(target) => {
            const id = resolveNote(graph, target);
            if (id) select(id, true);
          }}
          onChanged={refresh}
          onFail={onFail}
        />
      )}
      {loader}
    </div>
  );
}
