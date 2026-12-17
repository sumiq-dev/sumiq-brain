"use client";

import { useEffect, useRef, useState } from "react";
import { api, FilingChange, Saved, Undone } from "@/lib/api";
import { usePopover } from "./Controls";
import { NoteChip } from "./Notes";

/** What the top bar says about a saved conversation. */
export function savedLabel(saved: Saved): string {
  if (saved.status === "filing") return "Filing into the brain…";
  if (saved.status === "waiting") return saved.undone ? "Saved, filing undone" : "Saved, not filed yet";
  const notes = saved.notes.length;
  return `In the brain · ${notes} ${notes === 1 ? "note" : "notes"}`;
}

const CHANGE_LABELS = { created: "New", updated: "Updated", removed: "Removed" };

/** One note the librarian touched, with what it changed in it on request. */
function ChangeRow({
  threadId,
  change,
  onFail,
}: {
  threadId: string;
  change: FilingChange;
  onFail: (e: unknown) => void;
}) {
  const [diff, setDiff] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const toggle = () => {
    setOpen(!open);
    if (diff === null) {
      api
        .filingDiff(threadId, change.path)
        .then((d) => setDiff(d.diff))
        .catch(onFail);
    }
  };
  return (
    <li className="filing-row">
      <div className="filing-head">
        <span className={`filing-kind ${change.change}`}>{CHANGE_LABELS[change.change]}</span>
        {change.change === "removed" ? (
          <span className="filing-gone">{change.title}</span>
        ) : (
          <NoteChip target={change.path}>{change.title}</NoteChip>
        )}
        <button
          className="filing-count"
          onClick={toggle}
          aria-expanded={open}
          aria-label={`+${change.added} −${change.removed}, what changed in ${change.title}`}
          title="Show what changed"
        >
          +{change.added} −{change.removed}
        </button>
      </div>
      {change.changed_since && <p className="filing-note">Changed again since. Undo leaves it as it is.</p>}
      {open && diff !== null && (
        <pre className="filing-diff">
          {diff.split("\n").map((line, n) => (
            <span
              key={n}
              className={
                line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : line.startsWith("@@") ? "hunk" : ""
              }
            >
              {line + "\n"}
            </span>
          ))}
        </pre>
      )}
    </li>
  );
}

/**
 * Saves the open conversation into the brain and shows how far that is: the transcript is stored at
 * once, then the librarian files what is worth keeping into notes, which takes a while.
 */
export function SaveToBrain({
  threadId,
  saved,
  disabled,
  onChange,
  onFail,
}: {
  threadId: string;
  saved: Saved | null;
  disabled: boolean; // an answer is being written
  onChange: (saved: Saved | null) => void;
  onFail: (e: unknown) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const box = usePopover(open, setOpen);
  const filing = saved?.status === "filing";
  const filed = saved?.status === "filed";
  const [changes, setChanges] = useState<FilingChange[] | null>(null); // what the librarian changed
  const [undone, setUndone] = useState<Undone | null>(null); // what taking it back did

  // When the librarian finishes while the conversation is open, show what it did.
  const was = useRef(saved?.status);
  useEffect(() => {
    if (was.current === "filing" && saved?.status === "filed") setOpen(true);
    was.current = saved?.status;
  }, [saved?.status]);

  // The list is read when the panel opens: the notes may have changed since the last look.
  useEffect(() => {
    if (!open || !filed) return;
    let current = true;
    api
      .filing(threadId)
      .then((c) => current && setChanges(c))
      .catch(() => current && setChanges(null)); // the list is an extra: the panel works without it
    return () => {
      current = false;
    };
  }, [open, filed, threadId, saved?.summary]);

  const undo = async () => {
    const n = changes?.length ?? 0;
    const ask = `Put ${n === 1 ? "this note" : `these ${n} notes`} back as ${n === 1 ? "it was" : "they were"} before the librarian filed this conversation? The transcript stays in the brain.`;
    if (!confirm(ask)) return;
    setBusy(true);
    try {
      const result = await api.undoFiling(threadId);
      setUndone(result);
      setChanges(null);
      onChange(result.saved);
    } catch (e) {
      onFail(e);
    } finally {
      setBusy(false);
    }
  };

  // The librarian works in the background: ask how far it is until it is done.
  const report = useRef({ onChange, onFail });
  useEffect(() => {
    report.current = { onChange, onFail };
  });
  useEffect(() => {
    if (!filing) return;
    const timer = setInterval(
      () =>
        api
          .saved(threadId)
          .then((s) => report.current.onChange(s))
          .catch((e) => report.current.onFail(e)),
      1500,
    );
    return () => clearInterval(timer);
  }, [filing, threadId]);

  const save = async () => {
    setBusy(true);
    setUndone(null);
    try {
      onChange(await api.save(threadId));
    } catch (e) {
      onFail(e);
    } finally {
      setBusy(false);
    }
  };

  if (!saved) {
    return (
      <button className="btn small save-brain" onClick={save} disabled={disabled || busy}>
        Save to brain
      </button>
    );
  }
  const again = saved.status === "waiting" ? "File now" : !saved.up_to_date ? "Save new messages" : null;
  return (
    <div className="saved" ref={box}>
      <button
        className={`saved-state ${saved.status}`}
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        aria-live="polite"
      >
        {savedLabel(saved)}
      </button>
      {again && !filing && (
        <button className="btn small save-brain" onClick={save} disabled={disabled || busy}>
          {again}
        </button>
      )}
      {open && (
        <div className="saved-panel" role="dialog" aria-label="Saved to the brain">
          <div className="panel-title">Conversation</div>
          <p className="saved-line">
            <NoteChip target={saved.name} />
          </p>
          <p className="saved-text">
            {saved.status === "filed" && saved.summary}
            {saved.status === "filing" &&
              "The transcript is in the brain. The librarian is reading it and filing what matters into notes."}
            {saved.status === "waiting" &&
              (saved.undone
                ? "The transcript is in the brain. You took the filing back, so your notes are as they were before it. “File now” files it again."
                : `The transcript is in the brain, but it couldn't be filed into notes yet${saved.detail ? `: ${saved.detail}` : "."}`)}
          </p>
          {undone && undone.skipped.length > 0 && (
            <>
              <div className="panel-title">Left as they are</div>
              <p className="saved-text">These notes were changed again after the filing, so they were not put back:</p>
              <p className="saved-line">
                {undone.skipped.map((path) => (
                  <NoteChip key={path} target={path}>
                    {path.slice(path.lastIndexOf("/") + 1).replace(/\.md$/, "")}
                  </NoteChip>
                ))}
              </p>
            </>
          )}
          {saved.status === "filed" && !saved.up_to_date && (
            <p className="saved-text">Messages since then are not in the brain yet.</p>
          )}
          {saved.notes.length > 0 && (
            <>
              <div className="panel-title">Filed into</div>
              <p className="saved-line">
                {saved.notes.map((n) => (
                  <NoteChip key={n} target={n} />
                ))}
              </p>
            </>
          )}
          {saved.journal.length > 0 && (
            <>
              <div className="panel-title">Journal</div>
              <p className="saved-line">
                {saved.journal.map((n) => (
                  <NoteChip key={n} target={n} />
                ))}
              </p>
            </>
          )}
          {filed && changes && changes.length > 0 && (
            <>
              <div className="panel-title">What the librarian changed</div>
              <ul className="filing-list">
                {changes.map((c) => (
                  <ChangeRow key={c.path} threadId={threadId} change={c} onFail={onFail} />
                ))}
              </ul>
              <div className="filing-actions">
                <button className="btn small" onClick={undo} disabled={disabled || busy}>
                  Undo filing
                </button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
