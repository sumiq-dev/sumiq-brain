// Client for the harness HTTP API. The token is kept in localStorage and sent as a bearer
// header; events are read with fetch streaming (EventSource can't send headers).

import type { BrainGraph } from "./graph";

export type McpServerConfig = {
  command?: string[];
  url?: string;
  env?: Record<string, string>;
  headers?: Record<string, string>;
  approve?: boolean;
  timeout?: number;
};

export type SavedMcpServer = {
  id: string;
  label: string;
  description: string;
  transport: "http" | "stdio";
  url: string;
  command: string[];
  headers: Record<string, string>;
  env: Record<string, string>;
  approve: boolean;
  timeout: number;
  enabled: boolean;
  global: boolean;
};

export type SaveMcpServerPayload = {
  id: string;
  label: string;
  description?: string;
  url?: string | null;
  command?: string[];
  headers?: Record<string, string>;
  env?: Record<string, string>;
  approve?: boolean;
  timeout?: number;
  enabled?: boolean;
  global?: boolean;
};

export type McpTestResult = {
  ok: boolean;
  count: number;
  tools: { name: string; description: string }[];
  error?: string;
};

export type Recipe = {
  id: string;
  name: string;
  description: string;
  instructions?: string;
  provider: string | null;
  model: string | null;
  effort?: string | null;
  tools: { brain: boolean; files: boolean; shell: boolean; web: boolean; bookkeeping?: boolean };
  workspaces: string[];
  shell_allow?: string[];
  approve_writes?: boolean;
  save?: "always" | "ask" | "never" | null;
  mcp_refs?: string[];
  mcp_servers?: Record<string, McpServerConfig>;
  project: string | null; // the project this setup belongs to, if any
  builtin?: boolean;
  defaults: ThreadOptions;
};

export type SaveRecipePayload = {
  id: string;
  name: string;
  description: string;
  instructions: string;
  provider: string | null;
  model: string | null;
  effort: string | null;
  tools: { files: boolean; shell: boolean; web: boolean; bookkeeping: boolean };
  workspaces: string[];
  shell_allow: string[];
  approve_writes: boolean;
  save: "always" | "ask" | "never" | null;
  mcp_refs?: string[];
  mcp_servers: Record<string, McpServerConfig>;
};

/** A folder of code agents work on, with its place in the brain and the state of its code map. */
export type Project = {
  id: string;
  name: string;
  folder: string;
  machine: string | null; // the connected computer its folder is on (null: where the app runs)
  machine_name: string | null;
  offline: boolean; // that computer is not connected right now
  missing: boolean; // the folder is gone
  remote: string | null; // where it is pushed to (git's "origin")
  recipe: string; // the agent setup for conversations in it
  brain_folder: string;
  git: boolean;
  branch: string | null;
  changed_files: number | null; // not committed
  map: string | null; // the code map note, once written
  mapped_at: string | null;
  map_thread: string | null; // the conversation that maps (or mapped) it
  commits_since_map: number | null;
  mapping: boolean;
};

/** Who commits are made as, and whether pulling and pushing to GitHub is signed in. */
export type GitIdentity = { name: string | null; email: string | null; github: boolean };

/** `root`: where new and cloned projects are made. `roots`: every folder of the machine the app can reach. */
export type ProjectsState = {
  root: string;
  roots: string[];
  folders: string[];
  projects: Project[];
  git: GitIdentity;
  machines: Machine[];
};

/** A computer of the user's that runs the connector (`brain connect`): its folders can become projects. */
export type Machine = { id: string; name: string; system: string; paired: string | null; online: boolean };
export type PairingRequest = { id: string; name: string; system: string; created: string };
export type ConnectorDownload = {
  os: "linux" | "macos" | "macos-intel" | "windows";
  label: string;
  filename: string;
  url: string;
  local: boolean;
};

/** A folder while picking one for a project: whether it is a repository, and the project it already is. */
export type FolderEntry = { name: string; path: string; git: boolean; project: string | null };
/** The folders in `path` (null: the folders the app can reach). `can_add`: `path` itself can become a project. */
export type Browse = {
  path: string | null;
  parent: string | null;
  can_add?: boolean;
  folders: FolderEntry[];
} & Partial<FolderEntry>;

export type Access = "read" | "ask" | "auto";

export type ThreadOptions = {
  provider: string;
  model: string | null;
  effort: string | null;
  web: boolean;
  files: boolean;
  shell: boolean;
  access: Access;
};

export type ProviderInfo = {
  name: string;
  kind: string;
  label: string;
  chat: boolean;
  available: boolean;
  reason: string | null;
  models: { id: string; label: string; efforts?: string[]; audio?: boolean }[];
  efforts: string[];
  audio?: boolean;
};

export type Thread = {
  id: string;
  title: string;
  recipe: string;
  created: string;
  updated: string;
  saved_to_brain: string | null;
};

/** A file attached to a message: a document whose text the model reads, an image it sees, an audio clip, or a file it can't read. */
export type Attachment = {
  id: string;
  name: string;
  size: number;
  mime: string;
  kind: "text" | "image" | "audio" | "file";
  chars: number;
};

/** A conversation's place in the brain: its transcript is stored, and the librarian files it into notes. */
export type Saved = {
  name: string;
  path: string;
  status: "filing" | "filed" | "waiting";
  detail: string; // why it is waiting
  summary: string;
  notes: string[];
  journal: string[]; // the day's journal note, which got a line about it
  undone: boolean; // the user took the filing back: the transcript is there, the notes are as before
  up_to_date: boolean; // no messages since it was saved
};

/** One note the librarian touched when it filed a conversation. */
export type FilingChange = {
  path: string;
  name: string;
  title: string;
  type: string;
  change: "created" | "updated" | "removed" | "moved";
  from?: string; // moved: where it was
  added: number; // lines
  removed: number;
  changed_since: boolean; // someone changed it after the filing: undo leaves it as it is
};

/** A problem the vault's check found, and (when the gardener leaves it alone) why. */
export type VaultIssue = { kind: string; path: string; message: string; reason?: string };

/** One run of the gardener: what it found, fixed and left, and what it suggests. */
export type GardenerReport = {
  run: string;
  started: string;
  status: "tidy" | "fixed" | "partly" | "failed";
  found: number;
  fixed: number;
  left: VaultIssue[];
  proposals: { kind: string; notes: string[]; message: string }[];
  detail: string; // what the agent reported, or why the run failed
  changed: boolean;
  undone: boolean;
  changes?: FilingChange[]; // the recent runs only
};

/** A note agents reached only through search: how often, with which words, and which indexes they had read. */
export type Miss = {
  note: string;
  title: string;
  summary: string;
  count: number;
  navigated: number; // of those, the times indexes were read before the search
  queries: string[];
  tried: string[]; // index paths
  last: string;
};

export type GardenerState = {
  running: boolean;
  every_hours: number;
  allow_merges?: boolean;
  reports: GardenerReport[];
  misses: Miss[];
};

export type PlatformSettings = {
  conversations: {
    save: "always" | "ask" | "never";
    min_turns: number;
    idle_minutes: number;
    keep_transcript: boolean;
  };
  gardener: { every_hours: number; allow_merges: boolean };
  projects: { auto_refresh_commits: number };
  privacy: { local_only_paths: string[] };
};

export type BulkBatch = {
  id: string;
  source_dir: string;
  created: string;
  total: number;
  counts: Record<string, number>;
  spent_usd: number;
};

export type BulkBatchesState = {
  running: string | null;
  error: string | null;
  roots: string[];
  batches: BulkBatch[];
};

export type BulkPlanResult = {
  id: string;
  source_dir: string;
  model: string;
  estimate: {
    total_files: number;
    to_import: number;
    duplicates: number;
    input_tokens: number;
    output_tokens: number;
    cost_usd: number;
  };
};

export type Undone = { restored: string[]; skipped: string[]; saved: Saved };

/** What leaving a conversation led to: nothing, saved into the brain, or the question whether to save it. */
export type Left = { action: "none" | "ask" | "saved"; again?: boolean; saved?: Saved };

/** A web page behind a tool result: one that was read ("page") or a search result ("result"). */
export type Source = { url: string; title?: string; kind?: "page" | "result" };

export type ApprovalSuggestion = { kind: "writes" | "command"; prefix?: string; label: string };

export type RepoFileChange = {
  path: string;
  status: "modified" | "added" | "deleted" | "untracked" | "renamed";
  staged: boolean;
  added: number;
  removed: number;
};

export type RepoChangesState = { git: boolean; branch: string | null; files: RepoFileChange[] };

export type Item = {
  kind: "user" | "assistant" | "tool_call" | "tool_result" | "error" | "usage" | "approval" | "notice";
  text?: string;
  attachments?: Attachment[];
  id?: string;
  name?: string;
  args?: Record<string, unknown>;
  output?: string;
  live_output?: string;
  is_error?: boolean;
  server?: boolean;
  sources?: Source[];
  message?: string;
  status?: string;
  model?: string;
  input_tokens?: number;
  output_tokens?: number;
  cache_read_tokens?: number;
  cache_write_tokens?: number;
  cost_usd?: number;
  approval_id?: string;
  tool?: string;
  reason?: string;
  suggestion?: ApprovalSuggestion;
  resolved?: boolean;
  approved?: boolean;
  remember?: boolean;
};

export type RunEvent = Item & {
  type: string;
  seq: number;
  delta?: string;
  usage?: Partial<Item>;
  saved?: Saved; // with "saved": the agent saved the conversation into the brain
};

export type Account = {
  kind: "claude" | "codex";
  label: string;
  installed: boolean;
  signed_in: boolean;
  detail: string | null;
};

export type Login = {
  id: string;
  kind: string;
  status: "starting" | "waiting" | "verifying" | "done" | "failed" | "cancelled";
  url: string | null;
  user_code: string | null;
  needs_code: boolean;
  message: string;
};

/** A note as the brain holds it. `id` is its path in the vault. */
export type Note = { id: string; title: string; summary: string; body: string; type: string; updated: string };

export class Unauthorized extends Error {}

const TOKEN_KEY = "ai-brain-token";

export function setToken(token: string) {
  localStorage.setItem(TOKEN_KEY, token);
}

function headers(): Record<string, string> {
  const token = typeof window === "undefined" ? "" : localStorage.getItem(TOKEN_KEY) || "";
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...headers(), ...(init.headers || {}) },
  });
  if (res.status === 401) throw new Unauthorized("unauthorized");
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `${res.status} ${res.statusText}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  recipes: () => request<Recipe[]>("/api/recipes"),
  saveRecipe: (recipe: SaveRecipePayload) =>
    request<Recipe>("/api/recipes", { method: "POST", body: JSON.stringify(recipe) }),
  deleteRecipe: (id: string) => request<{ removed: boolean }>(`/api/recipes/${id}`, { method: "DELETE" }),
  mcpServers: () => request<SavedMcpServer[]>("/api/mcp"),
  saveMcp: (server: SaveMcpServerPayload) =>
    request<SavedMcpServer>("/api/mcp", { method: "POST", body: JSON.stringify(server) }),
  deleteMcp: (id: string) => request<{ removed: boolean }>(`/api/mcp/${encodeURIComponent(id)}`, { method: "DELETE" }),
  testMcp: (server: Partial<SaveMcpServerPayload>) =>
    request<McpTestResult>("/api/mcp/test", { method: "POST", body: JSON.stringify(server) }),
  testSavedMcp: (id: string) => request<McpTestResult>(`/api/mcp/${encodeURIComponent(id)}/test`, { method: "POST" }),
  providers: () => request<ProviderInfo[]>("/api/providers"),
  threads: () => request<Thread[]>("/api/threads"),
  thread: (id: string) =>
    request<Thread & { items: Item[]; active_run: string | null; options: ThreadOptions | null; saved: Saved | null }>(
      `/api/threads/${id}`,
    ),
  save: (id: string) => request<Saved>(`/api/threads/${id}/save`, { method: "POST" }),
  saved: (id: string) => request<Saved | null>(`/api/threads/${id}/saved`),
  /** What the librarian changed when it last filed this conversation; null when that isn't known. */
  filing: (id: string) => request<FilingChange[] | null>(`/api/threads/${id}/filing`),
  filingDiff: (id: string, path: string) =>
    request<{ diff: string }>(`/api/threads/${id}/filing/diff?path=${encodeURIComponent(path)}`),
  undoFiling: (id: string, path?: string) =>
    request<Undone>(`/api/threads/${id}/filing/undo`, {
      method: "POST",
      body: JSON.stringify({ path: path ?? null }),
    }),
  gardener: () => request<GardenerState>("/api/gardener"),
  runGardener: (merge?: boolean) =>
    request<{ running: boolean }>("/api/gardener/run", {
      method: "POST",
      body: JSON.stringify({ merge: merge ?? null }),
    }),
  settings: () => request<PlatformSettings>("/api/settings"),
  updateSettings: (patch: Partial<PlatformSettings>) =>
    request<PlatformSettings>("/api/settings", { method: "PATCH", body: JSON.stringify(patch) }),
  bulkBatches: () => request<BulkBatchesState>("/api/import/batches"),
  bulkPlan: (source: string) =>
    request<BulkPlanResult>("/api/import/plan", { method: "POST", body: JSON.stringify({ source }) }),
  bulkRun: (body: { batch_id: string; extract_only?: boolean; limit?: number | null; max_cost_usd?: number | null }) =>
    request<{ id: string; running: boolean }>("/api/import/run", { method: "POST", body: JSON.stringify(body) }),
  gardenerDiff: (run: string, path: string) =>
    request<{ diff: string }>(`/api/gardener/${run}/diff?path=${encodeURIComponent(path)}`),
  undoGardener: (run: string) =>
    request<{ restored: string[]; skipped: string[] }>(`/api/gardener/${run}/undo`, { method: "POST" }),
  /** Take a note off the list of notes found only by search (no note: the whole list). */
  forgetMisses: (note?: string) =>
    request<{ forgotten: number }>("/api/misses/forget", {
      method: "POST",
      body: JSON.stringify({ note: note ?? null }),
    }),
  /** The user left this conversation: by the saving policy it was saved, or the user is to be asked. */
  leave: (id: string) => request<Left>(`/api/threads/${id}/leave`, { method: "POST" }),
  declineSave: (id: string) => request<{ ok: boolean }>(`/api/threads/${id}/save/decline`, { method: "POST" }),
  newThread: (recipe: string, options?: Partial<ThreadOptions>) =>
    request<Thread & { options: ThreadOptions }>("/api/threads", {
      method: "POST",
      body: JSON.stringify({ recipe, options }),
    }),
  setOptions: (id: string, options: Partial<ThreadOptions>) =>
    request<{ options: ThreadOptions }>(`/api/threads/${id}`, { method: "PATCH", body: JSON.stringify({ options }) }),
  projects: () => request<ProjectsState>("/api/projects"),
  addProject: (project: { name: string; folder?: string; git_url?: string; machine?: string }) =>
    request<Project>("/api/projects", { method: "POST", body: JSON.stringify(project) }),
  /** The folders in a folder: of the app's own places, or of a connected computer. */
  browseFolders: (path?: string | null, machine?: string | null) => {
    const query = new URLSearchParams();
    if (path) query.set("path", path);
    if (machine) query.set("machine", machine);
    return request<Browse>(`/api/projects/browse${query.size ? `?${query}` : ""}`);
  },
  /** A one-time code for connecting a computer with `brain connect`. */
  connectorCode: () => request<{ code: string; minutes: number }>("/api/connectors/code", { method: "POST" }),
  connectorRequests: () => request<PairingRequest[]>("/api/connectors/requests"),
  approveConnectorRequest: (id: string) =>
    request<{ id: string; name: string }>(`/api/connectors/requests/${id}/approve`, { method: "POST" }),
  denyConnectorRequest: (id: string) =>
    request<{ denied: boolean }>(`/api/connectors/requests/${id}/deny`, { method: "POST" }),
  connectorDownloads: () => request<{ items: ConnectorDownload[] }>("/api/connectors/downloads"),
  removeConnector: (id: string) => request<{ removed: boolean }>(`/api/connectors/${id}`, { method: "DELETE" }),
  removeProject: (id: string) => request<{ removed: boolean }>(`/api/projects/${id}`, { method: "DELETE" }),
  /** Have an agent write (or bring up to date) the project's code map; the work is a conversation. */
  mapProject: (id: string) => request<{ thread: string; run: string }>(`/api/projects/${id}/map`, { method: "POST" }),
  projectChanges: (id: string) => request<RepoChangesState>(`/api/projects/${id}/changes`),
  projectDiff: (id: string, path: string) =>
    request<{ diff: string }>(`/api/projects/${id}/diff?path=${encodeURIComponent(path)}`),
  projectRevert: (id: string, path?: string) =>
    request<{ reverted: string[]; skipped: string[] }>(`/api/projects/${id}/revert`, {
      method: "POST",
      body: JSON.stringify({ path: path ?? null }),
    }),
  projectCommit: (id: string, message: string, paths?: string[]) =>
    request<{ commit: string; branch: string | null; subject: string; summary: string }>(`/api/projects/${id}/commit`, {
      method: "POST",
      body: JSON.stringify({ message, paths: paths ?? null }),
    }),
  projectPush: (id: string, remote = "origin", branch?: string) =>
    request<{ remote: string; branch: string; output: string }>(`/api/projects/${id}/push`, {
      method: "POST",
      body: JSON.stringify({ remote, branch: branch ?? null }),
    }),
  deleteThread: (id: string) => request<{ ok: boolean }>(`/api/threads/${id}`, { method: "DELETE" }),
  send: (id: string, text: string, attachments: string[] = []) =>
    request<{ run_id: string }>(`/api/threads/${id}/messages`, {
      method: "POST",
      body: JSON.stringify({ text, attachments }),
    }),
  upload: (file: File) =>
    request<Attachment>(`/api/uploads?name=${encodeURIComponent(file.name)}`, {
      method: "POST",
      body: file,
      headers: { "Content-Type": "application/octet-stream" },
    }),
  /** An attached image's bytes. (An <img> can't fetch it: the token goes in a header.) */
  image: async (id: string): Promise<Blob> => {
    const res = await fetch(`/api/uploads/${id}/image`, { headers: headers() });
    if (res.status === 401) throw new Unauthorized("unauthorized");
    if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
    return res.blob();
  },
  /** An attached audio clip's bytes for inline <audio> playback. */
  audio: async (id: string): Promise<Blob> => {
    const res = await fetch(`/api/uploads/${id}/audio`, { headers: headers() });
    if (res.status === 401) throw new Unauthorized("unauthorized");
    if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
    return res.blob();
  },
  deleteUpload: (id: string) => request<{ ok: boolean }>(`/api/uploads/${id}`, { method: "DELETE" }),
  cancel: (runId: string) => request<{ cancelled: boolean }>(`/api/runs/${runId}/cancel`, { method: "POST" }),
  graph: () => request<BrainGraph>("/api/graph"),
  /** A note by its path, or by what a link says: its name, or a folder's path. */
  note: (path: string) => request<Note>(`/api/notes/${path.split("/").map(encodeURIComponent).join("/")}`),
  accounts: () => request<Account[]>("/api/accounts"),
  startLogin: (kind: string) => request<Login>(`/api/accounts/${kind}/login`, { method: "POST" }),
  login: (id: string) => request<Login>(`/api/accounts/logins/${id}`),
  loginCode: (id: string, code: string) =>
    request<Login>(`/api/accounts/logins/${id}/code`, { method: "POST", body: JSON.stringify({ code }) }),
  cancelLogin: (id: string) => request<Login>(`/api/accounts/logins/${id}`, { method: "DELETE" }),
  logout: (kind: string) => request<Account>(`/api/accounts/${kind}/logout`, { method: "POST" }),
  decide: (approvalId: string, approved: boolean, remember = false) =>
    request<{ ok: boolean }>(`/api/approvals/${approvalId}`, {
      method: "POST",
      body: JSON.stringify({ approved, remember }),
    }),
};

/** Complete server-sent events in `buffer`, and the unfinished remainder to keep for the next chunk. */
export function parseSse(buffer: string): { events: RunEvent[]; rest: string } {
  const events: RunEvent[] = [];
  let cut: number;
  while ((cut = buffer.indexOf("\n\n")) >= 0) {
    const block = buffer.slice(0, cut);
    buffer = buffer.slice(cut + 2);
    const data = block
      .split("\n")
      .filter((l) => l.startsWith("data: "))
      .map((l) => l.slice(6))
      .join("\n");
    if (data) events.push(JSON.parse(data) as RunEvent);
  }
  return { events, rest: buffer };
}

/** Follow a run's events from `after`, reconnecting on network hiccups, until it is done. */
export async function* runEvents(runId: string, signal: AbortSignal): AsyncGenerator<RunEvent> {
  let after = 0;
  for (let attempt = 0; attempt < 20 && !signal.aborted; attempt++) {
    let res: Response;
    try {
      res = await fetch(`/api/runs/${runId}/events?after=${after}`, { headers: headers(), signal });
    } catch {
      if (signal.aborted) return;
      await new Promise((r) => setTimeout(r, 1000));
      continue;
    }
    if (res.status === 401) throw new Unauthorized("unauthorized");
    if (!res.ok || !res.body) return;
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    try {
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parsed = parseSse(buffer);
        buffer = parsed.rest;
        for (const event of parsed.events) {
          after = event.seq + 1;
          yield event;
          if (event.type === "done") return;
        }
      }
    } catch {
      if (signal.aborted) return;
    }
    await new Promise((r) => setTimeout(r, 500)); // stream ended early: reconnect from `after`
  }
}
