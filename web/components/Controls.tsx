"use client";

import { useEffect, useRef, useState } from "react";
import type { Access, ProviderInfo, Recipe, ThreadOptions } from "@/lib/api";

const EFFORT_LABELS: Record<string, string> = {
  low: "Low",
  medium: "Medium",
  high: "High",
  xhigh: "Extra high",
  max: "Max",
};

const ACCESS: { id: Access; label: string; hint: string }[] = [
  { id: "read", label: "Read only", hint: "Reads the brain, files and web; changes nothing" },
  { id: "ask", label: "Ask before changes", hint: "Writes and commands wait for your approval" },
  { id: "auto", label: "Full auto", hint: "No approvals: writes files and runs commands on its own" },
];

/** Closes a popover on a click outside it or on Escape. */
export function usePopover(open: boolean, setOpen: (open: boolean) => void) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const click = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", click);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("mousedown", click);
      document.removeEventListener("keydown", key);
    };
  }, [open, setOpen]);
  return box;
}

const KIND_TITLES: Record<string, string> = {
  claude_code: "Claude subscription",
  codex: "ChatGPT subscription",
  antigravity: "Antigravity subscription",
  anthropic: "Claude API",
};

/** A provider's name as people say it: "Claude subscription", "Local models", rather than its config key. */
export function providerTitle(p: ProviderInfo, all: ProviderInfo[]): string {
  const base =
    KIND_TITLES[p.kind] ??
    (p.name === "openai"
      ? "OpenAI API"
      : p.name === "local"
        ? "Local models"
        : p.name[0].toUpperCase() + p.name.slice(1));
  const clash = all.some((o) => o !== p && (KIND_TITLES[o.kind] ?? "") === base);
  return clash ? `${base} (${p.name})` : base;
}

function Check({ on }: { on: boolean }) {
  return (
    <svg className="check" viewBox="0 0 16 16" aria-hidden style={{ visibility: on ? "visible" : "hidden" }}>
      <path
        d="M3.5 8.5 6.5 11.5 12.5 4.5"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** One menu for the model and its thinking level: what can be used first, then what can't and why. */
function ModelMenu({
  providers,
  options,
  onChange,
  onAccounts,
}: {
  providers: ProviderInfo[];
  options: ThreadOptions;
  onChange: (update: Partial<ThreadOptions>) => void;
  onAccounts?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const box = usePopover(open, setOpen);
  const chat = providers.filter((p) => p.chat);
  // The conversation's own provider first, then local models, then the rest in the settings' order.
  const rank = (p: ProviderInfo) => (p.name === options.provider ? 0 : p.name === "local" ? 1 : 2);
  const ready = chat.filter((p) => p.available).sort((a, b) => rank(a) - rank(b));
  const blocked = chat.filter((p) => !p.available);
  const provider = providers.find((p) => p.name === options.provider);
  const model = provider?.models.find((m) => m.id === options.model);
  const efforts = model?.efforts ?? provider?.efforts ?? [];
  const value = `${options.provider}::${options.model ?? ""}`;
  const name = model?.label ?? options.model ?? "Default model";
  const effort = options.effort ? (EFFORT_LABELS[options.effort] ?? options.effort) : null;
  // The chosen model can't answer right now (signed out, no key, server down): say so on the button.
  const problem = provider
    ? provider.available
      ? null
      : provider.reason
    : providers.length
      ? "unknown provider"
      : null;

  const pick = (p: ProviderInfo, id: string | null) => {
    onChange(p.name === options.provider ? { model: id } : { provider: p.name, model: id });
    const next = p.models.find((m) => m.id === id);
    if (!(next?.efforts ?? p.efforts).length) setOpen(false);
  };
  const item = (p: ProviderInfo, id: string | null, label: string) => {
    const on = p.name === options.provider && (options.model ?? null) === id;
    return (
      <button
        key={id ?? ""}
        role="menuitemradio"
        aria-checked={on}
        className="menu-item"
        data-value={`${p.name}::${id ?? ""}`}
        onClick={() => pick(p, id)}
      >
        <Check on={on} />
        <span className="menu-item-label">{label}</span>
      </button>
    );
  };

  return (
    <div className="model-menu" ref={box}>
      <button
        className={`control model-button${problem ? " unavailable" : ""}`}
        aria-haspopup="menu"
        aria-expanded={open}
        data-value={value}
        title={
          (provider ? `${providerTitle(provider, providers)} · ${name}` : name) +
          (problem ? ` (can't be used: ${problem})` : "")
        }
        onClick={() => setOpen(!open)}
      >
        <span className="visually-hidden">Model: </span>
        <span className="model-name">{name}</span>
        {effort && <span className="model-effort">{effort}</span>}
        <svg className="chevron" viewBox="0 0 12 12" aria-hidden>
          <path
            d="M3 4.5 6 7.5 9 4.5"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </button>
      {open && (
        <div className="menu-panel model-panel" role="menu" aria-label="Model">
          {problem && (
            <p className="menu-warning">
              {name} {provider ? `on ${providerTitle(provider, providers)}` : ""} can&apos;t answer right now: {problem}
              . Pick another model below.
            </p>
          )}
          <div className="menu-scroll">
            {ready.map((p) => (
              <div key={p.name} role="group" aria-label={providerTitle(p, providers)} className="menu-group">
                <div className="menu-heading" aria-hidden>
                  {providerTitle(p, providers)}
                </div>
                {item(p, null, "Default model")}
                {p.models.map((m) => item(p, m.id, m.label))}
              </div>
            ))}
            {blocked.length > 0 && (
              <div role="group" aria-label="Not available" className="menu-group">
                <div className="menu-heading" aria-hidden>
                  Not available
                </div>
                {blocked.map((p) => (
                  <div
                    key={p.name}
                    role="menuitem"
                    aria-disabled="true"
                    className="menu-item blocked"
                    data-provider={p.name}
                  >
                    <span className="menu-item-label">{providerTitle(p, providers)}</span>
                    <small>{p.reason}</small>
                  </div>
                ))}
              </div>
            )}
          </div>
          {efforts.length > 0 && (
            <div role="group" aria-label="Thinking" className="menu-group thinking-group">
              <div className="menu-heading" aria-hidden>
                Thinking
              </div>
              <div className="segmented">
                {[null, ...efforts].map((e) => (
                  <button
                    key={e ?? ""}
                    role="menuitemradio"
                    aria-checked={(options.effort ?? null) === e}
                    data-value={e ?? ""}
                    onClick={() => onChange({ effort: e })}
                  >
                    {e ? (EFFORT_LABELS[e] ?? e) : "Default"}
                  </button>
                ))}
              </div>
            </div>
          )}
          {onAccounts && (
            <button
              role="menuitem"
              className="menu-item menu-footer"
              onClick={() => {
                setOpen(false);
                onAccounts();
              }}
            >
              Manage accounts…
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function AccessMenu({
  options,
  recipe,
  onChange,
}: {
  options: ThreadOptions;
  recipe?: Recipe;
  onChange: (update: Partial<ThreadOptions>) => void;
}) {
  const [open, setOpen] = useState(false);
  const box = usePopover(open, setOpen);
  const mode = ACCESS.find((a) => a.id === options.access) ?? ACCESS[1];
  // Files and Shell work in a recipe's project folders: without folders there is nothing to switch.
  const folders = recipe?.workspaces.length ? recipe.workspaces : null;
  const tools = [
    { key: "web" as const, label: "Web", disabled: false, hint: "Search and read web pages" },
    ...(folders
      ? [
          { key: "files" as const, label: "Files", disabled: false, hint: folders.join(", ") },
          { key: "shell" as const, label: "Shell", disabled: false, hint: "Run commands in the project folders" },
        ]
      : []),
  ];
  const active = ["brain", ...tools.filter((t) => options[t.key]).map((t) => t.label.toLowerCase())];
  return (
    <div className="access" ref={box}>
      <button
        className={`control access-button ${options.access}`}
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        title={`${mode.label}: ${active.join(", ")}`}
      >
        {mode.label} · {active.join(", ")}
      </button>
      {open && (
        <div className="access-panel" role="dialog" aria-label="Access">
          <div className="panel-title">Access</div>
          {ACCESS.map((a) => (
            <label key={a.id} className="panel-row">
              <input
                type="radio"
                name="access"
                checked={options.access === a.id}
                onChange={() => onChange({ access: a.id })}
              />
              <span>
                {a.label}
                <small>{a.hint}</small>
              </span>
            </label>
          ))}
          <div className="panel-title">Tools</div>
          <label className="panel-row disabled">
            <input type="checkbox" checked disabled />
            <span>
              Brain<small>Always on: every agent has the full brain</small>
            </span>
          </label>
          {tools.map((t) => (
            <label key={t.key} className={`panel-row ${t.disabled ? "disabled" : ""}`}>
              <input
                type="checkbox"
                checked={options[t.key]}
                disabled={t.disabled}
                onChange={(e) => onChange({ [t.key]: e.target.checked })}
              />
              <span>
                {t.label}
                <small>{t.hint}</small>
              </span>
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

export function ChatControls({
  providers,
  options,
  recipe,
  onChange,
  onAccounts,
}: {
  providers: ProviderInfo[];
  options: ThreadOptions | null;
  recipe?: Recipe;
  onChange: (update: Partial<ThreadOptions>) => void;
  onAccounts?: () => void;
}) {
  if (!options) return null;
  return (
    <div className="controls">
      <ModelMenu providers={providers} options={options} onChange={onChange} onAccounts={onAccounts} />
      <AccessMenu options={options} recipe={recipe} onChange={onChange} />
    </div>
  );
}
