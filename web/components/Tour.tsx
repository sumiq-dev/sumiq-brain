"use client";

// Interactive spotlight guided tour across Chat, Agents & MCP, Settings, 3D Brain Map, and Folders.
// Opens real dialogs and switches views live, tracks target geometry across resizes, measures its own
// height so it never overlaps the highlighted region, and supports ArrowRight/ArrowLeft/Escape.

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

export type TourView =
  "chat" | "modal-mcp" | "modal-agents" | "modal-settings" | "modal-import" | "brain-map" | "brain-folders";

export type TourStep = {
  id: string;
  view: TourView;
  selector?: string; // CSS selector to spotlight; omitted => centered welcome/finish card
  kicker: string;
  title: string;
  body: string;
  bullets?: string[];
  tip?: string;
};

export const TOUR_STEPS: TourStep[] = [
  {
    id: "welcome",
    view: "chat",
    kicker: "Welcome",
    title: "Your portable second brain & MCP hub",
    body: "Everything lives as plain markdown notes inside one folder — readable in any editor, versioned in git, and maintained by AI agents. Let's walk through the key controls in about a minute.",
    tip: "Use Next / Back, arrow keys, or press Esc anytime to exit.",
  },
  {
    id: "composer",
    view: "chat",
    selector: ".composer-box",
    kicker: "Chat & input",
    title: "Ask, attach files, or speak",
    body: "Agents navigate your folder indexes instead of loading the entire vault into context. Drop PDFs, Office docs, or images — or tap the mic for hybrid voice input.",
    tip: "Click any [[note]] chip in an answer to open the note side-by-side.",
  },
  {
    id: "controls",
    view: "chat",
    selector: ".composer-bar .controls",
    kicker: "Models & safety",
    title: "Any provider, clear guardrails",
    body: "Pick Claude, ChatGPT/Codex, Google Antigravity, API keys, or local Ollama per chat. Control permissions (Read only, Ask before changes, Full auto) and toggle Web search.",
  },
  {
    id: "save",
    view: "chat",
    selector: ".topbar",
    kicker: "Memory",
    title: "Turn chats into lasting notes",
    body: "Click Save to brain (or enable auto-save) to redact secrets and have the Librarian distill decisions, facts, and todos into linked notes — with per-note diffs and Undo.",
  },
  {
    id: "accounts",
    view: "chat",
    selector: ".accounts-btn",
    kicker: "Accounts",
    title: "Sign in via official CLIs",
    body: "Connect your own Claude, ChatGPT, Google Antigravity, or GitHub accounts here. Sign-in happens inside the official vendor CLIs — sumiq-brain never stores your credentials.",
  },
  {
    id: "mcp-servers",
    view: "modal-mcp",
    selector: ".modal",
    kicker: "Agents & MCP · Tab 1",
    title: "Two-way MCP: connect IN or OUT",
    body: "Everything MCP lives in one place — clearly separated by direction so you never have to guess.",
    bullets: [
      "Top card (This brain's MCP): copy-paste setup to connect Claude Code, Antigravity, Codex, or any MCP client TO your brain",
      "Below (External tool servers): give sumiq-brain's own chat agents extra tools via Web URL or local command (${ENV_VAR})",
      "Click Test connection to preview discovered tools, and toggle Everywhere to share a server across all chats & projects",
    ],
  },
  {
    id: "agents",
    view: "modal-agents",
    selector: ".modal",
    kicker: "Agents & MCP · Tab 2",
    title: "Custom agent recipes",
    body: "Create reusable specialists (such as Bookkeeper or Researcher) without editing YAML files — every agent gets full access to your brain.",
    bullets: [
      "Set custom instructions, default provider/model, and per-agent conversation auto-save",
      "Grant optional Files, Shell (with command allowlist), Web search, or Bookkeeping ledger (exact Decimal CSV)",
      "Check which saved MCP servers each agent may call, and require approval before risky writes",
    ],
  },
  {
    id: "settings-platform",
    view: "modal-settings",
    selector: ".modal",
    kicker: "Settings · Platform",
    title: "Auto-save, Gardener & local-only privacy",
    body: "Control how your brain saves, cleans itself, and protects sensitive folders across every model.",
    bullets: [
      "Conversations: Ask / Always / Never, min turns, idle timer, and keep_transcript toggle",
      "Gardener & Projects: automatic schedule, duplicate-merge permission, and code-map refresh threshold",
      "Privacy (local_only_paths): glob patterns (e.g. areas/finance/**) blocked from cloud models so they stay strictly on local Ollama",
    ],
  },
  {
    id: "settings-import",
    view: "modal-import",
    selector: ".modal",
    kicker: "Settings · Bulk import",
    title: "Import whole folders with cost estimates",
    body: "Bring existing document archives (PDFs, scanned OCR, Office, audio/video, markdown) into the brain unattended.",
    bullets: [
      "Estimate first: scans recursively, deduplicates by sha256, and shows tokens + USD before spending anything",
      "Resumable checkpoints: survives restarts or provider outages and picks up where it left off",
      "Optional Extract-only mode or USD budget cap per batch",
    ],
  },
  {
    id: "brain-map",
    view: "brain-map",
    selector: ".hud-index",
    kicker: "3D Brain",
    title: "See your vault as a living constellation",
    body: "Each top-level area has its own color cluster. Hover an index folder to focus it, collapse Index ▾ for an unobstructed view, toggle Links / Tree, or run the Gardener.",
  },
  {
    id: "brain-folders",
    view: "brain-folders",
    selector: ".br-tree",
    kicker: "Folders & MCP hub",
    title: "Browse cleanly — or plug in your coding CLIs",
    body: "Use Folders for a structured 3-pane reader (collapsible folder tree, searchable/sortable cards, live backlinks), and connect Claude Code, Codex, or Antigravity directly over MCP (/mcp or brain serve).",
    tip: "Replay this tour anytime from the ? button in the sidebar or Settings.",
  },
];

const PAD = 8;
const CARD_W = 376;

type Rect = { left: number; top: number; width: number; height: number };

function measure(selector?: string): Rect | null {
  if (!selector || typeof document === "undefined") return null;
  const el = document.querySelector(selector);
  if (!el) return null;
  const st = getComputedStyle(el);
  if (st.display === "none" || st.visibility === "hidden" || Number(st.opacity) === 0) return null;
  const r = el.getBoundingClientRect();
  if (r.width < 8 || r.height < 8) return null;
  if (r.right <= 0 || r.left >= window.innerWidth || r.bottom <= 0 || r.top >= window.innerHeight) return null;
  return {
    left: Math.max(4, r.left - PAD),
    top: Math.max(4, r.top - PAD),
    width: Math.min(window.innerWidth - 8, r.width + PAD * 2),
    height: Math.min(window.innerHeight - 8, r.height + PAD * 2),
  };
}

function placeCard(spot: Rect | null, cardH: number): { left: number; top: number; centered: boolean } {
  const vw = typeof window !== "undefined" ? window.innerWidth : 1280;
  const vh = typeof window !== "undefined" ? window.innerHeight : 800;
  const w = Math.min(CARD_W, vw - 24);
  const h = Math.max(200, Math.min(cardH || 280, vh - 32));
  if (!spot || vw < 640) {
    return { left: Math.round((vw - w) / 2), top: Math.round(Math.max(16, (vh - h) / 2)), centered: true };
  }
  const margin = 16;
  const gap = 14;
  // Prefer right, then left, then below, then above — never overlapping the spotlighted rect.
  let left: number;
  let top: number;
  if (spot.left + spot.width + gap + w + margin <= vw) {
    left = spot.left + spot.width + gap;
    top = Math.max(margin, Math.min(vh - h - margin, spot.top));
  } else if (spot.left - gap - w >= margin) {
    left = spot.left - gap - w;
    top = Math.max(margin, Math.min(vh - h - margin, spot.top));
  } else if (spot.top + spot.height + gap + h + margin <= vh) {
    left = Math.max(margin, Math.min(vw - w - margin, spot.left));
    top = spot.top + spot.height + gap;
  } else if (spot.top - gap - h >= margin) {
    left = Math.max(margin, Math.min(vw - w - margin, spot.left));
    top = spot.top - gap - h;
  } else {
    // Fallback for tall/wide targets on smaller screens: dock bottom-right so target stays mostly visible.
    left = Math.max(margin, vw - w - margin);
    top = Math.max(margin, vh - h - margin);
  }
  return { left: Math.round(left), top: Math.round(top), centered: false };
}

export function GuidedTour({
  open,
  onClose,
  onNavigate,
}: {
  open: boolean;
  onClose: () => void;
  onNavigate: (view: TourView) => void;
}) {
  const [index, setIndex] = useState(0);
  const [spot, setSpot] = useState<Rect | null>(null);
  const [cardH, setCardH] = useState(280);
  const cardRef = useRef<HTMLDivElement>(null);

  const step = TOUR_STEPS[index] ?? TOUR_STEPS[0];

  const finish = useCallback(() => {
    try {
      localStorage.setItem("sumiq-tour-done", "1");
    } catch {
      // ignore
    }
    onClose();
  }, [onClose]);

  useEffect(() => {
    if (open) setIndex(0);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    onNavigate(step.view);
  }, [open, step.view, onNavigate]);

  const recalc = useCallback(() => {
    if (!open) return;
    setSpot(measure(step.selector));
    if (cardRef.current) setCardH(cardRef.current.offsetHeight);
  }, [open, step.selector]);

  useLayoutEffect(() => {
    if (!open) return;
    recalc();
    const t1 = setTimeout(recalc, 120);
    const t2 = setTimeout(recalc, 350);
    window.addEventListener("resize", recalc);
    window.addEventListener("scroll", recalc, true);
    return () => {
      clearTimeout(t1);
      clearTimeout(t2);
      window.removeEventListener("resize", recalc);
      window.removeEventListener("scroll", recalc, true);
    };
  }, [open, index, recalc]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        finish();
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        if (index < TOUR_STEPS.length - 1) setIndex((i) => i + 1);
        else finish();
      } else if (e.key === "ArrowLeft" && index > 0) {
        e.preventDefault();
        setIndex((i) => i - 1);
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [open, index, finish]);

  if (!open) return null;

  const pos = placeCard(spot, cardH);
  const last = index === TOUR_STEPS.length - 1;

  return (
    <div className="tour-root" role="dialog" aria-modal="true" aria-label={`Guided tour: ${step.title}`}>
      {spot ? (
        <div
          className="tour-spot"
          style={{ left: spot.left, top: spot.top, width: spot.width, height: spot.height }}
          aria-hidden
        />
      ) : (
        <div className="tour-scrim" aria-hidden />
      )}

      <div
        ref={cardRef}
        className={`tour-card${pos.centered ? " is-centered" : ""}`}
        style={pos.centered ? undefined : { left: pos.left, top: pos.top }}
      >
        <div className="tour-head">
          <span className="tour-kicker">
            {step.kicker} · {index + 1} / {TOUR_STEPS.length}
          </span>
          <button type="button" className="icon-btn" onClick={finish} aria-label="Close tour">
            ×
          </button>
        </div>
        <h3>{step.title}</h3>
        <p className="tour-body">{step.body}</p>
        {step.bullets && step.bullets.length > 0 && (
          <ul className="tour-bullets">
            {step.bullets.map((b) => (
              <li key={b}>{b}</li>
            ))}
          </ul>
        )}
        {step.tip && <p className="tour-tip">{step.tip}</p>}
        <div className="tour-dots" aria-hidden>
          {TOUR_STEPS.map((s, i) => (
            <button
              key={s.id}
              type="button"
              tabIndex={-1}
              className={i === index ? "is-active" : i < index ? "is-done" : ""}
              onClick={() => setIndex(i)}
            />
          ))}
        </div>
        <div className="tour-foot">
          <button type="button" className="btn-text" onClick={finish}>
            Skip
          </button>
          <div className="tour-actions">
            {index > 0 && (
              <button type="button" className="btn small" onClick={() => setIndex((i) => i - 1)}>
                Back
              </button>
            )}
            <button
              type="button"
              className="btn small primary"
              onClick={() => (last ? finish() : setIndex((i) => i + 1))}
            >
              {last ? "Done" : "Next →"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
