import { describe, expect, it } from "vitest";
import { argSummary, fileSize, tokens, withNoteLinks } from "./format";

describe("fileSize", () => {
  it("uses the unit a person would", () => {
    expect(fileSize(512)).toBe("512 B");
    expect(fileSize(48_300)).toBe("48 KB");
    expect(fileSize(2_340_000)).toBe("2.3 MB");
  });
});

describe("withNoteLinks", () => {
  it("turns note links into markdown links the chat renders as chips", () => {
    expect(withNoteLinks("See [[gacha-rates]].")).toBe("See [gacha-rates](#note:gacha-rates).");
  });

  it("uses the alias as the label and keeps the path as the target", () => {
    expect(withNoteLinks("[[projects/game/art|the art note]]")).toBe("[the art note](#note:projects%2Fgame%2Fart)");
  });

  it("drops a heading anchor from the target", () => {
    expect(withNoteLinks("[[rates#Hard pity]]")).toBe("[rates](#note:rates)");
    expect(withNoteLinks("[[rates#Hard pity|pity]]")).toBe("[pity](#note:rates)");
  });

  it("handles several links and leaves other text alone", () => {
    expect(withNoteLinks("[[a]] and [[b b]], not [c](d) or [single]")).toBe(
      "[a](#note:a) and [b b](#note:b%20b), not [c](d) or [single]",
    );
  });
});

describe("argSummary", () => {
  it("prefers the argument that says what the call is about", () => {
    expect(argSummary({ cwd: "/tmp", command: "ls" })).toBe("ls");
    expect(argSummary({ content: "long text", path: "a.txt" })).toBe("a.txt");
  });

  it("falls back to the first text argument, or nothing", () => {
    expect(argSummary({ depth: 2, folder: "projects" })).toBe("projects");
    expect(argSummary({ all: true })).toBe("");
    expect(argSummary()).toBe("");
    expect(argSummary({ path: "" })).toBe("");
  });
});

describe("tokens", () => {
  it("shortens thousands", () => {
    expect(tokens(0)).toBe("0");
    expect(tokens()).toBe("0");
    expect(tokens(999)).toBe("999");
    expect(tokens(1000)).toBe("1.0k");
    expect(tokens(12_345)).toBe("12.3k");
  });
});
