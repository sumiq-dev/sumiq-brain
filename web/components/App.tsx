"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  Item,
  PairingRequest,
  ProviderInfo,
  Recipe,
  runEvents,
  Saved,
  setToken,
  Thread,
  ThreadOptions,
  Unauthorized,
} from "@/lib/api";
import { applyEvent } from "@/lib/events";
import { AccountsDialog } from "./Accounts";
import { ProjectsDialog } from "./Projects";
import { PaperclipIcon, Pending, PendingFiles } from "./Attachments";
import { VoiceInput } from "./VoiceInput";
import { modelSupportsAudio } from "@/lib/audio";
import { BrainHud } from "./BrainHud";
import { ChatControls } from "./Controls";
import { Mark } from "./Mark";
import { Conversation } from "./Messages";
import { NoteLinks, NotePanel } from "./Notes";
import { RecipesDialog } from "./Recipes";
import { RepoChanges } from "./RepoChanges";
import { SaveToBrain } from "./SaveToBrain";
import { ThemeToggle } from "./ThemeToggle";
import { GuidedTour, type TourView } from "./Tour";
import { SettingsDialog } from "./SettingsModal";

function Login({ onDone }: { onDone: () => void }) {
  const [value, setValue] = useState("");
  return (
    <div className="login">
      <form
        onSubmit={(ev) => {
          ev.preventDefault();
          setToken(value.trim());
          onDone();
        }}
      >
        <Mark className="login-mark" />
        <h1>sumiq-brain</h1>
        <p>Enter the access token (BRAIN_TOKEN) to open your brain.</p>
        {/* A fixed username lets password managers (e.g. KeePassXC-Browser) match and fill the token. */}
        <input type="text" name="username" autoComplete="username" value="ai-brain" readOnly hidden />
        <input
          type="password"
          name="password"
          autoComplete="current-password"
          autoFocus
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder="Token"
        />
        <button className="btn primary wide" type="submit">
          Open
        </button>
      </form>
    </div>
  );
}

const MAX_FILES = 10; // per message, as the server allows

// Starting points for an empty chat: one click puts them in the message box.
const SUGGESTIONS = [
  "What do you know about me and my projects?",
  "Summarise what changed in the brain this week",
  "Which notes link to each other the most?",
];

const PlusIcon = () => (
  <svg viewBox="0 0 16 16" aria-hidden className="icon">
    <path d="M8 3v10M3 8h10" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
  </svg>
);

const SendIcon = () => (
  <svg viewBox="0 0 16 16" aria-hidden className="icon">
    <path
      d="M8 13V3M3.5 7.5 8 3l4.5 4.5"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </svg>
);

function ToolBadges({ recipe }: { recipe?: Recipe }) {
  if (!recipe) return null;
  const tools = Object.entries(recipe.tools)
    .filter(([, on]) => on)
    .map(([name]) => name);
  return (
    <span className="badges">
      {tools.map((t) => (
        <span key={t} className="badge">
          {t}
        </span>
      ))}
    </span>
  );
}

export default function App() {
  const [authNeeded, setAuthNeeded] = useState(false);
  const [ready, setReady] = useState(false); // signed in, and the conversation in the link is picked up
  const [recipes, setRecipes] = useState<Recipe[]>([]);
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [options, setOptions] = useState<ThreadOptions | null>(null);
  const [threads, setThreads] = useState<Thread[]>([]);
  const [current, setCurrent] = useState<string | null>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [runId, setRunId] = useState<string | null>(null);
  const [saved, setSaved] = useState<Saved | null>(null); // the open conversation's place in the brain
  const [newRecipe, setNewRecipe] = useState("standard"); // the setup of the next new chat (a project's, or a plain one)
  const [plainRecipe, setPlainRecipe] = useState("standard"); // the plain setup picked last, for chats without a project
  const [draft, setDraft] = useState("");
  const [files, setFiles] = useState<Pending[]>([]); // attached to the message being written
  const [dropping, setDropping] = useState(false);
  const filePicker = useRef<HTMLInputElement>(null);
  const [error, setError] = useState<string | null>(null);
  // A conversation the user just left that isn't (all) in the brain: asked about, or saved on its own.
  const [offer, setOffer] = useState<{ id: string; again: boolean; saved: boolean } | null>(null);
  const shown = useRef<string | null>(null); // the conversation that was open before this one
  const [showAccounts, setShowAccounts] = useState(false);
  const [showProjects, setShowProjects] = useState(false);
  const [showRecipes, setShowRecipes] = useState(false);
  const [recipesTab, setRecipesTab] = useState<"mcp" | "agents" | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [settingsTab, setSettingsTab] = useState<"settings" | "import" | null>(null);
  const [tourOpen, setTourOpen] = useState(false);
  const [brainMode, setBrainMode] = useState<"map" | "folders" | null>(null);
  const [projectsCollapsed, setProjectsCollapsed] = useState(false);

  useEffect(() => {
    try {
      if (localStorage.getItem("ai-brain-projects-collapsed") === "1") setProjectsCollapsed(true);
    } catch {
      // ignore storage errors
    }
  }, []);

  const toggleProjectsCollapsed = () => {
    setProjectsCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem("ai-brain-projects-collapsed", next ? "1" : "0");
      } catch {
        // ignore storage errors
      }
      return next;
    });
  };
  const [pairPrompt, setPairPrompt] = useState<PairingRequest | null>(null);
  const [view, setView] = useState<"chat" | "brain">("chat");
  const [menu, setMenu] = useState(false); // phones: the list of conversations, opened from the top bar
  // The note open beside the chat is the last of these; the ones before it are where "Back" goes.
  const [notes, setNotes] = useState<string[]>([]);
  const [mapNote, setMapNote] = useState<string | null>(null); // the note the brain map opens on
  const [repoRefresh, setRepoRefresh] = useState(0);
  const streamAbort = useRef<AbortController | null>(null);
  const justCreated = useRef<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  const fail = useCallback((e: unknown) => {
    if (e instanceof Unauthorized) setAuthNeeded(true);
    else setError(e instanceof Error ? e.message : String(e));
  }, []);

  const refreshThreads = useCallback(() => api.threads().then(setThreads).catch(fail), [fail]);

  const load = useCallback(async () => {
    try {
      setRecipes(await api.recipes());
      setAuthNeeded(false);
      api.providers().then(setProviders).catch(fail);
      await refreshThreads();
      const params = new URLSearchParams(window.location.search);
      const t = params.get("t");
      if (t) setCurrent(t);
      if (params.get("view") === "brain") setView("brain");
      if (params.get("tour") === "1") setTourOpen(true);
      const n = params.get("note");
      if (n) setNotes([n]);
      const pairId = params.get("pair");
      if (pairId) {
        api
          .connectorRequests()
          .then((reqs) => {
            const hit = reqs.find((r) => r.id === pairId);
            if (hit) setPairPrompt(hit);
          })
          .catch(() => {});
      }
      setReady(true);
    } catch (e) {
      fail(e);
    }
  }, [fail, refreshThreads]);

  useEffect(() => {
    load();
  }, [load]);

  const follow = useCallback(
    async (rid: string) => {
      streamAbort.current?.abort();
      const ctrl = new AbortController();
      streamAbort.current = ctrl;
      setRunId(rid);
      let savedNow = false; // the agent saved the conversation at the end of this answer
      try {
        for await (const e of runEvents(rid, ctrl.signal)) {
          if (e.type === "saved" && e.saved) {
            savedNow = true;
            setSaved(e.saved);
          }
          setItems((prev) => applyEvent(prev, e));
        }
      } catch (e) {
        fail(e);
      } finally {
        if (streamAbort.current === ctrl) {
          setRunId(null);
          refreshThreads();
          setRepoRefresh((n) => n + 1);
          // What is in the brain is now a message behind.
          if (!savedNow) setSaved((was) => (was ? { ...was, up_to_date: false } : was));
        }
      }
    },
    [fail, refreshThreads],
  );

  // Leaving a conversation is when it gets saved, or the user is asked (the server knows the policy).
  const leave = useCallback(
    (id: string) =>
      api
        .leave(id)
        .then((left) => {
          if (left.action === "none") return;
          setOffer({ id, again: !!left.again, saved: left.action === "saved" });
          if (left.action === "saved") refreshThreads();
        })
        .catch((e) => {
          if (e instanceof Unauthorized) fail(e); // anything else: it was deleted, or can't be saved now
        }),
    [fail, refreshThreads],
  );

  // "Saved" is news, not a question: it goes away by itself.
  useEffect(() => {
    if (!offer?.saved) return;
    const timer = setTimeout(() => setOffer(null), 6000);
    return () => clearTimeout(timer);
  }, [offer]);

  // Load the selected conversation (and attach to it if it is still answering).
  useEffect(() => {
    if (!ready) return; // until then the address still holds the conversation to open
    const before = shown.current;
    shown.current = current;
    if (before && before !== current) leave(before);
    setOffer((was) => (was?.id === current ? null : was)); // back in it: the button in the top bar is there
    streamAbort.current?.abort();
    setRunId(null);
    const url = new URL(window.location.href);
    if (current) url.searchParams.set("t", current);
    else url.searchParams.delete("t");
    window.history.replaceState(null, "", url);
    setSaved(null);
    if (!current) {
      setItems([]);
      return;
    }
    if (justCreated.current === current) {
      // send() made this conversation a moment ago and follows its first answer itself. Loading it
      // here as well could show parts of that answer twice.
      justCreated.current = null;
      return;
    }
    api
      .thread(current)
      .then((t) => {
        setItems(t.items);
        setOptions(t.options);
        setSaved(t.saved);
        if (t.active_run) follow(t.active_run);
      })
      .catch(fail);
  }, [ready, current, follow, fail, leave]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [items]);

  // The address says which view is open, so a reload comes back to it.
  useEffect(() => {
    if (!ready) return;
    const url = new URL(window.location.href);
    if (view === "brain") url.searchParams.set("view", "brain");
    else url.searchParams.delete("view");
    const note = notes.at(-1);
    if (note) url.searchParams.set("note", note);
    else url.searchParams.delete("note");
    window.history.replaceState(null, "", url);
  }, [ready, view, notes]);

  const openNote = useCallback(
    (target: string) => setNotes((was) => (was.at(-1) === target ? was : [...was, target])),
    [],
  );
  const closeNote = useCallback(() => setNotes([]), []);

  // Files are uploaded as soon as they are attached; the message then names them by id.
  const attach = (added: File[]) => {
    const room = MAX_FILES - files.length;
    if (added.length > room) setError(`A message takes at most ${MAX_FILES} files.`);
    for (const file of added.slice(0, Math.max(0, room))) {
      const key = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      setFiles((prev) => [...prev, { key, name: file.name, size: file.size }]);
      const settle = (change: Partial<Pending>) =>
        setFiles((prev) => prev.map((f) => (f.key === key ? { ...f, ...change } : f)));
      api
        .upload(file)
        .then((uploaded) => settle({ file: uploaded }))
        .catch((e) => {
          if (e instanceof Unauthorized) fail(e);
          else settle({ error: e instanceof Error ? e.message : String(e) });
        });
    }
  };

  const detach = (key: string) => {
    const gone = files.find((f) => f.key === key);
    if (gone?.file) api.deleteUpload(gone.file.id).catch(() => {}); // not sent: nothing keeps it
    setFiles((prev) => prev.filter((f) => f.key !== key));
  };

  const uploading = files.some((f) => !f.file && !f.error);
  const attached = files.filter((f) => f.file).map((f) => f.file!.id);
  const canSend = (!!draft.trim() || attached.length > 0) && !uploading;

  const send = async () => {
    const text = draft.trim();
    if (!canSend || runId) return;
    setError(null);
    try {
      let tid = current;
      if (!tid) {
        const created = await api.newThread(newRecipe, options ?? undefined);
        tid = created.id;
        justCreated.current = tid;
        setOptions(created.options);
        setItems([]);
        streamAbort.current?.abort();
        setCurrent(tid);
      }
      setDraft("");
      setFiles([]);
      const { run_id } = await api.send(tid, text, attached);
      follow(run_id);
    } catch (e) {
      fail(e);
    }
  };

  const thread = threads.find((t) => t.id === current);
  const offered = offer ? threads.find((t) => t.id === offer.id) : undefined;
  const recipe = recipes.find((r) => r.id === (thread?.recipe || newRecipe));
  // The sidebar shows one project at a time (or the chats without one): the open conversation's, else the
  // one new chats start in.
  const projectOf = (recipeId: string) => recipes.find((r) => r.id === recipeId)?.project ?? null;
  const scope = recipe?.project ?? null;
  const projectRecipes = recipes.filter((r) => r.project);
  const plainRecipes = recipes.filter((r) => !r.project);
  const scopeThreads = threads.filter((t) => projectOf(t.recipe) === scope);
  const chooseScope = (recipeId: string | null) => {
    setNewRecipe(recipeId ?? plainRecipe);
    setCurrent(null);
    setMenu(false);
  };

  // A new chat starts from its recipe's defaults; an open conversation keeps its own options.
  useEffect(() => {
    if (current) return;
    const r = recipes.find((x) => x.id === newRecipe);
    if (r) setOptions(r.defaults);
  }, [current, newRecipe, recipes]);

  const changeOptions = async (update: Partial<ThreadOptions>) => {
    if (!options) return;
    if (!current) {
      setOptions({ ...options, ...update, ...(update.provider ? { effort: update.effort ?? null } : {}) });
      return;
    }
    try {
      setOptions((await api.setOptions(current, update)).options);
    } catch (e) {
      fail(e);
    }
  };

  const handleTourNavigate = useCallback((target: TourView) => {
    setShowAccounts(false);
    setShowProjects(false);
    setShowRecipes(false);
    setRecipesTab(null);
    setShowSettings(false);
    setSettingsTab(null);
    setMenu(false);
    if (target === "chat") {
      setView("chat");
      setBrainMode(null);
    } else if (target === "modal-mcp") {
      setView("chat");
      setBrainMode(null);
      setRecipesTab("mcp");
      setShowRecipes(true);
    } else if (target === "modal-agents") {
      setView("chat");
      setBrainMode(null);
      setRecipesTab("agents");
      setShowRecipes(true);
    } else if (target === "modal-settings") {
      setView("chat");
      setBrainMode(null);
      setSettingsTab("settings");
      setShowSettings(true);
    } else if (target === "modal-import") {
      setView("chat");
      setBrainMode(null);
      setSettingsTab("import");
      setShowSettings(true);
    } else if (target === "brain-map") {
      setView("brain");
      setBrainMode("map");
    } else if (target === "brain-folders") {
      setView("brain");
      setBrainMode("folders");
    }
  }, []);

  const closeTour = useCallback(() => {
    setTourOpen(false);
    setShowRecipes(false);
    setRecipesTab(null);
    setShowSettings(false);
    setSettingsTab(null);
  }, []);

  if (authNeeded) return <Login onDone={load} />;

  const note = notes.at(-1);
  return (
    <>
      {view === "brain" ? (
        <BrainHud
          onFail={fail}
          open={mapNote}
          forcedMode={brainMode}
          skipLoader={tourOpen}
          onChat={() => {
            setMapNote(null);
            setBrainMode(null);
            setView("chat");
          }}
        />
      ) : (
        <NoteLinks value={openNote}>
          <div className={`app${menu ? " menu-open" : ""}${note ? " with-note" : ""}`}>
            <aside className="sidebar">
              <div className="masthead">
                <div className="brand-row">
                  <div className="brand">
                    <Mark />
                    <span>sumiq-brain</span>
                  </div>
                  <div className="brand-actions">
                    <button
                      type="button"
                      className="tour-trigger"
                      onClick={() => setTourOpen(true)}
                      aria-label="Start guided tour"
                      title="Guided tour"
                    >
                      ?
                    </button>
                    <ThemeToggle />
                  </div>
                </div>
                <nav className="views" aria-label="Views">
                  {/* This is the chat screen: the brain map replaces it entirely (see above). */}
                  <button className="active" aria-current="page">
                    Chat
                  </button>
                  <button onClick={() => setView("brain")}>Brain</button>
                </nav>
                <button className="menu-toggle" aria-expanded={menu} onClick={() => setMenu(!menu)}>
                  {menu ? "Close" : "Threads"}
                </button>
              </div>
              <div className="drawer">
                <div className="new-chat">
                  <button
                    className="btn primary new-chat-btn"
                    onClick={() => {
                      if (thread) setNewRecipe(scope ? thread.recipe : plainRecipe); // stay in the open chat's project
                      setCurrent(null);
                      setMenu(false);
                    }}
                  >
                    <PlusIcon />
                    {scope ? `New chat in ${recipe?.name}` : "New chat"}
                  </button>
                  <nav className={`scopes${projectsCollapsed ? " collapsed" : ""}`} aria-label="Project">
                    <div className="scopes-head">
                      <button
                        type="button"
                        className="scopes-toggle field-label"
                        aria-expanded={!projectsCollapsed}
                        aria-label={projectsCollapsed ? "Expand projects list" : "Minimize projects list"}
                        onClick={toggleProjectsCollapsed}
                      >
                        <span className="scopes-chevron" aria-hidden>
                          {projectsCollapsed ? "▸" : "▾"}
                        </span>
                        Projects{projectRecipes.length > 0 ? ` (${projectRecipes.length})` : ""}
                      </button>
                      <button
                        className="btn-text"
                        onClick={() => {
                          setShowProjects(true);
                          setMenu(false);
                        }}
                      >
                        Manage projects
                      </button>
                    </div>
                    {projectsCollapsed ? (
                      (() => {
                        const activeProj = projectRecipes.find((r) => r.project === scope);
                        const activeCount = activeProj
                          ? threads.filter((t) => t.recipe === activeProj.id).length
                          : threads.filter((t) => projectOf(t.recipe) === null).length;
                        return (
                          <button
                            className="scope active"
                            aria-current="true"
                            onClick={toggleProjectsCollapsed}
                            title="Click to expand projects list"
                          >
                            <span className="scope-name">{activeProj ? activeProj.name : "No project"}</span>
                            <span className="scope-count">{activeCount}</span>
                          </button>
                        );
                      })()
                    ) : (
                      <div className="scopes-list">
                        <button
                          className={`scope${scope === null ? " active" : ""}`}
                          aria-current={scope === null ? "true" : undefined}
                          onClick={() => chooseScope(null)}
                        >
                          <span className="scope-name">No project</span>
                          <span className="scope-count">
                            {threads.filter((t) => projectOf(t.recipe) === null).length}
                          </span>
                        </button>
                        {projectRecipes.map((r) => (
                          <button
                            key={r.id}
                            className={`scope${scope === r.project ? " active" : ""}`}
                            aria-current={scope === r.project ? "true" : undefined}
                            onClick={() => chooseScope(r.id)}
                            title={r.workspaces[0]}
                          >
                            <span className="scope-name">{r.name}</span>
                            <span className="scope-count">{threads.filter((t) => t.recipe === r.id).length}</span>
                          </button>
                        ))}
                      </div>
                    )}
                  </nav>
                  {scope === null && plainRecipes.length > 1 && (
                    <div className="field">
                      <span className="field-label" aria-hidden>
                        Agent for new chats
                      </span>
                      <select
                        value={plainRecipes.some((r) => r.id === newRecipe) ? newRecipe : plainRecipe}
                        onChange={(e) => {
                          setPlainRecipe(e.target.value);
                          setNewRecipe(e.target.value);
                        }}
                        aria-label="Agent recipe"
                      >
                        {plainRecipes.map((r) => (
                          <option key={r.id} value={r.id}>
                            {r.name}
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                </div>
                <nav
                  className="threads"
                  aria-label="Conversations"
                  data-heading={scope ? `Chats in ${recipe?.name}` : "Chats without a project"}
                >
                  {scopeThreads.length === 0 && <p className="threads-empty">No chats here yet.</p>}
                  {scopeThreads.map((t) => (
                    <div key={t.id} className={`thread ${t.id === current ? "active" : ""}`}>
                      <button
                        className="thread-title"
                        onClick={() => {
                          setCurrent(t.id);
                          setMenu(false);
                        }}
                        title={t.title}
                      >
                        {t.title}
                        <span className="thread-meta">
                          {!scope && <>{recipes.find((r) => r.id === t.recipe)?.name || t.recipe} · </>}
                          {new Date(t.updated).toLocaleDateString()}
                          {t.saved_to_brain && " · in the brain"}
                        </span>
                      </button>
                      <button
                        className="thread-delete"
                        aria-label="Delete conversation"
                        onClick={async () => {
                          if (!confirm(`Delete "${t.title}"?`)) return;
                          try {
                            await api.deleteThread(t.id);
                            if (current === t.id) setCurrent(null);
                            refreshThreads();
                          } catch (e) {
                            fail(e);
                          }
                        }}
                      >
                        ×
                      </button>
                    </div>
                  ))}
                </nav>
                <div className="sidebar-foot">
                  <button
                    className="btn-text accounts-btn"
                    onClick={() => {
                      setShowAccounts(true);
                      setMenu(false);
                    }}
                  >
                    <span className={`dot${providers.some((p) => p.available) ? " on" : ""}`} aria-hidden />
                    Accounts
                  </button>
                  <button
                    className="btn-text"
                    onClick={() => {
                      setShowRecipes(true);
                      setMenu(false);
                    }}
                  >
                    Agents &amp; MCP
                  </button>
                  <button
                    className="btn-text"
                    onClick={() => {
                      setShowSettings(true);
                      setMenu(false);
                    }}
                  >
                    Settings
                  </button>
                </div>
              </div>
            </aside>
            {showProjects && (
              <ProjectsDialog
                onClose={() => setShowProjects(false)}
                onChat={(recipe) => {
                  setNewRecipe(recipe);
                  setCurrent(null);
                  setView("chat");
                }}
                onThread={(id) => {
                  refreshThreads();
                  setCurrent(id);
                  setView("chat");
                }}
                onNote={openNote}
                onChanged={() => {
                  api.recipes().then(setRecipes).catch(fail);
                  refreshThreads();
                }}
                onFail={fail}
              />
            )}
            {showAccounts && (
              <AccountsDialog
                onClose={() => setShowAccounts(false)}
                onChanged={() => api.providers().then(setProviders).catch(fail)}
              />
            )}
            {showRecipes && (
              <RecipesDialog
                recipes={recipes}
                providers={providers}
                forcedTab={recipesTab}
                onClose={() => {
                  setShowRecipes(false);
                  setRecipesTab(null);
                }}
                onUse={(rid) => {
                  setPlainRecipe(rid);
                  setNewRecipe(rid);
                  setCurrent(null);
                  setView("chat");
                }}
                onChanged={() => api.recipes().then(setRecipes).catch(fail)}
                onFail={fail}
              />
            )}
            {showSettings && (
              <SettingsDialog
                forcedTab={settingsTab}
                onClose={() => {
                  setShowSettings(false);
                  setSettingsTab(null);
                }}
                onFail={fail}
                onTour={() => {
                  setShowSettings(false);
                  setSettingsTab(null);
                  setTourOpen(true);
                }}
              />
            )}

            <main className="main">
              <header className="topbar">
                <span className="title">{thread?.title || "New chat"}</span>
                {recipe?.project && <span className="project-tag">Project</span>}
                <span className="recipe-name">{recipe?.name}</span>
                <ToolBadges recipe={recipe} />
                {recipe?.project && (
                  <RepoChanges
                    key={recipe.project}
                    projectId={recipe.project}
                    disabled={!!runId}
                    refreshKey={repoRefresh}
                    onFail={fail}
                  />
                )}
                {current && items.some((i) => i.kind === "assistant") && (
                  <SaveToBrain
                    key={current}
                    threadId={current}
                    saved={saved}
                    disabled={!!runId}
                    onChange={(next) => {
                      setSaved(next);
                      if (next?.status !== saved?.status) refreshThreads();
                    }}
                    onFail={fail}
                  />
                )}
              </header>

              {pairPrompt && (
                <div className="save-offer" role="status">
                  <span className="save-offer-text">
                    Allow computer <strong>{pairPrompt.name}</strong>
                    {pairPrompt.system ? ` (${pairPrompt.system})` : ""} to connect to sumiq-brain?
                  </span>
                  <button
                    className="btn small primary"
                    onClick={async () => {
                      try {
                        await api.approveConnectorRequest(pairPrompt.id);
                        setPairPrompt(null);
                        const url = new URL(window.location.href);
                        url.searchParams.delete("pair");
                        window.history.replaceState(null, "", url);
                      } catch (e) {
                        fail(e);
                      }
                    }}
                  >
                    Allow
                  </button>
                  <button
                    className="btn small"
                    onClick={async () => {
                      try {
                        await api.denyConnectorRequest(pairPrompt.id);
                      } catch {
                        // ignore if already expired
                      }
                      setPairPrompt(null);
                      const url = new URL(window.location.href);
                      url.searchParams.delete("pair");
                      window.history.replaceState(null, "", url);
                    }}
                  >
                    Deny
                  </button>
                </div>
              )}

              {offer && offered && (
                <div className="save-offer" role="status">
                  <span className="save-offer-text">
                    {offer.saved
                      ? `“${offered.title}” is being saved into the brain.`
                      : offer.again
                        ? `“${offered.title}” has new messages that aren't in the brain yet. Save them?`
                        : `Save “${offered.title}” into the brain?`}
                  </span>
                  {offer.saved ? (
                    <button className="icon-btn" aria-label="Dismiss" onClick={() => setOffer(null)}>
                      ×
                    </button>
                  ) : (
                    <>
                      <button
                        className="btn small primary"
                        onClick={() =>
                          api
                            .save(offer.id)
                            .then(() => {
                              setOffer({ ...offer, saved: true });
                              refreshThreads();
                            })
                            .catch(fail)
                        }
                      >
                        Save
                      </button>
                      <button
                        className="btn small"
                        onClick={() => {
                          api.declineSave(offer.id).catch(fail);
                          setOffer(null);
                        }}
                      >
                        Not now
                      </button>
                    </>
                  )}
                </div>
              )}

              <section className="conversation">
                {items.length === 0 && !runId && (
                  <div className="empty">
                    <Mark className="empty-mark" />
                    <h2>{recipe?.name || "Standard"}</h2>
                    <p>{recipe?.description || "Ask anything; your brain is the agent's memory."}</p>
                    <div className="suggestions">
                      {SUGGESTIONS.map((s) => (
                        <button key={s} className="suggestion" onClick={() => setDraft(s)}>
                          {s}
                        </button>
                      ))}
                    </div>
                    <button type="button" className="tour-cta" onClick={() => setTourOpen(true)}>
                      New here? Take a 1-minute guided tour →
                    </button>
                  </div>
                )}
                <Conversation
                  items={items}
                  running={!!runId}
                  onDecide={(id, ok, rem) => api.decide(id, ok, rem).catch(fail)}
                />
                {runId && <div className="thinking">Working…</div>}
                <div ref={bottom} />
              </section>

              {error && (
                <div className="error-banner" role="alert">
                  {error}
                  <button onClick={() => setError(null)} aria-label="Dismiss">
                    ×
                  </button>
                </div>
              )}

              <footer className="composer">
                <div
                  className={`composer-box${dropping ? " dropping" : ""}`}
                  onDragOver={(e) => {
                    if (!e.dataTransfer.types.includes("Files")) return;
                    e.preventDefault();
                    setDropping(true);
                  }}
                  onDragLeave={(e) => {
                    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDropping(false);
                  }}
                  onDrop={(e) => {
                    if (!e.dataTransfer.files.length) return;
                    e.preventDefault();
                    setDropping(false);
                    attach([...e.dataTransfer.files]);
                  }}
                >
                  <PendingFiles files={files} onRemove={detach} />
                  <textarea
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    onPaste={(e) => {
                      if (!e.clipboardData.files.length) return; // a pasted screenshot or copied file
                      e.preventDefault();
                      attach([...e.clipboardData.files]);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        send();
                      }
                    }}
                    placeholder={runId ? "Answering…" : "Message (Enter to send, Shift+Enter for a new line)"}
                    rows={Math.min(8, Math.max(2, draft.split("\n").length))}
                  />
                  <div className="composer-bar">
                    <input
                      ref={filePicker}
                      type="file"
                      multiple
                      hidden
                      aria-label="Files to attach"
                      onChange={(e) => {
                        attach([...(e.target.files || [])]);
                        e.target.value = ""; // the same file can be picked again
                      }}
                    />
                    <button
                      className="attach-button"
                      aria-label="Attach files"
                      title="Attach files"
                      onClick={() => filePicker.current?.click()}
                    >
                      <PaperclipIcon />
                    </button>
                    <VoiceInput
                      nativeAudio={modelSupportsAudio(providers, options)}
                      disabled={!!runId}
                      onAudioFile={(file) => attach([file])}
                      onTranscript={(spoken) => setDraft((prev) => (prev.trim() ? `${prev.trim()} ${spoken}` : spoken))}
                      onFail={fail}
                    />
                    <ChatControls
                      providers={providers}
                      options={options}
                      recipe={recipe}
                      onChange={changeOptions}
                      onAccounts={() => setShowAccounts(true)}
                    />
                    {runId ? (
                      <button className="btn send stop" onClick={() => api.cancel(runId).catch(fail)}>
                        <span className="stop-square" aria-hidden />
                        Stop
                      </button>
                    ) : (
                      <button className="btn primary send" onClick={send} disabled={!canSend}>
                        Send
                        <SendIcon />
                      </button>
                    )}
                  </div>
                </div>
                <p className="composer-hint">Agents can make mistakes. Your notes stay as plain files in your vault.</p>
              </footer>
            </main>
            {note && (
              <NotePanel
                target={note}
                onBack={notes.length > 1 ? () => setNotes((was) => was.slice(0, -1)) : undefined}
                onClose={closeNote}
                onMap={(path) => {
                  setMapNote(path);
                  setView("brain");
                }}
                onFail={fail}
              />
            )}
          </div>
        </NoteLinks>
      )}
      <GuidedTour open={tourOpen} onClose={closeTour} onNavigate={handleTourNavigate} />
    </>
  );
}
