"use client";

import { useEffect, useRef, useState } from "react";
import { api, Saved } from "@/lib/api";
import { usePopover } from "./Controls";

/** What the top bar says about a saved conversation. */
export function savedLabel(saved: Saved): string {
  if (saved.status === "filing") return "Filing into the brain…";
  if (saved.status === "waiting") return "Saved, not filed yet";
  const notes = saved.notes.length;
  return `In the brain · ${notes} ${notes === 1 ? "note" : "notes"}`;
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
            <span className="note-chip">{saved.name}</span>
          </p>
          <p className="saved-text">
            {saved.status === "filed" && saved.summary}
            {saved.status === "filing" &&
              "The transcript is in the brain. The librarian is reading it and filing what matters into notes."}
            {saved.status === "waiting" &&
              `The transcript is in the brain, but it couldn't be filed into notes yet${saved.detail ? `: ${saved.detail}` : "."}`}
          </p>
          {saved.status === "filed" && !saved.up_to_date && (
            <p className="saved-text">Messages since then are not in the brain yet.</p>
          )}
          {saved.notes.length > 0 && (
            <>
              <div className="panel-title">Filed into</div>
              <p className="saved-line">
                {saved.notes.map((n) => (
                  <span key={n} className="note-chip">
                    {n}
                  </span>
                ))}
              </p>
            </>
          )}
        </div>
      )}
    </div>
  );
}
