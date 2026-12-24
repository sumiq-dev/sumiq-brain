import { describe, expect, it } from "vitest";
import type { Item, RunEvent } from "./api";
import { applyEvent } from "./events";

const event = (type: string, rest: Partial<RunEvent> = {}): RunEvent =>
  ({ type, seq: 0, kind: "user", ...rest }) as RunEvent;
const run = (events: RunEvent[], start: Item[] = []) => events.reduce(applyEvent, start);

describe("applyEvent", () => {
  it("starts with the user's message", () => {
    expect(run([event("run_started", { text: "hi" })])).toEqual([{ kind: "user", text: "hi" }]);
  });

  it("joins streamed text into one answer", () => {
    const items = run([event("text", { delta: "Hel" }), event("text", { delta: "lo" })]);
    expect(items).toEqual([{ kind: "assistant", text: "Hello" }]);
  });

  it("starts a new answer after a tool call", () => {
    const items = run([
      event("text", { delta: "Looking." }),
      event("tool_call", { id: "c1", name: "read_note", args: { name: "a" } }),
      event("tool_result", { id: "c1", output: "body" }),
      event("text", { delta: "Found it." }),
    ]);
    expect(items.map((i) => i.kind)).toEqual(["assistant", "tool_call", "tool_result", "assistant"]);
    expect(items[3].text).toBe("Found it.");
    expect(items[1]).toMatchObject({ kind: "tool_call", id: "c1", name: "read_note" });
  });

  it("adds an approval and marks it once it is decided", () => {
    const asked = run([
      event("approval_request", { approval_id: "a1", tool: "fs_write", reason: "Create x", args: {} }),
    ]);
    expect(asked).toEqual([{ kind: "approval", approval_id: "a1", tool: "fs_write", reason: "Create x", args: {} }]);

    const other = applyEvent(asked, event("approval_resolved", { approval_id: "other", approved: true }));
    expect(other[0].resolved).toBeUndefined();

    const denied = applyEvent(asked, event("approval_resolved", { approval_id: "a1", approved: false }));
    expect(denied[0]).toMatchObject({ resolved: true, approved: false });
  });

  it("shows errors and notices", () => {
    const items = run([event("notice", { text: "Access changed." }), event("error", { message: "boom" })]);
    expect(items).toMatchObject([
      { kind: "notice", text: "Access changed." },
      { kind: "error", message: "boom" },
    ]);
  });

  it("ends with a usage line when there is something to report", () => {
    const done = event("done", { status: "done", model: "m", usage: { input_tokens: 10, output_tokens: 2 } });
    expect(run([done])).toEqual([{ kind: "usage", status: "done", model: "m", input_tokens: 10, output_tokens: 2 }]);
    expect(run([event("done", { status: "cancelled", model: "m", usage: {} })])).toHaveLength(1);
    expect(run([event("done", { status: "error", model: "", usage: {} })])).toEqual([]);
  });

  it("ignores events it doesn't know and never changes the list it was given", () => {
    const before: Item[] = [{ kind: "assistant", text: "a" }];
    expect(applyEvent(before, event("something_new"))).toBe(before);
    applyEvent(before, event("text", { delta: "b" }));
    expect(before).toEqual([{ kind: "assistant", text: "a" }]);
  });

  it("appends streaming tool_output chunks to the matching tool_call", () => {
    const items = run([
      event("tool_call", { id: "c1", name: "run_command", args: { command: "pytest" } }),
      event("tool_output", { id: "c1", delta: "line 1\n" }),
      event("tool_output", { id: "c1", delta: "line 2\n" }),
    ]);
    expect(items[0].live_output).toBe("line 1\nline 2\n");
  });

  it("carries approval suggestion and remembered resolution state", () => {
    const suggestion = { kind: "command" as const, prefix: "pytest", label: "Always allow `pytest` in this chat" };
    const asked = run([
      event("approval_request", {
        approval_id: "a2",
        tool: "run_command",
        reason: "$ pytest -q",
        args: { command: "pytest -q" },
        suggestion,
      }),
    ]);
    expect(asked[0].suggestion).toEqual(suggestion);
    const resolved = applyEvent(
      asked,
      event("approval_resolved", { approval_id: "a2", approved: true, remember: true }),
    );
    expect(resolved[0]).toMatchObject({ resolved: true, approved: true, remember: true });
  });
});
