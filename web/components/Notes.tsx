"use client";

// Notes named in the chat: a chip for each ([[note-name]] in an answer, the notes a conversation was
// filed into), and the panel beside the conversation that shows the one that was clicked.

import { createContext, type ReactNode, useContext, useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, Note, Unauthorized } from "@/lib/api";
import { withNoteLinks } from "@/lib/format";

/** What a click on a note's chip does with the note's name or path. Without one, chips are plain labels. */
const NoteOpener = createContext<((target: string) => void) | null>(null);
export const NoteLinks = NoteOpener.Provider;

export function NoteChip({ target, children }: { target: string; children?: ReactNode }) {
  const open = useContext(NoteOpener);
  if (!open) {
    return (
      <span className="note-chip" title={target}>
        {children ?? target}
      </span>
    );
  }
  return (
    <button type="button" className="note-chip" title={target} onClick={() => open(target)}>
      {children ?? target}
    </button>
  );
}

export function Markdown({ text }: { text: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a({ href, children }) {
            if (href?.startsWith("#note:")) {
              return <NoteChip target={decodeURIComponent(href.slice(6))}>{children}</NoteChip>;
            }
            return (
              <a href={href} target="_blank" rel="noopener noreferrer">
                {children}
              </a>
            );
          },
        }}
      >
        {withNoteLinks(text)}
      </ReactMarkdown>
    </div>
  );
}

/**
 * One note, beside the conversation. Links in its text open the next note in the same panel; `onBack`
 * is there when it was reached that way.
 */
export function NotePanel({
  target,
  onBack,
  onClose,
  onMap,
  onFail,
}: {
  target: string; // a note's name or path, as the chip had it
  onBack?: () => void;
  onClose: () => void;
  onMap: (path: string) => void; // show this note on the brain map
  onFail: (e: unknown) => void;
}) {
  const [found, setFound] = useState<{ target: string; note: Note | null } | null>(null);
  useEffect(() => {
    let current = true;
    api
      .note(target)
      .then((note) => current && setFound({ target, note }))
      .catch((e) => {
        if (e instanceof Unauthorized) onFail(e);
        else if (current) setFound({ target, note: null }); // no such note: the panel says so
      });
    return () => {
      current = false;
    };
  }, [target, onFail]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented) onClose();
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, [onClose]);

  const loaded = found?.target === target ? found : null;
  const note = loaded?.note;
  return (
    <aside className="note-panel" aria-label="Note">
      <div className="note-panel-bar">
        {onBack && (
          <button className="btn-text" onClick={onBack}>
            ← Back
          </button>
        )}
        {note && (
          <button className="btn-text" onClick={() => onMap(note.id)}>
            Show on map
          </button>
        )}
        <button className="btn-text note-panel-close" onClick={onClose} aria-label="Close note">
          ×
        </button>
      </div>
      {!loaded && <p className="note-panel-hint">Reading…</p>}
      {loaded && !note && (
        <div className="note-panel-missing" role="status">
          <h2>{target}</h2>
          <p>There is no note with this name in the brain. It may have been renamed or removed, or not written yet.</p>
        </div>
      )}
      {note && (
        <article className="note-panel-body">
          <h2>{note.title}</h2>
          {note.summary && <p className="note-panel-summary">{note.summary}</p>}
          <p className="note-panel-facts">
            <span className="note-panel-path">{note.id}</span>
            {note.updated && <span>Updated {note.updated}</span>}
          </p>
          <Markdown text={note.body} />
        </article>
      )}
    </aside>
  );
}
