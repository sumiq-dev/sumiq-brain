import { describe, expect, it } from "vitest";
import type { Item } from "./api";
import { answerSources, hostOf, sourcesByAnswer } from "./sources";

const result = (sources: Item["sources"], extra: Partial<Item> = {}): Item => ({
  kind: "tool_result",
  sources,
  ...extra,
});
const page = (url: string) => ({ url, title: `Page ${url}`, kind: "page" as const });
const hit = (url: string) => ({ url, title: `Hit ${url}`, kind: "result" as const });

describe("hostOf", () => {
  it("names the site without www", () => {
    expect(hostOf("https://www.python.org/downloads/")).toBe("python.org");
    expect(hostOf("https://docs.searxng.org/dev/search_api.html")).toBe("docs.searxng.org");
    expect(hostOf("not a url")).toBe("not a url");
  });
});

describe("answerSources", () => {
  it("lists pages that were read and search results the answer names", () => {
    const turn: Item[] = [
      { kind: "user", text: "q" },
      result([hit("https://a.example/1"), hit("https://b.example/2"), hit("https://c.example/3")]),
      result([page("https://d.example/read")]),
      { kind: "assistant", text: "See https://b.example/2 for details." },
    ];
    expect(answerSources(turn).map((s) => s.url)).toEqual(["https://d.example/read", "https://b.example/2"]);
  });

  it("falls back to the first search results when the answer names none", () => {
    const hits = [1, 2, 3, 4, 5, 6, 7].map((n) => hit(`https://a.example/${n}`));
    const turn: Item[] = [result(hits), { kind: "assistant", text: "Ninety pulls." }];
    expect(answerSources(turn).map((s) => s.url)).toEqual(hits.slice(0, 5).map((h) => h.url));
  });

  it("lists a page once, ignores failed calls and anything that is not a web address", () => {
    const turn: Item[] = [
      result([hit("https://a.example/x/")]),
      result([page("https://a.example/x")]),
      result([page("https://failed.example/")], { is_error: true }),
      result([{ url: "javascript:alert(1)", kind: "page" }]),
      { kind: "assistant", text: "Done." },
    ];
    expect(answerSources(turn).map((s) => s.url)).toEqual(["https://a.example/x/"]);
  });

  it("has nothing to list for an answer without web results", () => {
    expect(
      answerSources([
        { kind: "tool_result", output: "a note" },
        { kind: "assistant", text: "From the brain." },
      ]),
    ).toEqual([]);
  });
});

describe("sourcesByAnswer", () => {
  const items: Item[] = [
    { kind: "user", text: "one" },
    result([page("https://one.example/")]),
    { kind: "assistant", text: "Looking." },
    { kind: "assistant", text: "First answer." },
    { kind: "usage" },
    { kind: "user", text: "two" },
    { kind: "assistant", text: "No web needed." },
    { kind: "user", text: "three" },
    result([page("https://three.example/")]),
    { kind: "assistant", text: "Third answer." },
  ];

  it("puts each turn's sources after its last answer", () => {
    const placed = sourcesByAnswer(items, false);
    expect([...placed.keys()]).toEqual([3, 9]);
    expect(placed.get(3)?.[0].url).toBe("https://one.example/");
    expect(placed.get(9)?.[0].url).toBe("https://three.example/");
  });

  it("waits until the answer that is being written is complete", () => {
    expect([...sourcesByAnswer(items, true).keys()]).toEqual([3]);
  });
});
