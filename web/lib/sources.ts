import type { Item, Source } from "./api";

const MAX_SOURCES = 8;
const MAX_UNCITED_RESULTS = 5;

/** The site a page is on, without "www.": what a reader recognizes a source by. */
export function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

const withoutSlash = (url: string) => url.replace(/\/+$/, "");

/**
 * The web pages one answer drew on, from the tool results of its turn: pages the agent read, and
 * search results the answer names by address. An answer that names none of its search results
 * was written from the snippets alone, so the first few results are listed instead.
 */
export function answerSources(turn: Item[]): Source[] {
  const answer = turn
    .filter((i) => i.kind === "assistant")
    .map((i) => i.text || "")
    .join("\n");
  const seen = new Set<string>();
  const pages: Source[] = [];
  const cited: Source[] = [];
  const results: Source[] = [];
  for (const item of turn) {
    if (item.kind !== "tool_result" || item.is_error) continue;
    for (const source of item.sources || []) {
      const key = withoutSlash(source.url);
      if (!/^https?:\/\//.test(source.url) || seen.has(key)) continue;
      seen.add(key);
      if (source.kind === "page") pages.push(source);
      else if (answer.includes(key)) cited.push(source);
      else results.push(source);
    }
  }
  const used = [...pages, ...cited];
  return (used.length ? used : results.slice(0, MAX_UNCITED_RESULTS)).slice(0, MAX_SOURCES);
}

/**
 * Where the sources of each answer go: the position of a turn's last assistant message, mapped to
 * that turn's sources. A turn that is still being answered has none yet.
 */
export function sourcesByAnswer(items: Item[], running: boolean): Map<number, Source[]> {
  const out = new Map<number, Source[]>();
  let start = 0;
  const close = (end: number, finished: boolean) => {
    if (!finished) return;
    const turn = items.slice(start, end);
    const last = turn.map((i) => i.kind).lastIndexOf("assistant");
    if (last < 0) return;
    const sources = answerSources(turn);
    if (sources.length) out.set(start + last, sources);
  };
  items.forEach((item, n) => {
    if (item.kind !== "user") return;
    close(n, true);
    start = n;
  });
  close(items.length, !running);
  return out;
}
