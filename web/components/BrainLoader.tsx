"use client";

import { useEffect, useRef, useState } from "react";

const MIN_MS = 1100; // the gauge never jumps: it takes at least this long ...
const MAX_MS = 2000; // ... and never stalls: without news it is nearly full by now
const OPEN_MS = 1100;
const SEEN = "ai-brain-entered";

/**
 * The way into the brain: a framed black screen with a gauge and a large counter, which opens once
 * the brain is read. Shown once per browser session, and not at all when motion is to be reduced.
 */
export function BrainLoader({ ready, onDone }: { ready: boolean; onDone: () => void }) {
  const [p, setP] = useState(0);
  const [open, setOpen] = useState(false);
  const isReady = useRef(ready);
  isReady.current = ready;
  const done = useRef(onDone);
  done.current = onDone;

  useEffect(() => {
    let skip = matchMedia("(prefers-reduced-motion: reduce)").matches;
    try {
      skip ||= sessionStorage.getItem(SEEN) === "1";
    } catch {
      /* private mode: show it */
    }
    if (skip) {
      done.current();
      return;
    }
    const start = performance.now();
    let frame = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = (now: number) => {
      const t = now - start;
      // Runs to 90% on its own, and finishes when the brain is there and the minimum time is up.
      const cap = isReady.current && t >= MIN_MS ? 1 : 0.9;
      const value = Math.min(cap, t / (isReady.current ? MIN_MS : MAX_MS));
      setP(value);
      if (value >= 1) {
        setOpen(true);
        try {
          sessionStorage.setItem(SEEN, "1");
        } catch {
          /* nothing to remember it in */
        }
        timer = setTimeout(() => done.current(), OPEN_MS);
        return;
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(timer);
    };
  }, []);

  const percent = Math.round(p * 100);
  return (
    <div className={`loader${open ? " open" : ""}`} role="status" aria-label={`Reading the brain: ${percent} percent`}>
      <div className="loader-frame" aria-hidden>
        <i data-rule="top" />
        <i data-rule="bottom" />
        <i data-rule="left" />
        <i data-rule="right" />
        <b data-corner="tl" />
        <b data-corner="tr" />
        <b data-corner="bl" />
        <b data-corner="br" />
      </div>
      <div className="loader-centre" aria-hidden>
        <div className="loader-bar" style={{ ["--p" as string]: p }} />
        <div className="loader-prompt">{open ? "Entering the brain" : "Reading the brain"}</div>
      </div>
      <div className="loader-counter" aria-hidden>
        {String(percent).padStart(2, "0")}
      </div>
      <div className="loader-side" aria-hidden>
        Session {`0x${(0x7f3a + percent).toString(16).toUpperCase()}`}
      </div>
    </div>
  );
}
