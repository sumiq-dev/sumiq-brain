// The brain as a constellation: where every folder and note sits in space. Pure and deterministic, so
// the same brain always has the same shape and the drawing can be tested without a screen.

import { areaSlot, type BrainGraph, type GraphNode } from "./graph";

export type SpaceNode = GraphNode & { x: number; y: number; z: number; depth: number; links: number };
export type Space = { nodes: SpaceNode[]; byId: Map<string, SpaceNode>; radius: number };

const SHELL = 210; // distance of the top-level folders from the centre
const STEP = 120; // each further level of folders sits this much further out
const GOLDEN = Math.PI * (3 - Math.sqrt(5));

type Vec = [number, number, number];
const round = (v: number) => Math.round(v * 10) / 10 || 0;
const scale = (v: Vec, s: number): Vec => [v[0] * s, v[1] * s, v[2] * s];
const add = (a: Vec, b: Vec): Vec => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const norm = (v: Vec): Vec => {
  const l = Math.hypot(v[0], v[1], v[2]) || 1;
  return [v[0] / l, v[1] / l, v[2] / l];
};

/** Point `i` of `n` spread evenly over a unit sphere (a Fibonacci sphere). */
export function onSphere(i: number, n: number): Vec {
  const y = n === 1 ? 0 : 1 - (2 * (i + 0.5)) / n;
  const r = Math.sqrt(Math.max(0, 1 - y * y));
  const a = i * GOLDEN;
  return [Math.cos(a) * r, y, Math.sin(a) * r];
}

/**
 * The root in the middle, the top-level folders spread over a sphere around it, deeper folders
 * further out in the same direction, and each folder's notes in a small cloud around the folder.
 */
export function layout3d(graph: BrainGraph): Space {
  const ids = new Set(graph.nodes.map((n) => n.id));
  const root = graph.nodes.find((n) => n.kind === "root") ?? graph.nodes[0];
  const children = new Map<string, GraphNode[]>();
  for (const n of graph.nodes) {
    if (!root || n.id === root.id) continue;
    const parent = n.parent && ids.has(n.parent) ? n.parent : root.id;
    children.set(parent, [...(children.get(parent) ?? []), n]);
  }
  const order = (a: GraphNode, b: GraphNode) =>
    (areaSlot(a.area) || 99) - (areaSlot(b.area) || 99) || a.title.localeCompare(b.title) || a.id.localeCompare(b.id);
  for (const list of children.values()) list.sort(order);

  const links = new Map<string, number>();
  for (const e of graph.edges) {
    if (e.kind !== "link") continue;
    links.set(e.source, (links.get(e.source) ?? 0) + 1);
    links.set(e.target, (links.get(e.target) ?? 0) + 1);
  }

  const placed: SpaceNode[] = [];
  const put = (node: GraphNode, depth: number, at: Vec) =>
    placed.push({ ...node, depth, links: links.get(node.id) ?? 0, x: round(at[0]), y: round(at[1]), z: round(at[2]) });

  const place = (node: GraphNode, depth: number, at: Vec, out: Vec) => {
    put(node, depth, at);
    const below = children.get(node.id) ?? [];
    const folders = below.filter((n) => n.kind !== "note");
    const notes = below.filter((n) => n.kind === "note");
    // Notes: a compact cloud around their folder, larger the more there are, leaning away from the centre.
    const cloud = 26 + 6.5 * Math.sqrt(notes.length);
    notes.forEach((n, i) => {
      const p = onSphere(i, notes.length);
      const lean = depth === 0 ? p : norm(add(p, scale(out, 0.9)));
      put(n, depth + 1, add(at, scale(lean, depth === 0 ? SHELL * 0.45 : cloud)));
    });
    folders.forEach((f, i) => {
      // Top level: evenly over the sphere. Deeper: fanned out around the parent's own direction.
      const dir = depth === 0 ? onSphere(i, folders.length) : norm(add(out, scale(onSphere(i, folders.length), 0.75)));
      place(f, depth + 1, depth === 0 ? scale(dir, SHELL) : add(at, scale(dir, STEP + cloud)), dir);
    });
  };
  if (root) place(root, 0, [0, 0, 0], [0, 1, 0]);

  const radius = placed.reduce((max, n) => Math.max(max, Math.hypot(n.x, n.y, n.z)), SHELL);
  return { nodes: placed, byId: new Map(placed.map((n) => [n.id, n])), radius };
}

/** Points along a link between two notes, bowed towards the centre: a line strip of `steps` segments. */
export function arc(a: SpaceNode, b: SpaceNode, steps = 12): number[] {
  const mid: Vec = [((a.x + b.x) / 2) * 0.55, ((a.y + b.y) / 2) * 0.55, ((a.z + b.z) / 2) * 0.55];
  const out: number[] = [];
  for (let i = 0; i <= steps; i++) {
    const t = i / steps;
    const u = 1 - t;
    out.push(
      round(u * u * a.x + 2 * u * t * mid[0] + t * t * b.x),
      round(u * u * a.y + 2 * u * t * mid[1] + t * t * b.y),
      round(u * u * a.z + 2 * u * t * mid[2] + t * t * b.z),
    );
  }
  return out;
}
