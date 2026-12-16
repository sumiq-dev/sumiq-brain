"use client";

import type { Attachment } from "@/lib/api";
import { fileSize } from "@/lib/format";

/** A file in the message box: being uploaded, uploaded, or refused. */
export type Pending = { key: string; name: string; size: number; file?: Attachment; error?: string };

export const PaperclipIcon = () => (
  <svg viewBox="0 0 16 16" aria-hidden className="icon">
    <path
      d="M13 7.5 7.9 12.6a3 3 0 0 1-4.3-4.2l5.3-5.3a2 2 0 0 1 2.9 2.8L6.6 11.1a1 1 0 0 1-1.5-1.4l4.7-4.6"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </svg>
);

/** What the chip says under the name: the size, or why the model can't read the file. */
export function attachmentNote(file: Attachment): string {
  if (file.kind === "image") return `Image · ${fileSize(file.size)}`;
  if (file.kind === "file") return `${fileSize(file.size)} · no readable text`;
  return fileSize(file.size);
}

/** The files waiting in the message box, each with a way to take it out again. */
export function PendingFiles({ files, onRemove }: { files: Pending[]; onRemove: (key: string) => void }) {
  if (!files.length) return null;
  return (
    <ul className="attachments pending" aria-label="Attached files">
      {files.map((f) => (
        <li key={f.key} className={`attachment${f.error ? " failed" : ""}${!f.file && !f.error ? " uploading" : ""}`}>
          <span className="attachment-name" title={f.name}>
            {f.name}
          </span>
          <span className="attachment-note" role={f.error ? "alert" : undefined}>
            {f.error || (f.file ? attachmentNote(f.file) : "Uploading…")}
          </span>
          <button className="attachment-remove" aria-label={`Remove ${f.name}`} onClick={() => onRemove(f.key)}>
            ×
          </button>
        </li>
      ))}
    </ul>
  );
}

/** The files that went with a message, above its text. */
export function AttachedFiles({ files }: { files: Attachment[] }) {
  return (
    <ul className="attachments" aria-label="Attached files">
      {files.map((f) => (
        <li key={f.id} className="attachment">
          <span className="attachment-name" title={f.name}>
            {f.name}
          </span>
          <span className="attachment-note">{attachmentNote(f)}</span>
        </li>
      ))}
    </ul>
  );
}
