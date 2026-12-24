"use client";

import { useEffect, useState } from "react";
import { api, McpServerConfig, ProviderInfo, Recipe, SaveRecipePayload, Unauthorized } from "@/lib/api";

type McpDraft = {
  name: string;
  transport: "http" | "stdio";
  url: string;
  command: string;
  extra: string; // KEY=VALUE lines (headers for http, env for stdio)
  approve: boolean;
};

type FormState = {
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
  mcps: McpDraft[];
};

const EMPTY_FORM: FormState = {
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
  mcps: [],
};

const BOOKKEEPER_TEMPLATE: FormState = {
  ...EMPTY_FORM,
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

const RESEARCHER_TEMPLATE: FormState = {
  ...EMPTY_FORM,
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

function formFromRecipe(r: Recipe): FormState {
  const mcps: McpDraft[] = Object.entries(r.mcp_servers || {}).map(([name, cfg]) => ({
    name,
    transport: cfg.url ? "http" : "stdio",
    url: cfg.url || "",
    command: (cfg.command || []).join(" "),
    extra: formatKv(cfg.url ? cfg.headers : cfg.env),
    approve: cfg.approve !== false,
  }));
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
    mcps,
  };
}

export function RecipesDialog({
  recipes,
  providers,
  onClose,
  onUse,
  onChanged,
  onFail,
}: {
  recipes: Recipe[];
  providers: ProviderInfo[];
  onClose: () => void;
  onUse: (recipeId: string) => void;
  onChanged: () => void;
  onFail: (e: unknown) => void;
}) {
  const plain = recipes.filter((r) => !r.project);
  const [form, setForm] = useState<FormState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      onClose();
    };
    document.addEventListener("keydown", key, true);
    return () => document.removeEventListener("keydown", key, true);
  }, [onClose]);

  const handleErr = (e: unknown) =>
    e instanceof Unauthorized ? onFail(e) : setError(e instanceof Error ? e.message : String(e));

  const save = async (ev: React.FormEvent) => {
    ev.preventDefault();
    if (!form) return;
    setError(null);
    const id = form.editing ? form.id : form.id.trim() || slugify(form.name);
    if (!id) {
      setError("Give this agent a name or id.");
      return;
    }
    const mcpServers: Record<string, McpServerConfig> = {};
    for (const m of form.mcps) {
      const mname = m.name.trim().toLowerCase();
      if (!mname) {
        setError("Every MCP server needs a name.");
        return;
      }
      if (m.transport === "http") {
        if (!m.url.trim()) {
          setError(`MCP server "${mname}" needs an http(s) URL.`);
          return;
        }
        mcpServers[mname] = {
          url: m.url.trim(),
          headers: parseKv(m.extra),
          approve: m.approve,
        };
      } else {
        const parts = m.command.trim().split(/\s+/).filter(Boolean);
        if (!parts.length) {
          setError(`MCP server "${mname}" needs a command.`);
          return;
        }
        mcpServers[mname] = {
          command: parts,
          env: parseKv(m.extra),
          approve: m.approve,
        };
      }
    }

    const payload: SaveRecipePayload = {
      id,
      name: form.name.trim() || id,
      description: form.description.trim(),
      instructions: form.instructions,
      provider: form.provider || null,
      model: form.model.trim() || null,
      effort: null,
      tools: {
        files: form.files,
        shell: form.shell,
        web: form.web,
        bookkeeping: form.bookkeeping,
      },
      workspaces: form.workspaces
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean),
      shell_allow: form.shellAllow
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean),
      approve_writes: form.approveWrites,
      save: form.save || null,
      mcp_servers: mcpServers,
    };

    setBusy(true);
    try {
      await api.saveRecipe(payload);
      onChanged();
      setForm(null);
    } catch (e) {
      handleErr(e);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (r: Recipe) => {
    const msg = r.builtin
      ? `Reset "${r.name}" back to the built-in default?`
      : `Delete agent "${r.name}"? Existing chats stay in your history.`;
    if (!confirm(msg)) return;
    setError(null);
    setBusy(true);
    try {
      await api.deleteRecipe(r.id);
      onChanged();
      if (form?.id === r.id) setForm(null);
    } catch (e) {
      handleErr(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal projects recipes-modal" role="dialog" aria-label="Agent recipes">
        <div className="modal-head">
          <h2>Agents &amp; MCP</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>
        <p className="muted">
          Create specialized agents (research, bookkeeping, ops) with custom instructions, ledger tools, and external
          MCP servers — without editing YAML by hand.
        </p>
        {error && (
          <p className="err" role="alert">
            {error}
          </p>
        )}

        {!form ? (
          <>
            <div className="recipe-templates">
              <button className="btn small primary" onClick={() => setForm(EMPTY_FORM)}>
                New agent
              </button>
              <button className="btn small" onClick={() => setForm(BOOKKEEPER_TEMPLATE)}>
                + Bookkeeper template
              </button>
              <button className="btn small" onClick={() => setForm(RESEARCHER_TEMPLATE)}>
                + Researcher template
              </button>
            </div>
            <ul className="project-list">
              {plain.map((r) => {
                const mcpNames = Object.keys(r.mcp_servers || {});
                return (
                  <li key={r.id} className="project">
                    <div className="project-head">
                      <strong>{r.name}</strong>
                      <span className="muted">
                        {r.id}
                        {r.tools.bookkeeping && " · bookkeeping"}
                        {mcpNames.length > 0 && ` · MCP: ${mcpNames.join(", ")}`}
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
                      <button className="btn small" onClick={() => setForm(formFromRecipe(r))}>
                        Edit
                      </button>
                      {!r.builtin && (
                        <button className="btn-text" disabled={busy} onClick={() => remove(r)}>
                          Delete
                        </button>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          </>
        ) : (
          <form className="recipe-form" onSubmit={save}>
            <div className="recipe-grid">
              <label className="field">
                <span className="field-label">Name</span>
                <input
                  value={form.name}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      name: e.target.value,
                      ...(form.editing ? {} : { id: slugify(e.target.value) }),
                    })
                  }
                  placeholder="Bookkeeper"
                  required
                />
              </label>
              <label className="field">
                <span className="field-label">ID (lowercase kebab-case)</span>
                <input
                  value={form.id}
                  disabled={form.editing}
                  onChange={(e) => setForm({ ...form, id: e.target.value })}
                  placeholder="bookkeeper"
                  required
                />
              </label>
            </div>
            <label className="field">
              <span className="field-label">Description</span>
              <input
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
                placeholder="What this agent is for"
              />
            </label>
            <label className="field">
              <span className="field-label">Instructions</span>
              <textarea
                rows={4}
                value={form.instructions}
                onChange={(e) => setForm({ ...form, instructions: e.target.value })}
                placeholder="Extra rules and workflow instructions for this agent"
              />
            </label>
            <div className="recipe-grid">
              <label className="field">
                <span className="field-label">Default provider (optional)</span>
                <select value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value })}>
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
                  value={form.model}
                  onChange={(e) => setForm({ ...form, model: e.target.value })}
                  placeholder="e.g. qwen3:32b or opus"
                />
              </label>
              <label className="field">
                <span className="field-label">Auto-save chats</span>
                <select
                  value={form.save}
                  onChange={(e) => setForm({ ...form, save: e.target.value as FormState["save"] })}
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
                  checked={form.web}
                  onChange={(e) => setForm({ ...form, web: e.target.checked })}
                />{" "}
                Web search &amp; fetch
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={form.bookkeeping}
                  onChange={(e) => setForm({ ...form, bookkeeping: e.target.checked })}
                />{" "}
                Bookkeeping ledger (CSV)
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={form.files}
                  onChange={(e) => setForm({ ...form, files: e.target.checked })}
                />{" "}
                Files
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={form.shell}
                  onChange={(e) => setForm({ ...form, shell: e.target.checked })}
                />{" "}
                Shell
              </label>
            </div>

            {(form.files || form.shell) && (
              <div className="recipe-grid">
                <label className="field">
                  <span className="field-label">Workspaces (one folder per line)</span>
                  <textarea
                    rows={2}
                    value={form.workspaces}
                    onChange={(e) => setForm({ ...form, workspaces: e.target.value })}
                    placeholder="/workspaces/my-folder"
                  />
                </label>
                {form.shell && (
                  <label className="field">
                    <span className="field-label">Shell allowlist (one prefix per line)</span>
                    <textarea
                      rows={2}
                      value={form.shellAllow}
                      onChange={(e) => setForm({ ...form, shellAllow: e.target.value })}
                      placeholder="git status"
                    />
                  </label>
                )}
              </div>
            )}

            <section className="mcp-section">
              <div className="machines-head">
                <h3>External MCP servers</h3>
                <button
                  type="button"
                  className="btn small"
                  onClick={() =>
                    setForm({
                      ...form,
                      mcps: [
                        ...form.mcps,
                        { name: "", transport: "http", url: "", command: "", extra: "", approve: true },
                      ],
                    })
                  }
                >
                  + Add MCP server
                </button>
              </div>
              {form.mcps.length === 0 && (
                <p className="muted">
                  None attached. Attach HTTP or stdio MCP servers (browser, email, DB, accounting).
                </p>
              )}
              {form.mcps.map((m, idx) => (
                <div key={idx} className="mcp-row">
                  <div className="recipe-grid">
                    <input
                      value={m.name}
                      onChange={(e) =>
                        setForm({
                          ...form,
                          mcps: form.mcps.map((x, i) => (i === idx ? { ...x, name: e.target.value } : x)),
                        })
                      }
                      placeholder="Server name (e.g. email)"
                    />
                    <select
                      value={m.transport}
                      onChange={(e) =>
                        setForm({
                          ...form,
                          mcps: form.mcps.map((x, i) =>
                            i === idx ? { ...x, transport: e.target.value as "http" | "stdio" } : x,
                          ),
                        })
                      }
                    >
                      <option value="http">HTTP (Streamable)</option>
                      <option value="stdio">Stdio command</option>
                    </select>
                  </div>
                  {m.transport === "http" ? (
                    <input
                      value={m.url}
                      onChange={(e) =>
                        setForm({
                          ...form,
                          mcps: form.mcps.map((x, i) => (i === idx ? { ...x, url: e.target.value } : x)),
                        })
                      }
                      placeholder="https://example.com/mcp"
                    />
                  ) : (
                    <input
                      value={m.command}
                      onChange={(e) =>
                        setForm({
                          ...form,
                          mcps: form.mcps.map((x, i) => (i === idx ? { ...x, command: e.target.value } : x)),
                        })
                      }
                      placeholder="npx -y @modelcontextprotocol/server-memory"
                    />
                  )}
                  <textarea
                    rows={2}
                    value={m.extra}
                    onChange={(e) =>
                      setForm({
                        ...form,
                        mcps: form.mcps.map((x, i) => (i === idx ? { ...x, extra: e.target.value } : x)),
                      })
                    }
                    placeholder={
                      m.transport === "http"
                        ? "Optional headers (KEY=VALUE per line, supports ${ENV_VAR})"
                        : "Optional env vars (KEY=VALUE per line, supports ${ENV_VAR})"
                    }
                  />
                  <div className="mcp-foot">
                    <label>
                      <input
                        type="checkbox"
                        checked={m.approve}
                        onChange={(e) =>
                          setForm({
                            ...form,
                            mcps: form.mcps.map((x, i) => (i === idx ? { ...x, approve: e.target.checked } : x)),
                          })
                        }
                      />{" "}
                      Ask approval before tool calls
                    </label>
                    <button
                      type="button"
                      className="btn-text"
                      onClick={() => setForm({ ...form, mcps: form.mcps.filter((_, i) => i !== idx) })}
                    >
                      Remove
                    </button>
                  </div>
                </div>
              ))}
            </section>

            <div className="project-actions">
              <button className="btn primary" type="submit" disabled={busy}>
                Save agent
              </button>
              <button
                className="btn"
                type="button"
                onClick={() => {
                  setError(null);
                  setForm(null);
                }}
              >
                Cancel
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
