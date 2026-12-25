"use client";

import { useCallback, useEffect, useState } from "react";
import { api, RepoChangesState, RepoFileChange } from "@/lib/api";
import { usePopover } from "./Controls";

const STATUS_LABELS: Record<RepoFileChange["status"], string> = {
  modified: "Changed",
  added: "Added",
  untracked: "New",
  deleted: "Removed",
  renamed: "Renamed",
};

const STATUS_CLASS: Record<RepoFileChange["status"], string> = {
  modified: "updated",
  added: "created",
  untracked: "created",
  deleted: "removed",
  renamed: "moved",
};

function RepoChangeRow({
  file,
  projectId,
  disabled,
  onReverted,
  onFail,
}: {
  file: RepoFileChange;
  projectId: string;
  disabled: boolean;
  onReverted: () => void;
  onFail: (e: unknown) => void;
}) {
  const [open, setOpen] = useState(false);
  const [diff, setDiff] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next && diff === null) {
      api
        .projectDiff(projectId, file.path)
        .then((d) => setDiff(d.diff))
        .catch(onFail);
    }
  };

  const revert = async () => {
    const ask =
      file.status === "untracked"
        ? `Delete untracked file "${file.path}"?`
        : `Revert uncommitted changes in "${file.path}" back to HEAD?`;
    if (!confirm(ask)) return;
    setBusy(true);
    try {
      await api.projectRevert(projectId, file.path);
      onReverted();
    } catch (e) {
      onFail(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="filing-row">
      <div className="filing-head">
        <span className={`filing-kind ${STATUS_CLASS[file.status]}`}>{STATUS_LABELS[file.status]}</span>
        <button className="repo-path" onClick={toggle} aria-expanded={open} title={file.path}>
          {file.path}
        </button>
        <button
          className="filing-count"
          onClick={toggle}
          aria-expanded={open}
          aria-label={`+${file.added} −${file.removed}, diff for ${file.path}`}
          title="Show diff"
        >
          +{file.added} −{file.removed}
        </button>
        <button
          className="btn-text repo-revert"
          disabled={disabled || busy}
          onClick={revert}
          title={`Revert ${file.path}`}
        >
          Revert
        </button>
      </div>
      {open && diff !== null && (
        <pre className="filing-diff">
          {diff.split("\n").map((line, n) => (
            <span
              key={n}
              className={
                line.startsWith("+") && !line.startsWith("+++")
                  ? "add"
                  : line.startsWith("-") && !line.startsWith("---")
                    ? "del"
                    : line.startsWith("@@")
                      ? "hunk"
                      : ""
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

/** Uncommitted changes in the active project's repository, with per-file diff and revert. */
export function RepoChanges({
  projectId,
  disabled,
  refreshKey,
  onFail,
}: {
  projectId: string;
  disabled: boolean;
  refreshKey: number;
  onFail: (e: unknown) => void;
}) {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<RepoChangesState | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const box = usePopover(open, setOpen);

  const load = useCallback(() => {
    setLoading(true);
    api
      .projectChanges(projectId)
      .then(setState)
      .catch(() => setState(null))
      .finally(() => setLoading(false));
  }, [projectId]);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  useEffect(() => {
    if (open) load();
  }, [open, load]);

  if (!state?.git) return null;
  const count = state.files.length;

  const revertAll = async () => {
    if (!confirm(`Revert all ${count} uncommitted ${count === 1 ? "file" : "files"} back to HEAD?`)) return;
    setBusy(true);
    setNotice(null);
    try {
      await api.projectRevert(projectId);
      load();
    } catch (e) {
      onFail(e);
    } finally {
      setBusy(false);
    }
  };

  const commit = async () => {
    const trimmed = message.trim();
    if (!trimmed) return;
    setBusy(true);
    setNotice(null);
    try {
      const res = await api.projectCommit(projectId, trimmed);
      setMessage("");
      setNotice(`Committed ${res.commit}: ${res.subject}`);
      load();
    } catch (e) {
      onFail(e);
    } finally {
      setBusy(false);
    }
  };

  const push = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const res = await api.projectPush(projectId);
      setNotice(`Pushed ${res.branch} to ${res.remote}`);
      load();
    } catch (e) {
      onFail(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="saved repo-changes" ref={box}>
      <button
        className={`saved-state${count > 0 ? " waiting" : ""}`}
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        title={state.branch ? `Uncommitted changes on ${state.branch}` : "Uncommitted repository changes"}
      >
        {count > 0 ? `Changes · ${count}` : "Clean repo"}
      </button>
      {open && (
        <div className="saved-panel repo-panel" role="dialog" aria-label="Repository changes">
          <div className="panel-title">Repository changes{state.branch ? ` (${state.branch})` : ""}</div>
          {loading && !state.files.length ? (
            <p className="saved-text">Checking repository…</p>
          ) : count === 0 ? (
            <p className="saved-text">No uncommitted changes.</p>
          ) : (
            <ul className="filing-list">
              {state.files.map((file) => (
                <RepoChangeRow
                  key={`${file.path}:${file.status}:${file.added}:${file.removed}`}
                  file={file}
                  projectId={projectId}
                  disabled={disabled || busy}
                  onReverted={load}
                  onFail={onFail}
                />
              ))}
            </ul>
          )}
          {count > 0 && (
            <div className="repo-commit">
              <input
                type="text"
                className="repo-commit-input"
                placeholder="Commit message…"
                aria-label="Commit message"
                value={message}
                disabled={disabled || busy}
                onChange={(e) => setMessage(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && message.trim()) {
                    e.preventDefault();
                    void commit();
                  }
                }}
              />
              <button className="btn small" onClick={commit} disabled={disabled || busy || !message.trim()}>
                Commit
              </button>
            </div>
          )}
          {notice && <p className="saved-text">{notice}</p>}
          <div className="filing-actions repo-actions">
            <button className="btn small" onClick={load} disabled={loading}>
              Refresh
            </button>
            {state.branch && (
              <button className="btn small" onClick={push} disabled={disabled || busy}>
                Push
              </button>
            )}
            {count > 0 && (
              <button className="btn small" onClick={revertAll} disabled={disabled || busy}>
                Revert all
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
