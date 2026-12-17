"use client";

// The Projects window: the folders of code agents work on. Add one (an empty repository, a folder that is
// there already, or a clone), have an agent write its code map into the brain, start a conversation in it.

import { useCallback, useEffect, useState } from "react";
import { api, Project, ProjectsState, Unauthorized } from "@/lib/api";
import { NoteChip, NoteLinks } from "./Notes";

const when = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

/** One line on the state of a project's code map. */
export function mapState(p: Project): string {
  if (p.mapping) return "Being mapped…";
  if (p.missing) return "Its folder is gone.";
  if (!p.map) return "No code map yet: the agent has to look around every time.";
  const since =
    p.commits_since_map == null
      ? ""
      : p.commits_since_map === 0
        ? " · up to date with the code"
        : ` · ${p.commits_since_map} ${p.commits_since_map === 1 ? "commit" : "commits"} since`;
  return `Mapped${p.mapped_at ? ` ${when(p.mapped_at)}` : ""}${since}`;
}

type Source = "new" | "folder" | "clone";

export function ProjectsDialog({
  onClose,
  onChat,
  onThread,
  onNote,
  onChanged,
  onFail,
}: {
  onClose: () => void;
  onChat: (recipe: string) => void; // start a conversation in a project
  onThread: (thread: string) => void; // open a conversation (a mapping run)
  onNote: (target: string) => void; // open a note beside the chat
  onChanged: () => void; // projects were added or removed
  onFail: (e: unknown) => void;
}) {
  const [state, setState] = useState<ProjectsState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [source, setSource] = useState<Source>("new");
  const [folder, setFolder] = useState("");
  const [url, setUrl] = useState("");

  const fail = useCallback(
    (e: unknown) => (e instanceof Unauthorized ? onFail(e) : setError(e instanceof Error ? e.message : String(e))),
    [onFail],
  );
  const refresh = useCallback(() => api.projects().then(setState).catch(fail), [fail]);
  useEffect(() => {
    refresh();
  }, [refresh]);
  // A mapping run takes a while: look again until it is done.
  const mapping = !!state?.projects.some((p) => p.mapping);
  useEffect(() => {
    if (!mapping) return;
    const timer = setInterval(refresh, 2000);
    return () => clearInterval(timer);
  }, [mapping, refresh]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault(); // this window closes, not the note behind it
      onClose();
    };
    document.addEventListener("keydown", key, true);
    return () => document.removeEventListener("keydown", key, true);
  }, [onClose]);

  const folders = state?.folders ?? [];
  const picked = folder || folders[0] || "";
  const ready =
    !busy && (source === "folder" ? !!picked : !!name.trim()) && (source !== "clone" || url.trim().length > 0);

  const add = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.addProject({
        name: name.trim() || picked,
        folder: source === "folder" ? picked : undefined,
        git_url: source === "clone" ? url.trim() : undefined,
      });
      setName("");
      setUrl("");
      setFolder("");
      await refresh();
      onChanged();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };
  const map = async (p: Project) => {
    setError(null);
    try {
      const run = await api.mapProject(p.id);
      onChanged();
      onThread(run.thread);
      onClose();
    } catch (e) {
      fail(e);
    }
  };
  const remove = async (p: Project) => {
    if (!confirm(`Remove "${p.name}" from the projects? Its folder and its notes in the brain stay as they are.`))
      return;
    setError(null);
    try {
      await api.removeProject(p.id);
      await refresh();
      onChanged();
    } catch (e) {
      fail(e);
    }
  };

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal projects" role="dialog" aria-label="Projects">
        <div className="modal-head">
          <h2>Projects</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>
        <p className="muted">
          Code that agents work on. A conversation in a project can read, change and run things in that one folder and
          nowhere else. Its code map, a note in the brain that says where things are, is what the agent starts from.
        </p>
        {error && (
          <p className="err" role="alert">
            {error}
          </p>
        )}
        {state && state.projects.length === 0 && <p className="muted">No projects yet.</p>}

        {/* Clicking a note closes this window and opens the note beside the chat. */}
        <NoteLinks
          value={(target) => {
            onNote(target);
            onClose();
          }}
        >
          <ul className="project-list">
            {state?.projects.map((p) => (
              <li key={p.id} className="project" aria-label={p.name}>
                <div className="project-head">
                  <strong>{p.name}</strong>
                  <span className="muted">
                    {p.folder}
                    {p.branch && ` · ${p.branch}`}
                    {!!p.changed_files && ` · ${p.changed_files} uncommitted`}
                  </span>
                </div>
                <p className="project-map">
                  {mapState(p)} {p.map && <NoteChip target={p.map}>Code map</NoteChip>}
                </p>
                <div className="project-actions">
                  <button
                    className="btn small primary"
                    disabled={p.missing}
                    onClick={() => {
                      onChat(p.recipe);
                      onClose();
                    }}
                  >
                    New chat
                  </button>
                  {p.mapping && p.map_thread ? (
                    <button
                      className="btn small"
                      onClick={() => {
                        onThread(p.map_thread!);
                        onClose();
                      }}
                    >
                      Watch
                    </button>
                  ) : (
                    <button className="btn small" disabled={p.missing || p.mapping} onClick={() => map(p)}>
                      {p.map ? "Refresh map" : "Map"}
                    </button>
                  )}
                  <button className="btn-text" onClick={() => remove(p)} aria-label={`Remove ${p.name}`}>
                    Remove
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </NoteLinks>

        <form
          className="project-add"
          aria-label="Add a project"
          onSubmit={(e) => {
            e.preventDefault();
            if (ready) add();
          }}
        >
          <h3>Add a project</h3>
          <div className="project-source" role="radiogroup" aria-label="Where the code comes from">
            {(
              [
                ["new", "New, empty"],
                ["folder", "A folder that is there"],
                ["clone", "Clone a repository"],
              ] as [Source, string][]
            ).map(([value, label]) => (
              <label key={value}>
                <input type="radio" name="source" checked={source === value} onChange={() => setSource(value)} />
                {label}
              </label>
            ))}
          </div>
          {source === "folder" &&
            (folders.length ? (
              <label className="field">
                <span className="field-label">Folder in {state?.root}</span>
                <select value={picked} onChange={(e) => setFolder(e.target.value)}>
                  {folders.map((f) => (
                    <option key={f} value={f}>
                      {f}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              <p className="muted">
                There is no folder in {state?.root} that isn&apos;t a project yet. Put the code there first.
              </p>
            ))}
          {source === "clone" && (
            <label className="field">
              <span className="field-label">Repository address (https)</span>
              <input
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://github.com/someone/project.git"
              />
            </label>
          )}
          <label className="field">
            <span className="field-label">{source === "folder" ? "Name (default: the folder's)" : "Name"}</span>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Atlas" />
          </label>
          <button className="btn primary" type="submit" disabled={!ready}>
            {busy ? (source === "clone" ? "Cloning…" : "Adding…") : "Add project"}
          </button>
        </form>
      </div>
    </div>
  );
}
