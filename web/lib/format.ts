// [[note-name]] and [[path|Alias]] become chips; the brain browser will make them clickable.
export function withNoteLinks(text: string): string {
  return text.replace(/\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]/g, (_m, target: string, alias?: string) => {
    const label = (alias || target).trim().replace(/[[\]]/g, "");
    return `[${label}](#note:${encodeURIComponent(target.trim())})`;
  });
}

/** The one argument worth showing next to a tool's name. */
export function argSummary(args: Record<string, unknown> = {}): string {
  for (const key of ["command", "path", "name", "query", "url", "pattern", "file", "source"]) {
    if (typeof args[key] === "string" && args[key]) return String(args[key]);
  }
  const first = Object.values(args).find((v) => typeof v === "string");
  return typeof first === "string" ? first : "";
}

export function tokens(n = 0): string {
  return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
}
