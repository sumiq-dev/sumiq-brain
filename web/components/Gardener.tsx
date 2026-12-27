"use client";

// The gardener's window, opened from the Brain view: what its last run found, fixed and left, what it suggests, and a way to start
// a run or take one back. Below that, the notes agents reached only through search (the miss log).

import { useCallback, useEffect, useRef, useState } from "react";
import { api, GardenerReport, GardenerState, Miss, Unauthorized } from "@/lib/api";
import { ChangeRow } from "./Changes";
import { NoteChip, NoteLinks } from "./Notes";

const when = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

const problems = (n: number) => `${n} ${n === 1 ? "problem" : "problems"}`;

/** The folder an index path stands for, in words. */
export const folderName = (index: string) => index.replace(/\/?index\.md$/, "") || "the top level";

/** How a note was found by search, in one line: the words, how often, and where the agent had looked. */
export function missed(miss: Miss): string {
  const words = miss.queries.map((q) => `“${q}”`).join(", ");
  const times = miss.count === 1 ? "once" : `${miss.count} times`;
  const looked = miss.tried.length
    ? `after looking in ${miss.tried.map(folderName).join(", ")}`
    : "without looking through the folders first";
  return `Searched for ${words} · ${times} · ${looked}`;
}

/** One sentence for what a run came to. */
export function outcome(report: GardenerReport): string {
  if (report.undone) return "Taken back: the notes are as they were before this run.";
  if (report.status === "tidy") {
    return report.left.length
      ? `Nothing it could fix. ${problems(report.left.length)} left for you.`
      : "Nothing to do: the brain is tidy.";
  }
  if (report.status === "failed") return "The run could not finish.";
  if (report.status === "fixed") return `Fixed ${problems(report.fixed)}.`;
  return `Fixed ${report.fixed} of ${problems(report.found)}. Some are left.`;
}

export function GardenerDialog({
  onClose,
  onNote,
  onChanged,
  onFail,
}: {
  onClose: () => void;
  onNote: (target: string) => void; // a note in the lists was clicked
  onChanged?: () => void; // a run or an undo changed the brain
  onFail: (e: unknown) => void;
}) {
  const [state, setState] = useState<GardenerState | null>(null);
  const [mergeMode, setMergeMode] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const fail = useCallback(
    (e: unknown) => (e instanceof Unauthorized ? onFail(e) : setError(e instanceof Error ? e.message : String(e))),
    [onFail],
  );
  const refresh = useCallback(() => api.gardener().then(setState).catch(fail), [fail]);
  useEffect(() => {
    refresh();
  }, [refresh]);
  // A run takes a while: look again until it is done.
  const running = !!state?.running;
  const changed = useRef(onChanged);
  useEffect(() => {
    changed.current = onChanged;
  });
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(refresh, 1500);
    return () => {
      clearInterval(timer);
      changed.current?.(); // the run is over: the map may be out of date
    };
  }, [running, refresh]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault(); // this window closes, not the note behind it
      onClose();
    };
    document.addEventListener("keydown", key, true);
    return () => document.removeEventListener("keydown", key, true);
  }, [onClose]);

  const effectiveMerge = mergeMode ?? Boolean(state?.allow_merges);

  const run = async () => {
    setError(null);
    try {
      await api.runGardener(effectiveMerge);
      setState((was) => (was ? { ...was, running: true } : was));
    } catch (e) {
      fail(e);
    }
  };
  const undo = async (report: GardenerReport) => {
    const n = report.changes?.length ?? 0;
    if (!confirm(`Take this run back? ${n === 1 ? "The note" : `The ${n} notes`} it changed will be as before.`))
      return;
    setBusy(true);
    setError(null);
    try {
      const result = await api.undoGardener(report.run);
      if (result.skipped.length) {
        setError(`Left as they are, because they changed since: ${result.skipped.join(", ")}`);
      }
      await refresh();
      onChanged?.();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  const forget = async (note?: string) => {
    setBusy(true);
    setError(null);
    try {
      await api.forgetMisses(note);
      await refresh();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  const last = state?.reports[0];
  const misses = state?.misses ?? [];
  const earlier = state?.reports.slice(1, 8) ?? [];
  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal gardener" role="dialog" aria-label="Gardener">
        <div className="modal-head">
          <h2>Gardener</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>
        <p className="muted">
          Keeps the brain easy to navigate: brings folder indexes up to date, splits ones that got too long, repairs
          links that lead nowhere. By default it never deletes or merges notes (unless you enable merges below), and a
          model is only used when there is something to fix.{" "}
          {state &&
            (state.every_hours > 0
              ? `It runs by itself every ${state.every_hours} hours.`
              : "It only runs when you start it.")}
        </p>
        <div className="gardener-run">
          <button className="btn primary" onClick={run} disabled={!state || running}>
            {running ? "Working…" : "Run now"}
          </button>
          <label className="gardener-merge-toggle">
            <input
              type="checkbox"
              checked={effectiveMerge}
              disabled={!state || running}
              onChange={(e) => setMergeMode(e.target.checked)}
            />
            <span>Include merges &amp; tiny folders</span>
          </label>
          {last && !running && <span className="muted">Last run {when(last.started)}</span>}
        </div>
        {error && (
          <p className="err" role="alert">
            {error}
          </p>
        )}
        {state && !last && !running && <p className="muted">It has not run yet.</p>}

        {/* Clicking a note closes this window and opens the note on the map. */}
        <NoteLinks
          value={(target) => {
            onNote(target);
            onClose();
          }}
        >
          {last && (
            <section className="gardener-section" aria-label="Last run">
              <p className={`gardener-outcome ${last.undone ? "undone" : last.status}`}>{outcome(last)}</p>
              {last.detail && <p className="gardener-detail">{last.detail}</p>}
              {!last.undone && !!last.changes?.length && (
                <>
                  <h3>What it changed</h3>
                  <ul className="filing-list">
                    {last.changes.map((c) => (
                      <ChangeRow
                        key={c.path}
                        change={c}
                        loadDiff={() => api.gardenerDiff(last.run, c.path).then((d) => d.diff)}
                        onFail={fail}
                      />
                    ))}
                  </ul>
                  <div className="filing-actions">
                    <button className="btn small" onClick={() => undo(last)} disabled={busy || running}>
                      Undo this run
                    </button>
                  </div>
                </>
              )}
              {last.left.length > 0 && (
                <>
                  <h3>Left for you</h3>
                  <ul className="gardener-list">
                    {last.left.map((i) => (
                      <li key={`${i.kind}|${i.path}|${i.message}`}>
                        <NoteChip target={i.path}>{i.path}</NoteChip>
                        <span>
                          {i.message}
                          {i.reason && <small> · {i.reason}</small>}
                        </span>
                      </li>
                    ))}
                  </ul>
                </>
              )}
              {last.proposals.length > 0 && (
                <>
                  <h3>Possibly the same subject</h3>
                  <p className="muted">These notes carry the same title. Whether to merge them is yours to decide.</p>
                  <ul className="gardener-list">
                    {last.proposals.map((p) => (
                      <li key={p.notes.join("|")}>
                        {p.notes.map((n) => (
                          <NoteChip key={n} target={n}>
                            {n.replace(/\.md$/, "")}
                          </NoteChip>
                        ))}
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </section>
          )}
          {misses.length > 0 && (
            <section className="gardener-section" aria-label="Found only by search">
              <h3>Found only by search</h3>
              <p className="muted">
                An agent opened these notes because a search turned them up; no folder index or link it had read led
                there. A sharper one-line summary or a better folder would. Nothing is changed for you.
              </p>
              <ul className="gardener-list gardener-misses">
                {misses.map((m) => (
                  <li key={m.note}>
                    <NoteChip target={m.note}>{m.title}</NoteChip>
                    <span>{missed(m)}</span>
                    <button
                      className="btn small"
                      onClick={() => forget(m.note)}
                      disabled={busy}
                      aria-label={`Seen, take ${m.title} off the list`}
                    >
                      Seen
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </NoteLinks>

        {earlier.length > 0 && (
          <section className="gardener-section" aria-label="Earlier runs">
            <h3>Earlier runs</h3>
            <ul className="gardener-earlier">
              {earlier.map((r) => (
                <li key={r.run}>
                  <span>{when(r.started)}</span>
                  <span>{outcome(r)}</span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </div>
  );
}
