import { describe, expect, it } from "vitest";
import {
  areaSlot,
  BrainGraph,
  counts,
  GraphNode,
  layout,
  linked,
  linkPath,
  matches,
  neighborhood,
  resolveNote,
} from "./graph";

const node = (id: string, kind: GraphNode["kind"], parent: string | null, title = id): GraphNode => ({
  id,
  kind,
  parent,
  title,
  summary: `${title} summary`,
  type: kind === "note" ? "note" : "index",
  status: "",
  updated: "",
  area: id.includes("/") ? id.split("/")[0] : "",
});

const graph: BrainGraph = {
  nodes: [
    node("index.md", "root", null, "brain"),
    node("projects/index.md", "folder", "index.md", "Projects"),
    node("people/index.md", "folder", "index.md", "People"),
    node("projects/rates.md", "note", "projects/index.md", "Rates"),
    node("projects/art.md", "note", "projects/index.md", "Art"),
    node("people/mia.md", "note", "people/index.md", "Mia"),
  ],
  edges: [
    { source: "index.md", target: "projects/index.md", kind: "contains" },
    { source: "index.md", target: "people/index.md", kind: "contains" },
    { source: "projects/index.md", target: "projects/rates.md", kind: "contains" },
    { source: "projects/index.md", target: "projects/art.md", kind: "contains" },
    { source: "people/index.md", target: "people/mia.md", kind: "contains" },
    { source: "people/mia.md", target: "projects/art.md", kind: "link" },
    { source: "projects/rates.md", target: "projects/art.md", kind: "link" },
  ],
  total: 6,
  truncated: false,
};

describe("layout", () => {
  const placed = layout(graph);
  const at = (id: string) => placed.byId.get(id)!;
  const distance = (id: string) => Math.hypot(at(id).x, at(id).y);

  it("puts the root in the middle and each level one ring further out", () => {
    expect(at("index.md")).toMatchObject({ x: 0, y: 0, depth: 0 });
    expect(distance("projects/index.md")).toBeCloseTo(130, 0);
    expect(distance("people/index.md")).toBeCloseTo(130, 0);
    expect(distance("projects/rates.md")).toBeCloseTo(260, 0);
    expect(placed.extent).toBeCloseTo(260, 0);
  });

  it("places every node once, and notes near their folder", () => {
    expect(placed.nodes).toHaveLength(graph.nodes.length);
    const gap = (a: string, b: string) => Math.hypot(at(a).x - at(b).x, at(a).y - at(b).y);
    expect(gap("people/mia.md", "people/index.md")).toBeLessThan(gap("people/mia.md", "projects/index.md"));
    expect(gap("projects/art.md", "projects/rates.md")).toBeGreaterThan(20); // no two notes on one spot
  });

  it("is the same every time, whatever order the notes arrive in", () => {
    const shuffled = { ...graph, nodes: [...graph.nodes].reverse() };
    const again = layout(shuffled);
    for (const n of placed.nodes) expect(again.byId.get(n.id)).toMatchObject({ x: n.x, y: n.y });
  });

  it("draws well-linked notes larger", () => {
    expect(at("projects/art.md").links).toBe(2);
    expect(at("projects/art.md").r).toBeGreaterThan(at("projects/rates.md").r);
    expect(at("index.md").r).toBeGreaterThan(at("projects/index.md").r);
  });

  it("spreads out when there are many notes", () => {
    const many = {
      ...graph,
      nodes: [
        ...graph.nodes,
        ...Array.from({ length: 200 }, (_, n) => node(`projects/n${n}.md`, "note", "projects/index.md")),
      ],
    };
    const wide = layout(many);
    const a = wide.byId.get("projects/n0.md")!;
    const b = wide.byId.get("projects/n1.md")!;
    expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeGreaterThan(20);
    expect(wide.extent).toBeGreaterThan(placed.extent);
  });

  it("hangs a note whose folder is missing under the root, and copes with an empty brain", () => {
    const orphan = layout({ ...graph, nodes: [...graph.nodes, node("lost/x.md", "note", "lost/index.md")] });
    expect(orphan.byId.get("lost/x.md")!.depth).toBe(1);
    expect(layout({ nodes: [], edges: [], total: 0, truncated: false }).nodes).toEqual([]);
  });
});

describe("links", () => {
  it("lists what a note links to and is linked from", () => {
    expect(linked(graph, "projects/art.md")).toEqual({ to: [], from: ["people/mia.md", "projects/rates.md"] });
    expect(linked(graph, "people/mia.md")).toEqual({ to: ["projects/art.md"], from: [] });
  });

  it("finds everything next to a node, folder included", () => {
    expect([...neighborhood(graph, "people/mia.md")].sort()).toEqual([
      "people/index.md",
      "people/mia.md",
      "projects/art.md",
    ]);
  });

  it("bends a link towards the middle", () => {
    expect(linkPath({ x: 100, y: 0 }, { x: 0, y: 100 })).toBe("M100,0 Q27.5,27.5 0,100");
  });

  it("counts notes, folders and links", () => {
    expect(counts(graph)).toEqual({ notes: 3, folders: 2, links: 2 });
  });
});

describe("matches", () => {
  const mia = graph.nodes[5];
  it("searches title, summary, path and type, ignoring case", () => {
    expect(matches(mia, "MIA")).toBe(true);
    expect(matches(mia, "summary")).toBe(true);
    expect(matches(mia, "people/")).toBe(true);
    expect(matches(mia, "rates")).toBe(false);
    expect(matches(mia, "  ")).toBe(true);
  });
});

describe("areaSlot", () => {
  it("gives every standard folder its own color and any other folder the neutral one", () => {
    expect(areaSlot("projects")).toBe(1);
    expect(areaSlot("inbox")).toBe(8);
    expect(areaSlot("recipes")).toBe(0);
    expect(areaSlot("")).toBe(0);
  });
});

describe("resolveNote", () => {
  it("finds a note by its name, whatever the case and with or without .md", () => {
    expect(resolveNote(graph, "rates")).toBe("projects/rates.md");
    expect(resolveNote(graph, " Rates.md ")).toBe("projects/rates.md");
  });
  it("finds a note by its path, and a folder by its own", () => {
    expect(resolveNote(graph, "people/mia")).toBe("people/mia.md");
    expect(resolveNote(graph, "projects")).toBe("projects/index.md");
    expect(resolveNote(graph, "projects/")).toBe("projects/index.md");
    expect(resolveNote(graph, "index")).toBe("index.md");
  });
  it("is null for a note the map doesn't have", () => {
    expect(resolveNote(graph, "missing")).toBeNull();
    expect(resolveNote(graph, "people/rates")).toBeNull();
  });
});
