"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, Note } from "@/lib/api";
import {
  areaSlot,
  BrainGraph as Graph,
  counts,
  GraphNode,
  layout,
  linked,
  linkPath,
  matches,
  neighborhood,
  PlacedNode,
} from "@/lib/graph";
import { Markdown } from "./Messages";

const LABEL_LIMIT = 40; // up to this many notes, every note shows its name
const LIST_LIMIT = 300;
const MARGIN = 190; // room around the outermost ring for labels

const areaColor = (area: string) => `var(--area-${areaSlot(area)})`;
const kindLabel = (n: GraphNode) => (n.kind === "note" ? n.type || "note" : n.kind === "root" ? "brain" : "folder");
const plural = (n: number, word: string) => `${n.toLocaleString("en-US")} ${word}${n === 1 ? "" : "s"}`;

function AreaDot({ area }: { area: string }) {
  return <span className="area-dot" style={{ background: areaColor(area) }} aria-hidden />;
}

function NoteDetail({
  graph,
  node,
  onSelect,
  onBack,
}: {
  graph: Graph;
  node: GraphNode;
  onSelect: (id: string) => void;
  onBack: () => void;
}) {
  const [note, setNote] = useState<Note | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let current = true;
    setNote(null);
    setError(null);
    api
      .note(node.id)
      .then((n) => current && setNote(n))
      .catch((e) => current && setError(e instanceof Error ? e.message : String(e)));
    return () => {
      current = false;
    };
  }, [node.id]);

  const title = (id: string) => graph.nodes.find((n) => n.id === id)?.title ?? id;
  const links = linked(graph, node.id);
  const inside = graph.nodes.filter((n) => n.parent === node.id);
  const group = (label: string, ids: string[]) =>
    ids.length > 0 && (
      <section className="brain-links">
        <h3>{label}</h3>
        {ids.map((id) => (
          <button key={id} className="brain-item" onClick={() => onSelect(id)}>
            {title(id)}
          </button>
        ))}
      </section>
    );

  return (
    <div className="brain-detail">
      <button className="btn small" onClick={onBack}>
        All notes
      </button>
      <h2>{node.title}</h2>
      <p className="brain-meta">
        <AreaDot area={node.area} />
        {kindLabel(node)}
        {node.status && node.status !== "current" ? ` · ${node.status}` : ""}
        {node.updated ? ` · updated ${node.updated}` : ""}
      </p>
      <p className="brain-path">{node.id}</p>
      {node.summary && <p className="brain-summary">{node.summary}</p>}
      {group("Links to", links.to)}
      {group("Linked from", links.from)}
      {node.kind !== "note" &&
        group(
          "Contains",
          inside.map((n) => n.id),
        )}
      {node.kind === "note" && (
        <section className="brain-body">
          <h3>Note</h3>
          {error && <p className="err">{error}</p>}
          {!note && !error && <p className="muted">Loading…</p>}
          {note && <Markdown text={note.body} />}
        </section>
      )}
    </div>
  );
}

function NoteList({ nodes, query, onSelect }: { nodes: GraphNode[]; query: string; onSelect: (id: string) => void }) {
  const found = nodes.filter((n) => n.kind !== "root" && matches(n, query));
  const areas = [...new Set(found.map((n) => n.area))].sort((a, b) => (areaSlot(a) || 99) - (areaSlot(b) || 99));
  const shown = found.slice(0, LIST_LIMIT);
  if (found.length === 0) return <p className="muted">Nothing matches “{query.trim()}”.</p>;
  return (
    <div className="brain-list">
      {areas.map((area) => {
        const items = shown.filter((n) => n.area === area);
        if (items.length === 0) return null;
        return (
          <section key={area}>
            <h3>
              <AreaDot area={area} />
              {nodes.find((n) => n.id === `${area}/index.md`)?.title ?? area}
            </h3>
            {items
              .filter((n) => n.id !== `${area}/index.md`)
              .map((n) => (
                <button key={n.id} className="brain-item" onClick={() => onSelect(n.id)} title={n.summary}>
                  {n.title}
                  {n.kind === "folder" && <small> folder</small>}
                </button>
              ))}
          </section>
        );
      })}
      {found.length > shown.length && (
        <p className="muted">
          Showing {shown.length} of {found.length.toLocaleString("en-US")}. Search to narrow it down.
        </p>
      )}
    </div>
  );
}

export function BrainGraph({ onFail }: { onFail: (e: unknown) => void }) {
  const [graph, setGraph] = useState<Graph | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [hover, setHover] = useState<{ id: string; x: number; y: number } | null>(null);
  const [query, setQuery] = useState("");
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const [size, setSize] = useState({ w: 800, h: 600 });
  const canvas = useRef<HTMLDivElement>(null);
  const drag = useRef<{ x: number; y: number; moved: boolean } | null>(null);

  const refresh = useCallback(() => api.graph().then(setGraph).catch(onFail), [onFail]);
  useEffect(() => {
    refresh();
  }, [refresh]);

  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const measure = () => setSize({ w: el.clientWidth || 800, h: el.clientHeight || 600 });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const placed = useMemo(() => (graph ? layout(graph) : null), [graph]);
  const near = useMemo(
    () => (graph && (hover?.id || selected) ? neighborhood(graph, (hover?.id || selected)!) : null),
    [graph, hover?.id, selected],
  );

  if (!graph || !placed) {
    return (
      <div className="brain">
        <p className="muted brain-loading">Reading the brain…</p>
      </div>
    );
  }

  const total = counts(graph);
  const extent = placed.extent + MARGIN;
  const unit = (2 * extent) / Math.min(size.w, size.h); // drawing units per screen pixel at zoom 1
  const u = unit / view.k; // one screen pixel, whatever the zoom
  const searching = query.trim() !== "";
  const hits = searching ? placed.nodes.filter((n) => matches(n, query)) : [];
  const focus = near ?? (searching ? new Set(hits.map((n) => n.id)) : null);
  const labelled = (n: PlacedNode) =>
    n.kind !== "note" ||
    total.notes <= LABEL_LIMIT ||
    n.id === selected ||
    !!near?.has(n.id) ||
    (searching && hits.length <= LABEL_LIMIT && matches(n, query));
  const zoom = (factor: number) => setView((v) => ({ ...v, k: Math.min(12, Math.max(0.4, v.k * factor)) }));
  const select = (id: string | null) => {
    setSelected(id);
    setHover(null);
  };
  const hovered = hover ? placed.byId.get(hover.id) : null;
  const selectedNode = selected ? graph.nodes.find((n) => n.id === selected) : null;

  return (
    <div className="brain">
      <div
        className="brain-canvas"
        ref={canvas}
        onWheel={(e) => zoom(Math.exp(-e.deltaY * 0.0015))}
        onPointerDown={(e) => {
          drag.current = { x: e.clientX, y: e.clientY, moved: false };
        }}
        onPointerMove={(e) => {
          const d = drag.current;
          if (!d || e.buttons === 0) return;
          const dx = e.clientX - d.x;
          const dy = e.clientY - d.y;
          if (!d.moved && Math.hypot(dx, dy) < 4) return;
          drag.current = { x: e.clientX, y: e.clientY, moved: true };
          setView((v) => ({ ...v, x: v.x + dx * unit, y: v.y + dy * unit }));
        }}
        onPointerUp={() => {
          if (drag.current && !drag.current.moved) select(null); // a click on empty space
          drag.current = null;
        }}
        onPointerLeave={() => {
          drag.current = null;
          setHover(null);
        }}
      >
        <svg
          viewBox={`${-extent} ${-extent} ${2 * extent} ${2 * extent}`}
          role="img"
          aria-label={`Map of the brain: ${plural(total.notes, "note")} in ${plural(total.folders, "folder")}, ${plural(total.links, "link")} between notes. The same notes are listed next to the map.`}
        >
          <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
            {graph.edges.map((e) => {
              const a = placed.byId.get(e.source);
              const b = placed.byId.get(e.target);
              if (!a || !b) return null;
              const lit = !!near && near.has(e.source) && near.has(e.target) && (hover?.id || selected);
              const active = lit && (e.source === (hover?.id || selected) || e.target === (hover?.id || selected));
              const cls = `brain-edge ${e.kind}${active ? " active" : focus && !active ? " dim" : ""}`;
              return e.kind === "contains" ? (
                <line
                  key={`${e.source}>${e.target}`}
                  className={cls}
                  x1={a.x}
                  y1={a.y}
                  x2={b.x}
                  y2={b.y}
                  strokeWidth={u}
                />
              ) : (
                <path key={`${e.source}~${e.target}`} className={cls} d={linkPath(a, b)} strokeWidth={1.5 * u} />
              );
            })}
            {placed.nodes.map((n) => {
              const dim = focus && !focus.has(n.id);
              const right = n.x >= 0;
              return (
                <g
                  key={n.id}
                  className={`brain-node ${n.kind}${dim ? " dim" : ""}${n.id === selected ? " selected" : ""}`}
                  data-node={n.id}
                  onPointerUp={(e) => {
                    if (drag.current?.moved) return;
                    e.stopPropagation();
                    drag.current = null;
                    select(n.id);
                  }}
                  onPointerEnter={(e) => {
                    const box = canvas.current!.getBoundingClientRect();
                    setHover({ id: n.id, x: e.clientX - box.left, y: e.clientY - box.top });
                  }}
                  onPointerLeave={() => setHover(null)}
                >
                  <circle className="hit" cx={n.x} cy={n.y} r={(n.r + 7) * u} />
                  {n.id === selected && (
                    <circle className="ring" cx={n.x} cy={n.y} r={(n.r + 4) * u} strokeWidth={2 * u} />
                  )}
                  <circle
                    className="mark"
                    cx={n.x}
                    cy={n.y}
                    r={n.r * u}
                    strokeWidth={2 * u}
                    style={{ fill: n.kind === "root" ? "var(--text)" : areaColor(n.area) }}
                  />
                  {labelled(n) && (
                    <text
                      x={n.kind === "root" ? n.x : n.x + (right ? 1 : -1) * (n.r + 6) * u}
                      y={n.kind === "root" ? n.y - (n.r + 8) * u : n.y}
                      textAnchor={n.kind === "root" ? "middle" : right ? "start" : "end"}
                      dominantBaseline="central"
                      fontSize={(n.kind === "note" ? 12 : 13) * u}
                      strokeWidth={4 * u}
                    >
                      {n.title.length > 34 ? `${n.title.slice(0, 32)}…` : n.title}
                    </text>
                  )}
                </g>
              );
            })}
          </g>
        </svg>

        {hovered && hover && (
          <div className="brain-tip" style={{ left: Math.min(hover.x + 14, size.w - 260), top: hover.y + 14 }}>
            <strong>{hovered.title}</strong>
            <span className="brain-tip-meta">
              <AreaDot area={hovered.area} />
              {kindLabel(hovered)}
              {hovered.links > 0 ? ` · ${plural(hovered.links, "link")}` : ""}
            </span>
            {hovered.summary && <span>{hovered.summary}</span>}
          </div>
        )}

        <div className="brain-tools">
          <button className="btn small" onClick={() => zoom(1.4)} aria-label="Zoom in">
            +
          </button>
          <button className="btn small" onClick={() => zoom(1 / 1.4)} aria-label="Zoom out">
            −
          </button>
          <button className="btn small" onClick={() => setView({ x: 0, y: 0, k: 1 })}>
            Fit
          </button>
          <button className="btn small" onClick={refresh}>
            Refresh
          </button>
        </div>

        {total.notes === 0 && (
          <p className="brain-empty">
            Your brain has no notes yet. Drop files into the inbox, or ask an agent in a chat to remember something.
          </p>
        )}
      </div>

      <aside className="brain-panel" aria-label="Notes">
        <p className="brain-stats">
          {plural(total.notes, "note")} · {plural(total.folders, "folder")} · {plural(total.links, "link")}
        </p>
        {graph.truncated && (
          <p className="muted small">
            Showing the {plural(total.notes, "most recently updated note")} of {graph.total.toLocaleString("en-US")}{" "}
            entries.
          </p>
        )}
        <input
          className="brain-search"
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Hard pity"
          aria-label="Search notes"
        />
        {selectedNode ? (
          <NoteDetail graph={graph} node={selectedNode} onSelect={select} onBack={() => select(null)} />
        ) : (
          <NoteList nodes={graph.nodes} query={query} onSelect={select} />
        )}
      </aside>
    </div>
  );
}
