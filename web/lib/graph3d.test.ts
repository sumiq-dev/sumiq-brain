import { describe, expect, it } from "vitest";
import type { BrainGraph, GraphNode } from "./graph";
import { arc, layout3d, onSphere } from "./graph3d";

const node = (id: string, kind: GraphNode["kind"], parent: string | null): GraphNode => ({
  id,
  kind,
  parent,
  title: id,
  summary: "",
  type: "",
  status: "",
  updated: "",
  area: id.includes("/") ? id.split("/")[0] : "",
});

const graph: BrainGraph = {
  nodes: [
    node("index.md", "root", null),
    node("projects/index.md", "folder", "index.md"),
    node("people/index.md", "folder", "index.md"),
    node("topics/index.md", "folder", "index.md"),
    node("projects/game/index.md", "folder", "projects/index.md"),
    node("projects/game/rates.md", "note", "projects/game/index.md"),
    node("projects/a.md", "note", "projects/index.md"),
    node("projects/b.md", "note", "projects/index.md"),
    node("people/mia.md", "note", "people/index.md"),
  ],
  edges: [{ source: "people/mia.md", target: "projects/a.md", kind: "link" }],
  total: 9,
  truncated: false,
};

type P = { x: number; y: number; z: number };
const far = (n: P) => Math.hypot(n.x, n.y, n.z);
const gap = (a: P, b: P) => Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z);

describe("onSphere", () => {
  it("gives points on the unit sphere, well apart", () => {
    const points = Array.from({ length: 8 }, (_, i) => onSphere(i, 8));
    for (const p of points) expect(Math.hypot(...p)).toBeCloseTo(1, 5);
    for (let i = 0; i < 8; i++) {
      for (let j = i + 1; j < 8; j++) {
        expect(Math.hypot(...points[i].map((v, k) => v - points[j][k]))).toBeGreaterThan(0.5);
      }
    }
  });
});

describe("layout3d", () => {
  const space = layout3d(graph);
  const at = (id: string) => space.byId.get(id)!;

  it("puts the root in the middle and the top-level folders on a sphere around it", () => {
    expect(at("index.md")).toMatchObject({ x: 0, y: 0, z: 0, depth: 0 });
    for (const id of ["projects/index.md", "people/index.md", "topics/index.md"]) {
      expect(far(at(id))).toBeCloseTo(210, 0);
    }
    expect(gap(at("projects/index.md"), at("people/index.md"))).toBeGreaterThan(150);
  });

  it("puts notes near their own folder and deeper folders further out", () => {
    const mia = at("people/mia.md");
    expect(gap(mia, at("people/index.md"))).toBeLessThan(gap(mia, at("projects/index.md")));
    expect(gap(at("projects/a.md"), at("projects/b.md"))).toBeGreaterThan(10);
    expect(far(at("projects/game/index.md"))).toBeGreaterThan(far(at("projects/index.md")));
    expect(at("projects/game/rates.md").depth).toBe(3);
    expect(space.radius).toBeGreaterThanOrEqual(far(at("projects/game/rates.md")));
  });

  it("places every node once and counts its links", () => {
    expect(space.nodes).toHaveLength(graph.nodes.length);
    expect(at("people/mia.md").links).toBe(1);
    expect(at("projects/b.md").links).toBe(0);
  });

  it("is the same every time, whatever order the notes arrive in", () => {
    const again = layout3d({ ...graph, nodes: [...graph.nodes].reverse() });
    for (const n of space.nodes) expect(again.byId.get(n.id)).toMatchObject({ x: n.x, y: n.y, z: n.z });
  });

  it("copes with an empty brain", () => {
    expect(layout3d({ nodes: [], edges: [], total: 0, truncated: false }).nodes).toEqual([]);
  });
});

describe("arc", () => {
  it("runs from one note to the other, bowed towards the centre", () => {
    const space = layout3d(graph);
    const a = space.byId.get("people/mia.md")!;
    const b = space.byId.get("projects/a.md")!;
    const points = arc(a, b, 10);
    expect(points).toHaveLength(33);
    expect(points.slice(0, 3)).toEqual([a.x, a.y, a.z]);
    expect(points.slice(-3)).toEqual([b.x, b.y, b.z]);
    const middle = { x: points[15], y: points[16], z: points[17] };
    expect(far(middle)).toBeLessThan((far(a) + far(b)) / 2);
  });
});
