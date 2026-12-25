"use client";

// A list of what an agent changed in the brain (the librarian filing a conversation, the gardener
// tidying up): one row per note, with the difference on request.

import { useState } from "react";
import type { FilingChange } from "@/lib/api";
import { NoteChip } from "./Notes";

const CHANGE_LABELS = { created: "New", updated: "Updated", removed: "Removed", moved: "Moved" };

const folderOf = (path: string) => path.slice(0, Math.max(0, path.lastIndexOf("/"))) || "the top level";

export function ChangeRow({
  change,
  loadDiff,
  onUndo,
  disabled,
  onFail,
}: {
  change: FilingChange;
  loadDiff: () => Promise<string>;
  onUndo?: () => Promise<void>;
  disabled?: boolean;
  onFail: (e: unknown) => void;
}) {
  const [diff, setDiff] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [undoing, setUndoing] = useState(false);
  const toggle = () => {
    setOpen(!open);
    if (diff === null) loadDiff().then(setDiff).catch(onFail);
  };
  const undoOne = async () => {
    if (!onUndo) return;
    setUndoing(true);
    try {
      await onUndo();
    } catch (e) {
      onFail(e);
    } finally {
      setUndoing(false);
    }
  };
  const untouched = change.added === 0 && change.removed === 0; // moved, and nothing else
  return (
    <li className="filing-row">
      <div className="filing-head">
        <span className={`filing-kind ${change.change}`}>{CHANGE_LABELS[change.change]}</span>
        {change.change === "removed" ? (
          <span className="filing-gone">{change.title}</span>
        ) : (
          <NoteChip target={change.path}>{change.title}</NoteChip>
        )}
        {!untouched && (
          <button
            className="filing-count"
            onClick={toggle}
            aria-expanded={open}
            aria-label={`+${change.added} −${change.removed}, what changed in ${change.title}`}
            title="Show what changed"
          >
            +{change.added} −{change.removed}
          </button>
        )}
        {onUndo && !change.changed_since && (
          <button
            className="btn-text repo-revert"
            disabled={disabled || undoing}
            onClick={undoOne}
            title={`Undo changes to ${change.title}`}
          >
            Undo
          </button>
        )}
      </div>
      {change.from && (
        <p className="filing-note">
          From {folderOf(change.from)} to {folderOf(change.path)}
        </p>
      )}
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
