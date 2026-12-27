"use client";

import { useCallback, useEffect, useState } from "react";
import { api, BulkBatchesState, BulkPlanResult, PlatformSettings, Unauthorized } from "@/lib/api";

export function SettingsDialog({
  forcedTab,
  onClose,
  onFail,
  onTour,
}: {
  forcedTab?: "settings" | "import" | null;
  onClose: () => void;
  onFail: (e: unknown) => void;
  onTour?: () => void;
}) {
  const [tab, setTab] = useState<"settings" | "import">(forcedTab || "settings");
  const [settings, setSettings] = useState<PlatformSettings | null>(null);

  useEffect(() => {
    if (forcedTab) setTab(forcedTab);
  }, [forcedTab]);
  const [privacyText, setPrivacyText] = useState("");
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [bulk, setBulk] = useState<BulkBatchesState | null>(null);
  const [sourceDir, setSourceDir] = useState("");
  const [plan, setPlan] = useState<BulkPlanResult | null>(null);
  const [bulkBusy, setBulkBusy] = useState(false);

  const [error, setError] = useState<string | null>(null);

  const fail = useCallback(
    (e: unknown) => (e instanceof Unauthorized ? onFail(e) : setError(e instanceof Error ? e.message : String(e))),
    [onFail],
  );

  const loadSettings = useCallback(() => {
    api
      .settings()
      .then((s) => {
        setSettings(s);
        setPrivacyText(s.privacy.local_only_paths.join("\n"));
      })
      .catch(fail);
  }, [fail]);

  const loadBulk = useCallback(() => {
    api.bulkBatches().then(setBulk).catch(fail);
  }, [fail]);

  useEffect(() => {
    loadSettings();
    loadBulk();
  }, [loadSettings, loadBulk]);

  const runningBatch = bulk?.running || null;
  useEffect(() => {
    if (!runningBatch) return;
    const id = setInterval(loadBulk, 2000);
    return () => clearInterval(id);
  }, [runningBatch, loadBulk]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      onClose();
    };
    document.addEventListener("keydown", key, true);
    return () => document.removeEventListener("keydown", key, true);
  }, [onClose]);

  const saveSettings = async () => {
    if (!settings) return;
    setSaving(true);
    setError(null);
    setSavedMsg(null);
    try {
      const local_only_paths = privacyText
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean);
      const next = await api.updateSettings({
        ...settings,
        privacy: { local_only_paths },
      });
      setSettings(next);
      setPrivacyText(next.privacy.local_only_paths.join("\n"));
      setSavedMsg("Settings saved.");
    } catch (e) {
      fail(e);
    } finally {
      setSaving(false);
    }
  };

  const estimateImport = async () => {
    const src = sourceDir.trim();
    if (!src) return;
    setBulkBusy(true);
    setError(null);
    setPlan(null);
    try {
      const res = await api.bulkPlan(src);
      setPlan(res);
      loadBulk();
    } catch (e) {
      fail(e);
    } finally {
      setBulkBusy(false);
    }
  };

  const startBatch = async (batchId: string, extractOnly = false) => {
    setBulkBusy(true);
    setError(null);
    try {
      await api.bulkRun({ batch_id: batchId, extract_only: extractOnly });
      loadBulk();
    } catch (e) {
      fail(e);
    } finally {
      setBulkBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal settings-modal" role="dialog" aria-label="Settings">
        <div className="modal-head">
          <h2>Settings</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>

        <div className="settings-tabs" role="tablist" aria-label="Settings sections">
          <button
            role="tab"
            aria-selected={tab === "settings"}
            className={`btn small${tab === "settings" ? " primary" : ""}`}
            onClick={() => setTab("settings")}
          >
            Platform
          </button>
          <button
            role="tab"
            aria-selected={tab === "import"}
            className={`btn small${tab === "import" ? " primary" : ""}`}
            onClick={() => setTab("import")}
          >
            Bulk import
          </button>
        </div>

        {error && (
          <p className="err" role="alert">
            {error}
          </p>
        )}

        {tab === "settings" && settings && (
          <div className="settings-form">
            <section className="settings-group">
              <h3>Conversations</h3>
              <label className="settings-row">
                <span>Auto-save mode</span>
                <select
                  value={settings.conversations.save}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      conversations: {
                        ...settings.conversations,
                        save: e.target.value as PlatformSettings["conversations"]["save"],
                      },
                    })
                  }
                >
                  <option value="ask">Ask when leaving</option>
                  <option value="always">Always save automatically</option>
                  <option value="never">Never (manual button only)</option>
                </select>
              </label>
              <label className="settings-row">
                <span>Minimum turns before offering save</span>
                <input
                  type="number"
                  min={1}
                  value={settings.conversations.min_turns}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      conversations: { ...settings.conversations, min_turns: Math.max(1, Number(e.target.value) || 1) },
                    })
                  }
                />
              </label>
              <label className="settings-row">
                <span>Quiet idle minutes (for Always mode)</span>
                <input
                  type="number"
                  min={0}
                  step={1}
                  value={settings.conversations.idle_minutes}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      conversations: {
                        ...settings.conversations,
                        idle_minutes: Math.max(0, Number(e.target.value) || 0),
                      },
                    })
                  }
                />
              </label>
              <label className="settings-check">
                <input
                  type="checkbox"
                  checked={settings.conversations.keep_transcript}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      conversations: { ...settings.conversations, keep_transcript: e.target.checked },
                    })
                  }
                />
                <span>Keep full transcript.md after the librarian distills notes</span>
              </label>
            </section>

            <section className="settings-group">
              <h3>Gardener &amp; Projects</h3>
              <label className="settings-row">
                <span>Gardener interval (hours, 0 = manual only)</span>
                <input
                  type="number"
                  min={0}
                  step={1}
                  value={settings.gardener.every_hours}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      gardener: { ...settings.gardener, every_hours: Math.max(0, Number(e.target.value) || 0) },
                    })
                  }
                />
              </label>
              <label className="settings-check">
                <input
                  type="checkbox"
                  checked={settings.gardener.allow_merges}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      gardener: { ...settings.gardener, allow_merges: e.target.checked },
                    })
                  }
                />
                <span>Allow gardener to merge duplicates, consolidate tiny folders, and mark outdated notes</span>
              </label>
              <label className="settings-row">
                <span>Auto-refresh project code map after N commits (0 = off)</span>
                <input
                  type="number"
                  min={0}
                  step={1}
                  value={settings.projects.auto_refresh_commits}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      projects: { auto_refresh_commits: Math.max(0, Number(e.target.value) || 0) },
                    })
                  }
                />
              </label>
            </section>

            <section className="settings-group">
              <h3>Privacy (local-only paths)</h3>
              <p className="muted">
                Vault path globs (one per line) that cloud models may never read, search, or write (e.g.{" "}
                <code>areas/finance/**</code>).
              </p>
              <textarea
                rows={3}
                className="settings-textarea"
                aria-label="Local-only vault paths"
                value={privacyText}
                onChange={(e) => setPrivacyText(e.target.value)}
                placeholder={"areas/finance/**\nareas/health/**"}
              />
            </section>

            <div className="settings-actions">
              <button className="btn primary" onClick={saveSettings} disabled={saving}>
                {saving ? "Saving…" : "Save settings"}
              </button>
              {onTour && (
                <button type="button" className="btn" onClick={onTour}>
                  Start guided tour
                </button>
              )}
              {savedMsg && <span className="muted">{savedMsg}</span>}
            </div>
          </div>
        )}

        {tab === "import" && (
          <div className="settings-form">
            <p className="muted">
              Scan a folder inside your workspaces or inbox, deduplicate by hash, estimate tokens/cost, and run
              resumable ingestion in the background.
            </p>
            {bulk && bulk.roots.length > 0 && (
              <p className="muted">
                Allowed roots:{" "}
                {bulk.roots.map((r) => (
                  <code key={r} style={{ marginRight: 6 }}>
                    {r}
                  </code>
                ))}
              </p>
            )}
            <div className="repo-commit">
              <input
                type="text"
                className="repo-commit-input"
                aria-label="Folder to import"
                placeholder="/workspaces/docs or inbox"
                value={sourceDir}
                onChange={(e) => setSourceDir(e.target.value)}
              />
              <button className="btn small primary" onClick={estimateImport} disabled={bulkBusy || !sourceDir.trim()}>
                {bulkBusy ? "Scanning…" : "Estimate"}
              </button>
            </div>

            {plan && (
              <div className="settings-group">
                <h3>Estimate ({plan.id})</h3>
                <p className="muted">
                  {plan.estimate.total_files} files ({plan.estimate.to_import} to import, {plan.estimate.duplicates}{" "}
                  duplicates) · ~{((plan.estimate.input_tokens + plan.estimate.output_tokens) / 1_000_000).toFixed(2)}M
                  tokens · ~${plan.estimate.cost_usd.toFixed(2)} with {plan.model}
                </p>
                <div className="settings-actions">
                  <button
                    className="btn small primary"
                    disabled={bulkBusy || Boolean(runningBatch)}
                    onClick={() => startBatch(plan.id, false)}
                  >
                    Start import
                  </button>
                  <button
                    className="btn small"
                    disabled={bulkBusy || Boolean(runningBatch)}
                    onClick={() => startBatch(plan.id, true)}
                  >
                    Extract only (no LLM)
                  </button>
                </div>
              </div>
            )}

            {bulk?.error && (
              <p className="err" role="alert">
                Last bulk run error: {bulk.error}
              </p>
            )}

            <section className="settings-group">
              <h3>Batches</h3>
              {!bulk || bulk.batches.length === 0 ? (
                <p className="muted">No bulk import batches yet.</p>
              ) : (
                <ul className="gardener-earlier">
                  {bulk.batches.slice(0, 10).map((b) => {
                    const pending = (b.counts.pending || 0) + (b.counts.added || 0) + (b.counts.queued || 0);
                    const isRunning = runningBatch === b.id;
                    const summary = Object.entries(b.counts)
                      .map(([k, v]) => `${k}=${v}`)
                      .join(", ");
                    return (
                      <li key={b.id} className="bulk-batch-row">
                        <div>
                          <strong>{b.id}</strong> · {b.total} files ({summary})
                          <div className="muted">{b.source_dir}</div>
                        </div>
                        {isRunning ? (
                          <span className="muted">Running…</span>
                        ) : pending > 0 ? (
                          <button
                            className="btn small"
                            disabled={bulkBusy || Boolean(runningBatch)}
                            onClick={() => startBatch(b.id, false)}
                          >
                            Resume
                          </button>
                        ) : (
                          <span className="muted">Done</span>
                        )}
                      </li>
                    );
                  })}
                </ul>
              )}
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
