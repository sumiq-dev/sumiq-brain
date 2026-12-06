import { describe, expect, it } from "vitest";
import { parseSse } from "./api";

const block = (seq: number, type = "text") => `id: ${seq}\ndata: ${JSON.stringify({ seq, type })}\n\n`;

describe("parseSse", () => {
  it("returns every complete event", () => {
    const { events, rest } = parseSse(block(0, "run_started") + block(1));
    expect(events).toEqual([
      { seq: 0, type: "run_started" },
      { seq: 1, type: "text" },
    ]);
    expect(rest).toBe("");
  });

  it("keeps an unfinished event for the next chunk", () => {
    const whole = block(0) + block(1);
    const first = parseSse(whole.slice(0, whole.length - 10));
    expect(first.events).toEqual([{ seq: 0, type: "text" }]);
    const second = parseSse(first.rest + whole.slice(whole.length - 10));
    expect(second.events).toEqual([{ seq: 1, type: "text" }]);
    expect(second.rest).toBe("");
  });

  it("skips keep-alive comments", () => {
    expect(parseSse(": keep-alive\n\n" + block(3)).events).toEqual([{ seq: 3, type: "text" }]);
  });

  it("returns nothing for an empty buffer", () => {
    expect(parseSse("")).toEqual({ events: [], rest: "" });
  });
});
