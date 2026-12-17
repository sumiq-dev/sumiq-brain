// [[note-name]] and [[path|Alias]] become chips that open the note (see components/Notes.tsx).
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

/** A file's size the way a file manager shows it. */
export function fileSize(bytes: number): string {
  if (bytes < 1000) return `${bytes} B`;
  if (bytes < 1_000_000) return `${Math.round(bytes / 1000)} KB`;
  return `${(bytes / 1_000_000).toFixed(1)} MB`;
}

export function tokens(n = 0): string {
  return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
}
