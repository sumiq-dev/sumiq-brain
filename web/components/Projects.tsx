"use client";

// The Projects window: the folders of code agents work on. Add one (an empty repository, a folder that is
// on this machine already, or a clone), have an agent write its code map into the brain, start a conversation
// in it.

import { useCallback, useEffect, useRef, useState } from "react";
import { api, Browse, ConnectorDownload, PairingRequest, Project, ProjectsState, Unauthorized } from "@/lib/api";
import { NoteChip, NoteLinks } from "./Notes";

function detectOs(): "linux" | "macos" | "windows" {
  if (typeof navigator === "undefined") return "linux";
  const ua = navigator.userAgent.toLowerCase();
  if (ua.includes("win")) return "windows";
  if (ua.includes("mac")) return "macos";
  return "linux";
}

const when = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

/** One line on the state of a project's code map. */
export function mapState(p: Project): string {
  if (p.mapping) return "Being mapped…";
  if (p.offline) return `${p.machine_name} is not connected: start the connector on it to work in this project.`;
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
  const [url, setUrl] = useState("");
  const [browse, setBrowse] = useState<Browse | null>(null); // the folder being looked at, to pick one
  const [where, setWhere] = useState(""); // whose folders are looked at: "" the app's own, else a computer's id
  const [pairing, setPairing] = useState<{ code: string; minutes: number } | null>(null);
  const [requests, setRequests] = useState<PairingRequest[]>([]);
  const [downloads, setDownloads] = useState<ConnectorDownload[]>([]);

  const fail = useCallback(
    (e: unknown) => (e instanceof Unauthorized ? onFail(e) : setError(e instanceof Error ? e.message : String(e))),
    [onFail],
  );
  const refresh = useCallback(() => {
    api.projects().then(setState).catch(fail);
    api
      .connectorRequests()
      .then(setRequests)
      .catch(() => {});
  }, [fail]);
  useEffect(() => {
    refresh();
    api
      .connectorDownloads()
      .then((d) => setDownloads(d.items))
      .catch(() => {});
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

  const look = useCallback(
    (path?: string | null) =>
      api
        .browseFolders(path, where || null)
        .then((b) => {
          setError(null);
          setBrowse(b);
        })
        .catch((e) => {
          setBrowse(null);
          fail(e);
        }),
    [fail, where],
  );
  useEffect(() => {
    if (source === "folder") look(null);
  }, [source, look]);

  // While a code is shown, a computer may connect with it at any moment: look for it.
  const known = state?.machines.length ?? 0;
  const before = useRef<number | null>(null);
  useEffect(() => {
    if (!pairing) return;
    if (before.current === null) before.current = known;
    else if (known > before.current) {
      before.current = null;
      setPairing(null); // it connected
      return;
    }
    const timer = setInterval(refresh, 2000);
    return () => clearInterval(timer);
  }, [pairing, known, refresh]);
  const connect = async () => {
    setError(null);
    try {
      before.current = null;
      setPairing(await api.connectorCode());
    } catch (e) {
      fail(e);
    }
  };
  const forget = async (id: string, label: string) => {
    if (!confirm(`Remove "${label}"? The app can no longer reach its folders; projects on it stay in the list.`))
      return;
    try {
      await api.removeConnector(id);
      if (where === id) setWhere("");
      await refresh();
    } catch (e) {
      fail(e);
    }
  };
  const command = pairing ? `brain connect ${window.location.origin} --code ${pairing.code} --background` : "";

  // The folder that is open in the browser is the one that gets added.
  const picked = source === "folder" && browse?.can_add && !browse.project ? (browse.path ?? "") : "";
  const ready =
    !busy && (source === "folder" ? !!picked : !!name.trim()) && (source !== "clone" || url.trim().length > 0);

  const add = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.addProject({
        name: name.trim() || (browse?.name ?? ""),
        folder: source === "folder" ? picked : undefined,
        machine: source === "folder" && where ? where : undefined,
        git_url: source === "clone" ? url.trim() : undefined,
      });
      setName("");
      setUrl("");
      if (source === "folder") look(browse?.parent);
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

  const decideRequest = async (id: string, approve: boolean) => {
    setError(null);
    try {
      if (approve) await api.approveConnectorRequest(id);
      else await api.denyConnectorRequest(id);
      refresh();
    } catch (e) {
      fail(e);
    }
  };

  const myOs = detectOs();
  const primaryDownload = downloads.find((d) => d.os === myOs) || downloads[0];
  const otherDownloads = downloads.filter((d) => d !== primaryDownload);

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
        {state && (
          <p className="muted project-git">
            {state.git.name ? `Commits are made as ${state.git.name}. ` : "Git has no name for commits yet. "}
            {state.git.github
              ? "GitHub is signed in: agents can pull and push."
              : "GitHub is not signed in: sign in under Accounts so agents can pull and push."}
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
                    {p.machine_name && `${p.machine_name}: `}
                    {p.folder}
                    {p.branch && ` · ${p.branch}`}
                    {!!p.changed_files && ` · ${p.changed_files} uncommitted`}
                  </span>
                  {p.git && (
                    <span className="muted project-remote">{p.remote ? `Pushes to ${p.remote}` : "No remote"}</span>
                  )}
                </div>
                <p className="project-map">
                  {mapState(p)} {p.map && <NoteChip target={p.map}>Code map</NoteChip>}
                </p>
                <div className="project-actions">
                  <button
                    className="btn small primary"
                    disabled={p.missing || p.offline}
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
                    <button className="btn small" disabled={p.missing || p.offline || p.mapping} onClick={() => map(p)}>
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

        <section className="machines" aria-label="Computers">
          <div className="machines-head">
            <h3>Computers</h3>
            <button type="button" className="btn small" onClick={connect}>
              Connect a computer
            </button>
          </div>
          <p className="muted">
            A small program on your computer, the connector, lets agents work in its folders, with whatever is plugged
            into it. Nothing is copied or mounted, and git there uses that computer&apos;s own sign-in.
          </p>
          {primaryDownload && (
            <div className="connector-downloads">
              <a
                className="btn small primary"
                href={primaryDownload.url}
                download={primaryDownload.filename}
                target={primaryDownload.local ? undefined : "_blank"}
                rel={primaryDownload.local ? undefined : "noopener noreferrer"}
              >
                Download for {primaryDownload.label}
              </a>
              {otherDownloads.map((d) => (
                <a
                  key={d.os}
                  className="btn small"
                  href={d.url}
                  download={d.filename}
                  target={d.local ? undefined : "_blank"}
                  rel={d.local ? undefined : "noopener noreferrer"}
                >
                  {d.label}
                </a>
              ))}
              <span className="muted connector-note">
                Double-click to connect in your browser (unsigned for now: Windows/macOS may ask to confirm on first
                start).
              </span>
            </div>
          )}
          {requests.length > 0 && (
            <ul className="machine-list">
              {requests.map((r) => (
                <li key={r.id}>
                  <span className="dot" aria-hidden />
                  <span className="machine-name">
                    Allow {r.name}?<small>{r.system ? `${r.system} · ` : ""}wants to connect</small>
                  </span>
                  <button type="button" className="btn small primary" onClick={() => decideRequest(r.id, true)}>
                    Allow
                  </button>
                  <button type="button" className="btn small" onClick={() => decideRequest(r.id, false)}>
                    Deny
                  </button>
                </li>
              ))}
            </ul>
          )}
          {state && state.machines.length === 0 && !pairing && <p className="muted">No computer is connected yet.</p>}
          <ul className="machine-list">
            {state?.machines.map((m) => (
              <li key={m.id} aria-label={m.name}>
                <span className={`dot${m.online ? " on" : ""}`} aria-hidden />
                <span className="machine-name">
                  {m.name}
                  <small>
                    {m.system && `${m.system} · `}
                    {m.online ? "connected" : "not connected"}
                  </small>
                </span>
                <button
                  type="button"
                  className="btn-text"
                  onClick={() => forget(m.id, m.name)}
                  aria-label={`Remove ${m.name}`}
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
          {pairing && (
            <ol className="steps machine-steps">
              <li>
                On that computer, install the connector once (it needs Python):{" "}
                <code>pipx install git+https://github.com/sumiq-dev/sumiq-brain</code>
              </li>
              <li>
                Then run this there:
                <div className="code-row">
                  <code className="machine-command">{command}</code>
                  <button type="button" className="btn small" onClick={() => navigator.clipboard?.writeText(command)}>
                    Copy
                  </button>
                </div>
              </li>
              <li className="muted">
                The code works once, for {pairing.minutes} minutes. The computer then stays connected without a
                terminal, also after a restart; <code>brain connect --stop</code> ends that. This window notices by
                itself when it connects.
              </li>
            </ol>
          )}
        </section>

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
                ["folder", "An existing folder"],
                ["clone", "Clone a repository"],
              ] as [Source, string][]
            ).map(([value, label]) => (
              <label key={value}>
                <input type="radio" name="source" checked={source === value} onChange={() => setSource(value)} />
                {label}
              </label>
            ))}
          </div>
          {source === "folder" && (
            <div className="folder-browser" role="group" aria-label="Pick a folder">
              <label className="field">
                <span className="field-label">Where</span>
                <select value={where} onChange={(e) => setWhere(e.target.value)}>
                  <option value="">The app&apos;s own folders</option>
                  {state?.machines.map((m) => (
                    <option key={m.id} value={m.id} disabled={!m.online}>
                      {m.name}
                      {m.online ? "" : " (not connected)"}
                    </option>
                  ))}
                </select>
              </label>
              <div className="folder-path">
                <button
                  type="button"
                  className="btn small"
                  disabled={!browse?.path}
                  onClick={() => look(browse?.parent)}
                  aria-label="Up one folder"
                >
                  ↑ Up
                </button>
                <span>{browse?.path ?? (where ? "This computer's places" : "Folders the app can reach")}</span>
              </div>
              <ul className="folder-list">
                {browse?.folders.map((f) => (
                  <li key={f.path}>
                    <button type="button" onClick={() => look(f.path)} title={f.path}>
                      <span className="folder-name">{f.name}</span>
                      {f.project ? <small>project: {f.project}</small> : f.git && <small>git repository</small>}
                    </button>
                  </li>
                ))}
                {browse && browse.folders.length === 0 && <li className="muted">No folders in here.</li>}
              </ul>
              <p className="muted folder-picked">
                {!browse?.path
                  ? "Open the folder that holds the code."
                  : browse.project
                    ? `This folder is the project “${browse.project}” already.`
                    : browse.can_add
                      ? `“Add project” adds ${browse.path}${browse.git ? " (a git repository)" : ""}.`
                      : "Open a folder inside this one."}
              </p>
              {!where && (
                <p className="muted">
                  These are folders where the app itself runs. For code on your own computer, connect it below and pick
                  it under “Where”.
                </p>
              )}
            </div>
          )}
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
