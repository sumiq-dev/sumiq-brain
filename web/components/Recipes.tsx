"use client";

import { useCallback, useEffect, useState } from "react";
import {
  api,
  McpServerConfig,
  McpTestResult,
  ProviderInfo,
  Recipe,
  SavedMcpServer,
  SaveMcpServerPayload,
  SaveRecipePayload,
  Unauthorized,
} from "@/lib/api";

type Tab = "mcp" | "agents";
type ClientGuide = "claude" | "antigravity" | "codex" | "http";

function brainMcpEndpoint(): string {
  const host = typeof window !== "undefined" && window.location.hostname ? window.location.hostname : "127.0.0.1";
  return `http://${host}:8765/mcp`;
}

function clientSnippet(client: ClientGuide, endpoint: string): { label: string; note: string; code: string } {
  if (client === "claude") {
    return {
      label: "Claude Code",
      note: "Run once in your terminal (replace <BRAIN_TOKEN> with your token from .env):",
      code: `claude mcp add --transport http sumiq-brain ${endpoint} --header "Authorization: Bearer <BRAIN_TOKEN>"`,
    };
  }
  if (client === "antigravity") {
    return {
      label: "Antigravity",
      note: "Add to ~/.gemini/antigravity/mcp_config.json:",
      code: JSON.stringify(
        {
          mcpServers: {
            "sumiq-brain": {
              serverUrl: endpoint,
              headers: { Authorization: "Bearer <BRAIN_TOKEN>" },
            },
          },
        },
        null,
        2,
      ),
    };
  }
  if (client === "codex") {
    return {
      label: "Codex / stdio",
      note: "For Codex CLI or any local stdio MCP client (point at your vault folder):",
      code: `brain serve /path/to/data/vault`,
    };
  }
  return {
    label: "HTTP endpoint",
    note: "Streamable HTTP MCP endpoint with Bearer token authentication:",
    code: `URL: ${endpoint}\nHeader: Authorization: Bearer <BRAIN_TOKEN>`,
  };
}

type McpFormState = {
  id: string;
  editing: boolean;
  label: string;
  description: string;
  transport: "http" | "stdio";
  url: string;
  command: string;
  extra: string; // KEY=VALUE lines (headers for http, env for stdio)
  approve: boolean;
  enabled: boolean;
  everywhere: boolean;
  timeout: string;
};

type AgentFormState = {
  id: string;
  editing: boolean;
  name: string;
  description: string;
  instructions: string;
  provider: string;
  model: string;
  save: "" | "always" | "ask" | "never";
  web: boolean;
  bookkeeping: boolean;
  files: boolean;
  shell: boolean;
  workspaces: string;
  shellAllow: string;
  approveWrites: boolean;
  mcpRefs: string[];
  inlineMcps: Record<string, McpServerConfig>;
};

const EMPTY_MCP: McpFormState = {
  id: "",
  editing: false,
  label: "",
  description: "",
  transport: "http",
  url: "",
  command: "",
  extra: "",
  approve: true,
  enabled: true,
  everywhere: true,
  timeout: "60",
};

const MCP_PRESETS: { title: string; state: McpFormState }[] = [
  {
    title: "+ Playwright browser",
    state: {
      ...EMPTY_MCP,
      id: "playwright",
      label: "Playwright browser",
      description: "Browse interactive web pages, click buttons, and take screenshots.",
      transport: "stdio",
      command: "npx -y @playwright/mcp@latest",
      approve: true,
      enabled: true,
      everywhere: true,
    },
  },
  {
    title: "+ Memory",
    state: {
      ...EMPTY_MCP,
      id: "memory",
      label: "Knowledge graph memory",
      description: "Lightweight local entity-relation memory MCP server.",
      transport: "stdio",
      command: "npx -y @modelcontextprotocol/server-memory",
      approve: false,
      enabled: true,
      everywhere: true,
    },
  },
];

const EMPTY_AGENT: AgentFormState = {
  id: "",
  editing: false,
  name: "",
  description: "",
  instructions: "",
  provider: "",
  model: "",
  save: "",
  web: true,
  bookkeeping: false,
  files: false,
  shell: false,
  workspaces: "",
  shellAllow: "",
  approveWrites: true,
  mcpRefs: [],
  inlineMcps: {},
};

const BOOKKEEPER_TEMPLATE: AgentFormState = {
  ...EMPTY_AGENT,
  id: "bookkeeper",
  name: "Bookkeeper",
  description: "Processes receipts, invoices, and expenses into the deterministic CSV ledger.",
  instructions:
    "You manage bookkeeping in the brain.\n" +
    "- Always use ledger_record / ledger_query / ledger_delete for accounting entries and totals (never compute sums by hand).\n" +
    "- Link every recorded receipt or invoice back to its source note (e.g. [[2026-12-24-hosting-invoice]]).\n" +
    "- Handle German and English invoices (19%, 7%, or 0% MwSt/VAT) and flag missing invoice numbers or unclear tax rates.",
  save: "always",
  web: false,
  bookkeeping: true,
};

const RESEARCHER_TEMPLATE: AgentFormState = {
  ...EMPTY_AGENT,
  id: "researcher",
  name: "Researcher",
  description: "Deep web & vault research with source citations and distilled notes.",
  instructions:
    "You perform thorough research combining the user's brain and the web.\n" +
    "- Check existing vault notes first before searching the web.\n" +
    "- Cite every source with URLs and dates, distinguish confirmed facts from speculation, and offer to file distilled findings into the brain.",
  save: "always",
  web: true,
  bookkeeping: false,
};

const slugify = (text: string) =>
  text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");

function parseKv(raw: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of raw.split("\n")) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const eq = trimmed.indexOf("=");
    if (eq > 0) out[trimmed.slice(0, eq).trim()] = trimmed.slice(eq + 1).trim();
  }
  return out;
}

function formatKv(map?: Record<string, string>): string {
  if (!map) return "";
  return Object.entries(map)
    .map(([k, v]) => `${k}=${v}`)
    .join("\n");
}

function splitCommand(cmd: string): string[] {
  const parts: string[] = [];
  const re = /"([^"]*)"|'([^']*)'|(\S+)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(cmd)) !== null) {
    parts.push(m[1] ?? m[2] ?? m[3]);
  }
  return parts;
}

function formFromMcp(s: SavedMcpServer): McpFormState {
  return {
    id: s.id,
    editing: true,
    label: s.label,
    description: s.description || "",
    transport: s.transport,
    url: s.url || "",
    command: (s.command || []).join(" "),
    extra: formatKv(s.transport === "http" ? s.headers : s.env),
    approve: s.approve,
    enabled: s.enabled,
    everywhere: s.global,
    timeout: String(s.timeout || 60),
  };
}

function formFromRecipe(r: Recipe): AgentFormState {
  return {
    id: r.id,
    editing: true,
    name: r.name,
    description: r.description || "",
    instructions: r.instructions || "",
    provider: r.provider || "",
    model: r.model || "",
    save: r.save || "",
    web: r.tools.web,
    bookkeeping: !!r.tools.bookkeeping,
    files: r.tools.files,
    shell: r.tools.shell,
    workspaces: (r.workspaces || []).join("\n"),
    shellAllow: (r.shell_allow || []).join("\n"),
    approveWrites: r.approve_writes !== false,
    mcpRefs: [...(r.mcp_refs || [])],
    inlineMcps: { ...(r.mcp_servers || {}) },
  };
}

function buildMcpPayload(form: McpFormState): { payload?: SaveMcpServerPayload; error?: string } {
  const id = form.editing ? form.id : form.id.trim() || slugify(form.label);
  if (!id) return { error: "Give this MCP server a name." };
  const timeoutNum = Number(form.timeout);
  const timeout = Number.isFinite(timeoutNum) && timeoutNum > 0 ? timeoutNum : 60;
  if (form.transport === "http") {
    const url = form.url.trim();
    if (!url) return { error: "Enter the server's http(s) URL." };
    return {
      payload: {
        id,
        label: form.label.trim() || id,
        description: form.description.trim(),
        url,
        command: [],
        headers: parseKv(form.extra),
        env: {},
        approve: form.approve,
        timeout,
        enabled: form.enabled,
        global: form.everywhere,
      },
    };
  }
  const command = splitCommand(form.command.trim());
  if (!command.length) return { error: "Enter the command to launch this local MCP server." };
  return {
    payload: {
      id,
      label: form.label.trim() || id,
      description: form.description.trim(),
      url: null,
      command,
      headers: {},
      env: parseKv(form.extra),
      approve: form.approve,
      timeout,
      enabled: form.enabled,
      global: form.everywhere,
    },
  };
}

function TestResultBanner({ result }: { result: McpTestResult }) {
  if (!result.ok) {
    return (
      <div className="mcp-test-result err-box" role="status">
        <p className="err">Connection failed: {result.error || "Unknown error"}</p>
      </div>
    );
  }
  const preview = result.tools
    .slice(0, 8)
    .map((t) => t.name)
    .filter(Boolean);
  const more = result.count - preview.length;
  return (
    <div className="mcp-test-result ok-box" role="status">
      <p className="ok">
        Connected · {result.count} {result.count === 1 ? "tool" : "tools"} discovered
      </p>
      {preview.length > 0 && (
        <div className="mcp-tool-chips">
          {preview.map((name) => (
            <code key={name}>{name}</code>
          ))}
          {more > 0 && <span className="muted">+{more} more</span>}
        </div>
      )}
    </div>
  );
}

export function RecipesDialog({
  recipes,
  providers,
  forcedTab,
  onClose,
  onUse,
  onChanged,
  onFail,
}: {
  recipes: Recipe[];
  providers: ProviderInfo[];
  forcedTab?: Tab | null;
  onClose: () => void;
  onUse: (recipeId: string) => void;
  onChanged: () => void;
  onFail: (e: unknown) => void;
}) {
  const plain = recipes.filter((r) => !r.project);
  const [tab, setTab] = useState<Tab>(forcedTab || "mcp");
  const [clientGuide, setClientGuide] = useState<ClientGuide>("claude");
  const [copiedGuide, setCopiedGuide] = useState(false);
  const [servers, setServers] = useState<SavedMcpServer[]>([]);
  const [loadingMcp, setLoadingMcp] = useState(true);
  const [mcpForm, setMcpForm] = useState<McpFormState | null>(null);
  const [agentForm, setAgentForm] = useState<AgentFormState | null>(null);

  useEffect(() => {
    if (!forcedTab) return;
    setTab(forcedTab);
    setMcpForm(null);
    setAgentForm(null);
  }, [forcedTab]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<Record<string, McpTestResult>>({});
  const [draftTest, setDraftTest] = useState<McpTestResult | null>(null);
  const [testingDraft, setTestingDraft] = useState(false);

  const handleErr = useCallback(
    (e: unknown) => (e instanceof Unauthorized ? onFail(e) : setError(e instanceof Error ? e.message : String(e))),
    [onFail],
  );

  const loadServers = useCallback(async () => {
    setLoadingMcp(true);
    try {
      setServers(await api.mcpServers());
    } catch (e) {
      handleErr(e);
    } finally {
      setLoadingMcp(false);
    }
  }, [handleErr]);

  useEffect(() => {
    loadServers();
  }, [loadServers]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      onClose();
    };
    document.addEventListener("keydown", key, true);
    return () => document.removeEventListener("keydown", key, true);
  }, [onClose]);

  const switchTab = (next: Tab) => {
    setTab(next);
    setError(null);
  };

  // --- MCP server handlers ---

  const saveMcp = async (ev: React.FormEvent) => {
    ev.preventDefault();
    if (!mcpForm) return;
    setError(null);
    const { payload, error: err } = buildMcpPayload(mcpForm);
    if (!payload) {
      setError(err || "Invalid MCP server configuration.");
      return;
    }
    setBusy(true);
    try {
      await api.saveMcp(payload);
      await loadServers();
      setMcpForm(null);
      setDraftTest(null);
    } catch (e) {
      handleErr(e);
    } finally {
      setBusy(false);
    }
  };

  const quickToggleMcp = async (s: SavedMcpServer, patch: Partial<Pick<SavedMcpServer, "enabled" | "global">>) => {
    setError(null);
    setBusy(true);
    try {
      const updated = await api.saveMcp({
        id: s.id,
        label: s.label,
        description: s.description,
        url: s.transport === "http" ? s.url : null,
        command: s.transport === "stdio" ? s.command : [],
        headers: s.headers,
        env: s.env,
        approve: s.approve,
        timeout: s.timeout,
        enabled: patch.enabled ?? s.enabled,
        global: patch.global ?? s.global,
      });
      setServers((prev) => prev.map((x) => (x.id === s.id ? updated : x)));
    } catch (e) {
      handleErr(e);
    } finally {
      setBusy(false);
    }
  };

  const removeMcp = async (s: SavedMcpServer) => {
    if (!confirm(`Remove MCP server "${s.label}"?`)) return;
    setError(null);
    setBusy(true);
    try {
      await api.deleteMcp(s.id);
      setServers((prev) => prev.filter((x) => x.id !== s.id));
      setTestResults((prev) => {
        const next = { ...prev };
        delete next[s.id];
        return next;
      });
    } catch (e) {
      handleErr(e);
    } finally {
      setBusy(false);
    }
  };

  const testSaved = async (s: SavedMcpServer) => {
    setError(null);
    setTestingId(s.id);
    try {
      const res = await api.testSavedMcp(s.id);
      setTestResults((prev) => ({ ...prev, [s.id]: res }));
    } catch (e) {
      handleErr(e);
    } finally {
      setTestingId(null);
    }
  };

  const testDraft = async () => {
    if (!mcpForm) return;
    setError(null);
    const { payload, error: err } = buildMcpPayload(mcpForm);
    if (!payload) {
      setError(err || "Fill in the URL or command first.");
      return;
    }
    setTestingDraft(true);
    setDraftTest(null);
    try {
      const res = await api.testMcp({
        id: payload.id,
        url: payload.url,
        command: payload.command,
        headers: payload.headers,
        env: payload.env,
        approve: payload.approve,
        timeout: Math.min(payload.timeout || 20, 20),
      });
      setDraftTest(res);
    } catch (e) {
      handleErr(e);
    } finally {
      setTestingDraft(false);
    }
  };

  // --- Agent recipe handlers ---

  const saveAgent = async (ev: React.FormEvent) => {
    ev.preventDefault();
    if (!agentForm) return;
    setError(null);
    const id = agentForm.editing ? agentForm.id : agentForm.id.trim() || slugify(agentForm.name);
    if (!id) {
      setError("Give this agent a name or id.");
      return;
    }
    const payload: SaveRecipePayload = {
      id,
      name: agentForm.name.trim() || id,
      description: agentForm.description.trim(),
      instructions: agentForm.instructions,
      provider: agentForm.provider || null,
      model: agentForm.model.trim() || null,
      effort: null,
      tools: {
        files: agentForm.files,
        shell: agentForm.shell,
        web: agentForm.web,
        bookkeeping: agentForm.bookkeeping,
      },
      workspaces: agentForm.workspaces
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean),
      shell_allow: agentForm.shellAllow
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean),
      approve_writes: agentForm.approveWrites,
      save: agentForm.save || null,
      mcp_refs: agentForm.mcpRefs,
      mcp_servers: agentForm.inlineMcps,
    };

    setBusy(true);
    try {
      await api.saveRecipe(payload);
      onChanged();
      setAgentForm(null);
    } catch (e) {
      handleErr(e);
    } finally {
      setBusy(false);
    }
  };

  const removeAgent = async (r: Recipe) => {
    const msg = r.builtin
      ? `Reset "${r.name}" back to the built-in default?`
      : `Delete agent "${r.name}"? Existing chats stay in your history.`;
    if (!confirm(msg)) return;
    setError(null);
    setBusy(true);
    try {
      await api.deleteRecipe(r.id);
      onChanged();
      if (agentForm?.id === r.id) setAgentForm(null);
    } catch (e) {
      handleErr(e);
    } finally {
      setBusy(false);
    }
  };

  const toggleAgentMcpRef = (sid: string) => {
    if (!agentForm) return;
    const has = agentForm.mcpRefs.includes(sid);
    setAgentForm({
      ...agentForm,
      mcpRefs: has ? agentForm.mcpRefs.filter((x) => x !== sid) : [...agentForm.mcpRefs, sid],
    });
  };

  const enabledGlobalServers = servers.filter((s) => s.enabled && s.global);

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal projects recipes-modal" role="dialog" aria-label="Agents and MCP">
        <div className="modal-head">
          <h2>Agents &amp; MCP</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>

        <div className="settings-tabs" role="tablist" aria-label="Agents and MCP sections">
          <button
            type="button"
            role="tab"
            aria-selected={tab === "mcp"}
            className={`btn small ${tab === "mcp" ? "primary" : ""}`}
            onClick={() => switchTab("mcp")}
          >
            MCP Servers{servers.length > 0 ? ` (${servers.length})` : ""}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "agents"}
            className={`btn small ${tab === "agents" ? "primary" : ""}`}
            onClick={() => switchTab("agents")}
          >
            Agents ({plain.length})
          </button>
        </div>

        {error && (
          <p className="err" role="alert">
            {error}
          </p>
        )}

        {tab === "mcp" && !mcpForm && (
          <>
            <section className="mcp-connect-box" aria-label="Connect external clients to sumiq-brain">
              <div className="project-head">
                <strong>Connect your apps to sumiq-brain</strong>
                <span className="mcp-pill pill-ok">This brain&apos;s MCP</span>
              </div>
              <p className="muted mcp-desc">
                Let Claude Code, Antigravity, Codex, or any MCP client read and write this brain directly.
              </p>
              <div className="mcp-guide-tabs">
                {(["claude", "antigravity", "codex", "http"] as ClientGuide[]).map((key) => {
                  const item = clientSnippet(key, brainMcpEndpoint());
                  return (
                    <button
                      key={key}
                      type="button"
                      className={`btn small ${clientGuide === key ? "primary" : ""}`}
                      onClick={() => {
                        setClientGuide(key);
                        setCopiedGuide(false);
                      }}
                    >
                      {item.label}
                    </button>
                  );
                })}
              </div>
              {(() => {
                const guide = clientSnippet(clientGuide, brainMcpEndpoint());
                return (
                  <div className="mcp-guide-body">
                    <div className="mcp-guide-head">
                      <span className="muted">{guide.note}</span>
                      <button
                        type="button"
                        className="btn-text"
                        onClick={() => {
                          navigator.clipboard?.writeText(guide.code).catch(() => {});
                          setCopiedGuide(true);
                          setTimeout(() => setCopiedGuide(false), 1800);
                        }}
                      >
                        {copiedGuide ? "Copied" : "Copy"}
                      </button>
                    </div>
                    <pre className="mcp-guide-code">
                      <code>{guide.code}</code>
                    </pre>
                  </div>
                );
              })()}
            </section>

            <div className="mcp-section-head">
              <strong>External tool servers (for chat agents)</strong>
              <span className="mcp-pill pill-soft">Outbound tools</span>
            </div>
            <p className="muted">
              Give sumiq-brain&apos;s own chat agents extra tools (browser, calendar, databases, APIs). Servers set to{" "}
              <strong>Everywhere</strong> work automatically in all chats and project chats.
            </p>

            <div className="recipe-templates">
              <button
                className="btn small primary"
                onClick={() => {
                  setError(null);
                  setDraftTest(null);
                  setMcpForm(EMPTY_MCP);
                }}
              >
                + Add server
              </button>
              {MCP_PRESETS.map((preset) => (
                <button
                  key={preset.title}
                  className="btn small"
                  onClick={() => {
                    setError(null);
                    setDraftTest(null);
                    setMcpForm(preset.state);
                  }}
                >
                  {preset.title}
                </button>
              ))}
            </div>

            {loadingMcp ? (
              <p className="muted">Loading MCP servers…</p>
            ) : servers.length === 0 ? (
              <div className="mcp-empty">
                <p className="muted">
                  No MCP servers configured yet. Click <strong>+ Add server</strong> or try a starter preset above, then
                  use <strong>Test connection</strong> to verify its tools.
                </p>
              </div>
            ) : (
              <ul className="project-list">
                {servers.map((s) => {
                  const pill = !s.enabled ? "Paused" : s.global ? "Everywhere" : "Selected agents";
                  const pillClass = !s.enabled ? "pill-muted" : s.global ? "pill-ok" : "pill-soft";
                  const testRes = testResults[s.id];
                  return (
                    <li key={s.id} className="project mcp-card">
                      <div className="project-head">
                        <strong>{s.label}</strong>
                        <span className={`mcp-pill ${pillClass}`}>{pill}</span>
                        <span className="mcp-pill pill-muted">
                          {s.transport === "http" ? "Web URL" : "Local command"}
                        </span>
                      </div>
                      <code className="mcp-target">{s.transport === "http" ? s.url : s.command.join(" ")}</code>
                      {s.description && <p className="muted mcp-desc">{s.description}</p>}

                      <div className="mcp-toggles">
                        <label>
                          <input
                            type="checkbox"
                            checked={s.enabled}
                            disabled={busy}
                            onChange={(e) => quickToggleMcp(s, { enabled: e.target.checked })}
                          />{" "}
                          Enabled
                        </label>
                        <label>
                          <input
                            type="checkbox"
                            checked={s.global}
                            disabled={busy || !s.enabled}
                            onChange={(e) => quickToggleMcp(s, { global: e.target.checked })}
                          />{" "}
                          Use in all chats &amp; projects
                        </label>
                      </div>

                      {testRes && <TestResultBanner result={testRes} />}

                      <div className="project-actions">
                        <button
                          type="button"
                          className="btn small"
                          disabled={testingId === s.id}
                          onClick={() => testSaved(s)}
                        >
                          {testingId === s.id ? "Testing…" : "Test connection"}
                        </button>
                        <button
                          type="button"
                          className="btn small"
                          onClick={() => {
                            setError(null);
                            setDraftTest(testRes || null);
                            setMcpForm(formFromMcp(s));
                          }}
                        >
                          Edit
                        </button>
                        <button type="button" className="btn-text" disabled={busy} onClick={() => removeMcp(s)}>
                          Delete
                        </button>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </>
        )}

        {tab === "mcp" && mcpForm && (
          <form className="recipe-form" onSubmit={saveMcp}>
            <label className="field">
              <span className="field-label">Name</span>
              <input
                value={mcpForm.label}
                onChange={(e) =>
                  setMcpForm({
                    ...mcpForm,
                    label: e.target.value,
                    ...(mcpForm.editing ? {} : { id: slugify(e.target.value) }),
                  })
                }
                placeholder="e.g. Playwright browser, Notion, Stripe"
                required
              />
            </label>

            <div className="mcp-transport" role="radiogroup" aria-label="Connection type">
              <label className={mcpForm.transport === "http" ? "active" : ""}>
                <input
                  type="radio"
                  name="mcp-transport"
                  checked={mcpForm.transport === "http"}
                  onChange={() => setMcpForm({ ...mcpForm, transport: "http" })}
                />
                <span>
                  <strong>Web URL</strong>
                  <small>Remote HTTP MCP server</small>
                </span>
              </label>
              <label className={mcpForm.transport === "stdio" ? "active" : ""}>
                <input
                  type="radio"
                  name="mcp-transport"
                  checked={mcpForm.transport === "stdio"}
                  onChange={() => setMcpForm({ ...mcpForm, transport: "stdio" })}
                />
                <span>
                  <strong>Local command</strong>
                  <small>Runs locally via npx / uvx / binary</small>
                </span>
              </label>
            </div>

            {mcpForm.transport === "http" ? (
              <label className="field">
                <span className="field-label">Server URL</span>
                <input
                  value={mcpForm.url}
                  onChange={(e) => setMcpForm({ ...mcpForm, url: e.target.value })}
                  placeholder="https://example.com/mcp"
                  required
                />
              </label>
            ) : (
              <label className="field">
                <span className="field-label">Command</span>
                <input
                  value={mcpForm.command}
                  onChange={(e) => setMcpForm({ ...mcpForm, command: e.target.value })}
                  placeholder="npx -y @playwright/mcp@latest"
                  required
                />
              </label>
            )}

            <label className="field">
              <span className="field-label">Short note (optional)</span>
              <input
                value={mcpForm.description}
                onChange={(e) => setMcpForm({ ...mcpForm, description: e.target.value })}
                placeholder="What tools this server provides"
              />
            </label>

            <div className="check-row">
              <label>
                <input
                  type="checkbox"
                  checked={mcpForm.everywhere}
                  onChange={(e) => setMcpForm({ ...mcpForm, everywhere: e.target.checked })}
                />{" "}
                Use in all chats &amp; projects
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={mcpForm.approve}
                  onChange={(e) => setMcpForm({ ...mcpForm, approve: e.target.checked })}
                />{" "}
                Ask approval before running tools
              </label>
            </div>

            <details className="mcp-advanced" open={Boolean(mcpForm.extra)}>
              <summary>
                Advanced: {mcpForm.transport === "http" ? "auth headers" : "environment variables"} &amp; ID
              </summary>
              <div className="mcp-advanced-body">
                <label className="field">
                  <span className="field-label">
                    {mcpForm.transport === "http"
                      ? "HTTP headers (KEY=VALUE per line, supports ${ENV_VAR})"
                      : "Environment variables (KEY=VALUE per line, supports ${ENV_VAR})"}
                  </span>
                  <textarea
                    rows={2}
                    value={mcpForm.extra}
                    onChange={(e) => setMcpForm({ ...mcpForm, extra: e.target.value })}
                    placeholder={
                      mcpForm.transport === "http" ? "Authorization=Bearer ${MY_API_KEY}" : "API_KEY=${MY_API_KEY}"
                    }
                  />
                </label>
                <div className="recipe-grid">
                  <label className="field">
                    <span className="field-label">Server ID</span>
                    <input
                      value={mcpForm.id}
                      disabled={mcpForm.editing}
                      onChange={(e) => setMcpForm({ ...mcpForm, id: e.target.value })}
                      placeholder="playwright"
                    />
                  </label>
                  <label className="field">
                    <span className="field-label">Timeout (seconds)</span>
                    <input
                      type="number"
                      min={5}
                      max={300}
                      value={mcpForm.timeout}
                      onChange={(e) => setMcpForm({ ...mcpForm, timeout: e.target.value })}
                    />
                  </label>
                </div>
              </div>
            </details>

            {draftTest && <TestResultBanner result={draftTest} />}

            <div className="project-actions">
              <button className="btn small primary" type="submit" disabled={busy}>
                {busy ? "Saving…" : "Save server"}
              </button>
              <button type="button" className="btn small" disabled={testingDraft} onClick={testDraft}>
                {testingDraft ? "Testing…" : "Test connection"}
              </button>
              <button
                type="button"
                className="btn-text"
                onClick={() => {
                  setMcpForm(null);
                  setDraftTest(null);
                  setError(null);
                }}
              >
                Cancel
              </button>
            </div>
          </form>
        )}

        {tab === "agents" && !agentForm && (
          <>
            <p className="muted">
              Create specialized agents with custom instructions and tool access (e.g. Bookkeeper, Researcher).
              {enabledGlobalServers.length > 0 &&
                ` ${enabledGlobalServers.length} global MCP ${enabledGlobalServers.length === 1 ? "server is" : "servers are"} automatically active across all agents.`}
            </p>
            <div className="recipe-templates">
              <button className="btn small primary" onClick={() => setAgentForm(EMPTY_AGENT)}>
                New agent
              </button>
              <button className="btn small" onClick={() => setAgentForm(BOOKKEEPER_TEMPLATE)}>
                + Bookkeeper template
              </button>
              <button className="btn small" onClick={() => setAgentForm(RESEARCHER_TEMPLATE)}>
                + Researcher template
              </button>
            </div>
            <ul className="project-list">
              {plain.map((r) => {
                const extraMcp = [
                  ...(r.mcp_refs || []).filter((id) => !enabledGlobalServers.some((g) => g.id === id)),
                  ...Object.keys(r.mcp_servers || {}),
                ];
                return (
                  <li key={r.id} className="project">
                    <div className="project-head">
                      <strong>{r.name}</strong>
                      <span className="muted">
                        {r.id}
                        {r.tools.bookkeeping && " · bookkeeping"}
                        {extraMcp.length > 0 && ` · extra MCP: ${extraMcp.join(", ")}`}
                      </span>
                    </div>
                    {r.description && <p className="muted">{r.description}</p>}
                    <div className="project-actions">
                      <button
                        className="btn small primary"
                        onClick={() => {
                          onUse(r.id);
                          onClose();
                        }}
                      >
                        New chat
                      </button>
                      <button className="btn small" onClick={() => setAgentForm(formFromRecipe(r))}>
                        Edit
                      </button>
                      {!r.builtin && (
                        <button className="btn-text" disabled={busy} onClick={() => removeAgent(r)}>
                          Delete
                        </button>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          </>
        )}

        {tab === "agents" && agentForm && (
          <form className="recipe-form" onSubmit={saveAgent}>
            <div className="recipe-grid">
              <label className="field">
                <span className="field-label">Name</span>
                <input
                  value={agentForm.name}
                  onChange={(e) =>
                    setAgentForm({
                      ...agentForm,
                      name: e.target.value,
                      ...(agentForm.editing ? {} : { id: slugify(e.target.value) }),
                    })
                  }
                  placeholder="Bookkeeper"
                  required
                />
              </label>
              <label className="field">
                <span className="field-label">ID</span>
                <input
                  value={agentForm.id}
                  disabled={agentForm.editing}
                  onChange={(e) => setAgentForm({ ...agentForm, id: e.target.value })}
                  placeholder="bookkeeper"
                  required
                />
              </label>
            </div>
            <label className="field">
              <span className="field-label">Description</span>
              <input
                value={agentForm.description}
                onChange={(e) => setAgentForm({ ...agentForm, description: e.target.value })}
                placeholder="What this agent is for"
              />
            </label>
            <label className="field">
              <span className="field-label">Instructions</span>
              <textarea
                rows={4}
                value={agentForm.instructions}
                onChange={(e) => setAgentForm({ ...agentForm, instructions: e.target.value })}
                placeholder="Extra rules and workflow instructions for this agent"
              />
            </label>
            <div className="recipe-grid">
              <label className="field">
                <span className="field-label">Default provider (optional)</span>
                <select
                  value={agentForm.provider}
                  onChange={(e) => setAgentForm({ ...agentForm, provider: e.target.value })}
                >
                  <option value="">Platform default</option>
                  {providers
                    .filter((p) => p.chat)
                    .map((p) => (
                      <option key={p.name} value={p.name}>
                        {p.label}
                      </option>
                    ))}
                </select>
              </label>
              <label className="field">
                <span className="field-label">Default model (optional)</span>
                <input
                  value={agentForm.model}
                  onChange={(e) => setAgentForm({ ...agentForm, model: e.target.value })}
                  placeholder="e.g. qwen3:32b or opus"
                />
              </label>
              <label className="field">
                <span className="field-label">Auto-save chats</span>
                <select
                  value={agentForm.save}
                  onChange={(e) => setAgentForm({ ...agentForm, save: e.target.value as AgentFormState["save"] })}
                >
                  <option value="">Platform default</option>
                  <option value="always">Always</option>
                  <option value="ask">Ask</option>
                  <option value="never">Never</option>
                </select>
              </label>
            </div>

            <div className="check-row">
              <label>
                <input
                  type="checkbox"
                  checked={agentForm.web}
                  onChange={(e) => setAgentForm({ ...agentForm, web: e.target.checked })}
                />{" "}
                Web search &amp; fetch
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={agentForm.bookkeeping}
                  onChange={(e) => setAgentForm({ ...agentForm, bookkeeping: e.target.checked })}
                />{" "}
                Bookkeeping ledger (CSV)
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={agentForm.files}
                  onChange={(e) => setAgentForm({ ...agentForm, files: e.target.checked })}
                />{" "}
                Files
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={agentForm.shell}
                  onChange={(e) => setAgentForm({ ...agentForm, shell: e.target.checked })}
                />{" "}
                Shell
              </label>
            </div>

            {(agentForm.files || agentForm.shell) && (
              <div className="recipe-grid">
                <label className="field">
                  <span className="field-label">Workspaces (one folder per line)</span>
                  <textarea
                    rows={2}
                    value={agentForm.workspaces}
                    onChange={(e) => setAgentForm({ ...agentForm, workspaces: e.target.value })}
                    placeholder="/workspaces/my-folder"
                  />
                </label>
                {agentForm.shell && (
                  <label className="field">
                    <span className="field-label">Shell allowlist (one prefix per line)</span>
                    <textarea
                      rows={2}
                      value={agentForm.shellAllow}
                      onChange={(e) => setAgentForm({ ...agentForm, shellAllow: e.target.value })}
                      placeholder="git status"
                    />
                  </label>
                )}
              </div>
            )}

            <section className="mcp-section">
              <div className="machines-head">
                <h3>MCP servers for this agent</h3>
                <button
                  type="button"
                  className="btn-text"
                  onClick={() => {
                    setAgentForm(null);
                    setTab("mcp");
                  }}
                >
                  Manage MCP servers →
                </button>
              </div>
              {servers.length === 0 ? (
                <p className="muted">
                  No saved MCP servers yet. Add one in the <strong>MCP Servers</strong> tab first.
                </p>
              ) : (
                <div className="mcp-checklist">
                  {servers.map((s) => {
                    const isGlobal = s.enabled && s.global;
                    const checked = isGlobal || agentForm.mcpRefs.includes(s.id);
                    return (
                      <label key={s.id} className={!s.enabled ? "muted" : ""}>
                        <input
                          type="checkbox"
                          checked={checked}
                          disabled={isGlobal || !s.enabled}
                          onChange={() => toggleAgentMcpRef(s.id)}
                        />{" "}
                        <span>{s.label}</span>
                        {isGlobal && <span className="mcp-pill pill-ok">Everywhere</span>}
                        {!s.enabled && <span className="mcp-pill pill-muted">Paused</span>}
                      </label>
                    );
                  })}
                </div>
              )}

              {Object.keys(agentForm.inlineMcps).length > 0 && (
                <details className="mcp-advanced">
                  <summary>Legacy inline MCP servers ({Object.keys(agentForm.inlineMcps).length})</summary>
                  <div className="mcp-advanced-body">
                    {Object.entries(agentForm.inlineMcps).map(([name, cfg]) => (
                      <div key={name} className="bulk-batch-row">
                        <span>
                          <strong>{name}</strong>{" "}
                          <code className="mcp-target">{cfg.url || (cfg.command || []).join(" ")}</code>
                        </span>
                        <button
                          type="button"
                          className="btn-text"
                          onClick={() => {
                            const next = { ...agentForm.inlineMcps };
                            delete next[name];
                            setAgentForm({ ...agentForm, inlineMcps: next });
                          }}
                        >
                          Remove
                        </button>
                      </div>
                    ))}
                  </div>
                </details>
              )}
            </section>

            <div className="project-actions">
              <button className="btn small primary" type="submit" disabled={busy}>
                {busy ? "Saving…" : "Save agent"}
              </button>
              <button type="button" className="btn small" onClick={() => setAgentForm(null)}>
                Cancel
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
