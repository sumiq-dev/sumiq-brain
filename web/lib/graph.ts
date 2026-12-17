// The brain as a picture: where every folder and note goes. Pure functions, so the drawing can be tested.

export type GraphNode = {
  id: string; // vault path of the note, or of a folder's index
  kind: "root" | "folder" | "note";
  title: string;
  summary: string;
  type: string;
  status: string;
  updated: string;
  area: string; // top-level folder, "" for the root
  parent: string | null;
};

export type GraphEdge = { source: string; target: string; kind: "contains" | "link" };

export type BrainGraph = { nodes: GraphNode[]; edges: GraphEdge[]; total: number; truncated: boolean };

export type PlacedNode = GraphNode & { x: number; y: number; depth: number; links: number; r: number };

export type Layout = { nodes: PlacedNode[]; byId: Map<string, PlacedNode>; extent: number };

// The brain's standard top-level folders, in the order they get their colors. A color belongs to its
// folder: it doesn't change when other folders come or go. Any further folder shares the neutral color.
export const AREAS = ["projects", "areas", "topics", "people", "journal", "sources", "conversations", "inbox"];

/** Which of the eight area colors a top-level folder has (1-8), or 0 for the neutral one. */
export function areaSlot(area: string): number {
  return AREAS.indexOf(area) + 1;
}

const RING = 130; // distance between two levels of the tree
const SPACING = 26; // room for one note on the innermost ring
const MIN_SHARE = 0.07; // of the circle, for each top-level folder

/**
 * A radial tree: the root in the middle, each level of folders one ring further out, and every folder
 * gets a slice of the circle as wide as the number of notes below it.
 */
export function layout(graph: BrainGraph): Layout {
  const ids = new Set(graph.nodes.map((n) => n.id));
  const root = graph.nodes.find((n) => n.kind === "root") ?? graph.nodes[0];
  const children = new Map<string, GraphNode[]>();
  for (const n of graph.nodes) {
    if (!root || n.id === root.id) continue;
    const parent = n.parent && ids.has(n.parent) ? n.parent : root.id;
    children.set(parent, [...(children.get(parent) ?? []), n]);
  }
  const order = (a: GraphNode, b: GraphNode) =>
    (areaSlot(a.area) || 99) - (areaSlot(b.area) || 99) ||
    Number(a.kind === "note") - Number(b.kind === "note") ||
    a.title.localeCompare(b.title) ||
    a.id.localeCompare(b.id);
  for (const list of children.values()) list.sort(order);

  const leaves = new Map<string, number>();
  const count = (id: string): number => {
    const sum = (children.get(id) ?? []).reduce((total, child) => total + count(child.id), 0);
    leaves.set(id, Math.max(1, sum));
    return leaves.get(id)!;
  };
  // An empty top-level folder still gets a readable slice of the circle, so their names don't pile up.
  if (root) {
    const share = count(root.id) * MIN_SHARE;
    for (const top of children.get(root.id) ?? []) leaves.set(top.id, Math.max(leaves.get(top.id)!, share));
    leaves.set(root.id, (children.get(root.id) ?? []).reduce((total, top) => total + leaves.get(top.id)!, 0) || 1);
  }

  const links = new Map<string, number>();
  for (const e of graph.edges) {
    if (e.kind !== "link") continue;
    links.set(e.source, (links.get(e.source) ?? 0) + 1);
    links.set(e.target, (links.get(e.target) ?? 0) + 1);
  }

  const placed: PlacedNode[] = [];
  if (root) {
    const ring = Math.max(RING, (leaves.get(root.id)! * SPACING) / (2 * Math.PI));
    const place = (node: GraphNode, depth: number, from: number, to: number) => {
      const angle = (from + to) / 2 - Math.PI / 2; // start at the top
      const n = links.get(node.id) ?? 0;
      const base = node.kind === "root" ? 11 : node.kind === "folder" ? 7.5 : 4.5;
      placed.push({
        ...node,
        depth,
        links: n,
        r: base + Math.min(5, Math.sqrt(n) * 1.5),
        x: round(depth * ring * Math.cos(angle)),
        y: round(depth * ring * Math.sin(angle)),
      });
      let start = from;
      for (const child of children.get(node.id) ?? []) {
        const span = ((to - from) * leaves.get(child.id)!) / leaves.get(node.id)!;
        place(child, depth + 1, start, start + span);
        start += span;
      }
    };
    place(root, 0, 0, 2 * Math.PI);
  }
  const extent = placed.reduce((max, n) => Math.max(max, Math.hypot(n.x, n.y)), RING);
  return { nodes: placed, byId: new Map(placed.map((n) => [n.id, n])), extent };
}

const round = (v: number) => Math.round(v * 10) / 10 || 0;

/** The notes a note links to and is linked from (folder structure left out). */
export function linked(graph: BrainGraph, id: string): { to: string[]; from: string[] } {
  const links = graph.edges.filter((e) => e.kind === "link");
  return {
    to: links.filter((e) => e.source === id).map((e) => e.target),
    from: links.filter((e) => e.target === id).map((e) => e.source),
  };
}

/** Everything directly connected to a node, itself included: for highlighting on hover. */
export function neighborhood(graph: BrainGraph, id: string): Set<string> {
  const near = new Set([id]);
  for (const e of graph.edges) {
    if (e.source === id) near.add(e.target);
    if (e.target === id) near.add(e.source);
  }
  return near;
}

/** Does a node match what was typed into the search box? An empty search matches everything. */
export function matches(node: GraphNode, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return [node.title, node.summary, node.id, node.type].some((text) => text.toLowerCase().includes(q));
}

/** A link between two notes, bent towards the middle so it doesn't run along the tree's own lines. */
export function linkPath(a: { x: number; y: number }, b: { x: number; y: number }): string {
  const cx = round(((a.x + b.x) / 2) * 0.55);
  const cy = round(((a.y + b.y) / 2) * 0.55);
  return `M${a.x},${a.y} Q${cx},${cy} ${b.x},${b.y}`;
}

export function counts(graph: BrainGraph): { notes: number; folders: number; links: number } {
  return {
    notes: graph.nodes.filter((n) => n.kind === "note").length,
    folders: graph.nodes.filter((n) => n.kind === "folder").length,
    links: graph.edges.filter((e) => e.kind === "link").length,
  };
}

/**
 * The note or folder a link in a note's text points at ([[name]], [[folder/name]] or a folder's path), as
 * the id of its node. Names are unique in a brain and case doesn't matter; null when nothing fits.
 */
export function resolveNote(graph: BrainGraph, target: string): string | null {
  const t = target
    .trim()
    .replace(/\.md$/, "")
    .replace(/^\/+|\/+$/g, "");
  const ids = new Set(graph.nodes.map((n) => n.id));
  if (t === "" || t === "index") return ids.has("index.md") ? "index.md" : null;
  for (const id of [`${t}.md`, `${t}/index.md`]) if (ids.has(id)) return id;
  if (t.includes("/")) return null;
  const name = t.toLowerCase();
  const named = graph.nodes
    .filter((n) => n.kind === "note" && n.id.slice(n.id.lastIndexOf("/") + 1, -3).toLowerCase() === name)
    .map((n) => n.id)
    .sort();
  return named[0] ?? null;
}
