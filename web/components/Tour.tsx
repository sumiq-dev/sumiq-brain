"use client";

// Interactive spotlight guided tour across Chat, 3D Brain Map, and Folders workspace.
// Automatically switches views, tracks the highlighted target across resizes, keeps the card inside
// the viewport, and supports keyboard navigation (ArrowRight/ArrowLeft/Escape).

import { useCallback, useEffect, useLayoutEffect, useState } from "react";

export type TourStep = {
  id: string;
  view: "chat" | "brain-map" | "brain-folders";
  selector?: string; // CSS selector to spotlight; omitted => centered welcome/finish card
  kicker: string;
  title: string;
  body: string;
  tip?: string;
};

export const TOUR_STEPS: TourStep[] = [
  {
    id: "welcome",
    view: "chat",
    kicker: "Welcome",
    title: "Your portable second brain & MCP hub",
    body: "Everything lives as plain markdown notes inside one folder — readable in Obsidian, versioned in git, and kept tidy by AI agents. Let's take a quick 1-minute look around.",
    tip: "Use Next / Back, arrow keys, or press Esc anytime to exit.",
  },
  {
    id: "composer",
    view: "chat",
    selector: ".composer-box",
    kicker: "Chat & input",
    title: "Ask, attach files, or speak",
    body: "Chat with agents that navigate your folder indexes instead of stuffing the whole vault into context. Drop PDFs, Office docs, or images — or tap the mic for hybrid voice input.",
    tip: "Click any [[note]] chip in an answer to open the note side-by-side.",
  },
  {
    id: "controls",
    view: "chat",
    selector: ".composer-bar .controls",
    kicker: "Models & safety",
    title: "Any provider, clear guardrails",
    body: "Switch between Claude, ChatGPT/Codex, Google Antigravity, API keys, or local Ollama per chat. Set access to Read only, Ask before changes, or Full auto, and toggle Web search.",
  },
  {
    id: "save",
    view: "chat",
    selector: ".topbar",
    kicker: "Memory",
    title: "Turn chats into lasting notes",
    body: "Click Save to brain (or turn on auto-save in Settings) to redact secrets and have the Librarian distill decisions, facts, and todos into linked notes — with per-note diffs and Undo.",
  },
  {
    id: "tools",
    view: "chat",
    selector: ".sidebar-foot",
    kicker: "Setup & privacy",
    title: "Accounts, external MCPs & local-only privacy",
    body: "Sign in to subscriptions or GitHub under Accounts. Add external MCP servers once in Agents & MCP, and configure local-only privacy paths or bulk folder imports in Settings.",
  },
  {
    id: "brain-map",
    view: "brain-map",
    selector: ".hud-index",
    kicker: "3D Brain",
    title: "See your vault as a living constellation",
    body: "Each top-level area has its own color cluster. Hover an index folder to focus it, click any node to inspect its links, toggle Links / Tree, or run the Gardener to keep indexes clean.",
  },
  {
    id: "brain-folders",
    view: "brain-folders",
    selector: ".br-tree",
    kicker: "Organized browsing",
    title: "Browse cleanly in 3-pane Folders mode",
    body: "Switch to Folders anytime for a structured view: collapsible folder tree on the left, searchable and sortable note cards in the middle, and a live reader with backlinks on the right.",
  },
  {
    id: "finish",
    view: "chat",
    kicker: "Ready",
    title: "Plug into your coding tools & start building",
    body: "Connect Claude Code, Codex, or Antigravity directly over MCP (/mcp or brain serve), drop documents into inbox/, or attach local code repos under Projects.",
    tip: "You can replay this tour anytime from the ? button in the sidebar or Settings.",
  },
];

const PAD = 8;
const CARD_W = 360;
const CARD_EST_H = 250;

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

function placeCard(spot: Rect | null): { left: number; top: number; centered: boolean } {
  const vw = typeof window !== "undefined" ? window.innerWidth : 1280;
  const vh = typeof window !== "undefined" ? window.innerHeight : 800;
  const w = Math.min(CARD_W, vw - 24);
  if (!spot || vw < 640) {
    return { left: Math.round((vw - w) / 2), top: Math.round(Math.max(24, (vh - CARD_EST_H) / 2)), centered: true };
  }
  const margin = 16;
  const gap = 14;
  // Try right, then below, then above, then left; clamp cleanly inside the viewport.
  let left = spot.left + spot.width + gap;
  let top = spot.top;
  if (left + w + margin > vw) {
    // Try below
    if (spot.top + spot.height + gap + CARD_EST_H + margin <= vh) {
      left = spot.left;
      top = spot.top + spot.height + gap;
    } else if (spot.top - gap - CARD_EST_H >= margin) {
      // Try above
      left = spot.left;
      top = spot.top - gap - CARD_EST_H;
    } else if (spot.left - gap - w >= margin) {
      // Try left
      left = spot.left - gap - w;
      top = spot.top;
    } else {
      return { left: Math.round((vw - w) / 2), top: Math.round(Math.max(24, (vh - CARD_EST_H) / 2)), centered: true };
    }
  }
  left = Math.max(margin, Math.min(vw - w - margin, left));
  top = Math.max(margin, Math.min(vh - CARD_EST_H - margin, top));
  return { left: Math.round(left), top: Math.round(top), centered: false };
}

export function GuidedTour({
  open,
  onClose,
  onNavigate,
}: {
  open: boolean;
  onClose: () => void;
  onNavigate: (view: TourStep["view"]) => void;
}) {
  const [index, setIndex] = useState(0);
  const [spot, setSpot] = useState<Rect | null>(null);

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
  }, [open, step.selector]);

  useLayoutEffect(() => {
    if (!open) return;
    recalc();
    // Re-measure shortly after view switches so new DOM/panels have settled.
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
  }, [open, recalc]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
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

  const pos = placeCard(spot);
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
