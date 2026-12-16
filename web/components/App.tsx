"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  Item,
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
import { PaperclipIcon, Pending, PendingFiles } from "./Attachments";
import { BrainHud } from "./BrainHud";
import { ChatControls } from "./Controls";
import { Mark } from "./Mark";
import { Conversation } from "./Messages";
import { SaveToBrain } from "./SaveToBrain";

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
        <h1>AI Brain</h1>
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
  const [newRecipe, setNewRecipe] = useState("standard");
  const [draft, setDraft] = useState("");
  const [files, setFiles] = useState<Pending[]>([]); // attached to the message being written
  const [dropping, setDropping] = useState(false);
  const filePicker = useRef<HTMLInputElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [showAccounts, setShowAccounts] = useState(false);
  const [view, setView] = useState<"chat" | "brain">("chat");
  const [menu, setMenu] = useState(false); // phones: the list of conversations, opened from the top bar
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
          // What is in the brain is now a message behind.
          if (!savedNow) setSaved((was) => (was ? { ...was, up_to_date: false } : was));
        }
      }
    },
    [fail, refreshThreads],
  );

  // Load the selected conversation (and attach to it if it is still answering).
  useEffect(() => {
    if (!ready) return; // until then the address still holds the conversation to open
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
  }, [ready, current, follow, fail]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [items]);

  // The address says which view is open, so a reload comes back to it.
  useEffect(() => {
    if (!ready) return;
    const url = new URL(window.location.href);
    if (view === "brain") url.searchParams.set("view", "brain");
    else url.searchParams.delete("view");
    window.history.replaceState(null, "", url);
  }, [ready, view]);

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
  const recipe = recipes.find((r) => r.id === (thread?.recipe || newRecipe));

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

  if (authNeeded) return <Login onDone={load} />;
  // The brain map takes the whole screen and brings its own navigation.
  if (view === "brain") return <BrainHud onFail={fail} onChat={() => setView("chat")} />;

  return (
    <div className={`app${menu ? " menu-open" : ""}`}>
      <aside className="sidebar">
        <div className="masthead">
          <div className="brand">
            <Mark />
            <span>AI Brain</span>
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
                setCurrent(null);
                setMenu(false);
              }}
            >
              <PlusIcon />
              New chat
            </button>
            <div className="field">
              <span className="field-label" aria-hidden>
                Agent for new chats
              </span>
              <select value={newRecipe} onChange={(e) => setNewRecipe(e.target.value)} aria-label="Agent recipe">
                {recipes.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <nav className="threads" aria-label="Conversations">
            {threads.map((t) => (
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
                    {recipes.find((r) => r.id === t.recipe)?.name || t.recipe} ·{" "}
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
          </div>
        </div>
      </aside>
      {showAccounts && (
        <AccountsDialog
          onClose={() => setShowAccounts(false)}
          onChanged={() => api.providers().then(setProviders).catch(fail)}
        />
      )}

      <main className="main">
        <header className="topbar">
          <span className="title">{thread?.title || "New chat"}</span>
          <span className="recipe-name">{recipe?.name}</span>
          <ToolBadges recipe={recipe} />
          {current && items.some((i) => i.kind === "assistant") && (
            <SaveToBrain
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
            </div>
          )}
          <Conversation items={items} running={!!runId} onDecide={(id, ok) => api.decide(id, ok).catch(fail)} />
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
    </div>
  );
}
