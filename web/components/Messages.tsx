"use client";

import { useState } from "react";
import type { Item, Source } from "@/lib/api";
import { argSummary, tokens } from "@/lib/format";
import { hostOf, sourcesByAnswer } from "@/lib/sources";
import { AttachedFiles } from "./Attachments";
import { Markdown } from "./Notes";

const TOOL_LABELS: Record<string, string> = {
  read_index: "Read index",
  read_note: "Read note",
  read_source: "Read source",
  follow_links: "Follow links",
  search: "Search brain",
  write_note: "Write note",
  edit_note: "Edit note",
  create_folder: "Create folder",
  link: "Link notes",
  move_note: "Move note",
  mark_outdated: "Mark outdated",
  conventions: "Read conventions",
  fs_list: "List files",
  fs_read: "Read file",
  fs_search: "Search files",
  fs_write: "Write file",
  fs_edit: "Edit file",
  run_command: "Run command",
  ledger_record: "Record ledger entry",
  ledger_query: "Query ledger",
  ledger_delete: "Delete ledger entry",
  read_attachment: "Read attachment",
  save_conversation: "Save conversation",
  web_fetch: "Fetch page",
  web_search: "Search web",
  WebSearch: "Search web",
  WebFetch: "Fetch page",
  search_web: "Search web",
};

export function ToolCard({ call, result, running }: { call: Item; result?: Item; running: boolean }) {
  const [open, setOpen] = useState(false);
  const label = TOOL_LABELS[call.name || ""] || call.name;
  const state = result ? (result.is_error ? "error" : "ok") : running ? "running" : "unknown";
  const output = result?.output ?? call.live_output;
  const streaming = state === "running" && !!call.live_output;
  return (
    <div className={`tool-card ${state}`}>
      <button className="tool-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="tool-dot" aria-hidden />
        <span className="tool-name">{label}</span>
        <span className="tool-arg">{argSummary(call.args)}</span>
        <span className="tool-toggle">{open ? "▾" : "▸"}</span>
      </button>
      {!open && streaming && (
        <div className="tool-body tool-live">
          <pre className="tool-pre output">{call.live_output}</pre>
        </div>
      )}
      {open && (
        <div className="tool-body">
          {call.args && Object.keys(call.args).length > 0 && (
            <pre className="tool-pre">{JSON.stringify(call.args, null, 2)}</pre>
          )}
          {output && <pre className="tool-pre output">{output}</pre>}
        </div>
      )}
    </div>
  );
}

export function ApprovalCard({
  item,
  onDecide,
}: {
  item: Item;
  onDecide: (approved: boolean, remember?: boolean) => void;
}) {
  const [busy, setBusy] = useState(false);
  const decide = (approved: boolean, remember = false) => {
    setBusy(true);
    onDecide(approved, remember);
  };
  return (
    <div className={`approval ${item.resolved ? (item.approved ? "approved" : "denied") : "pending"}`}>
      <div className="approval-title">
        {item.resolved
          ? item.approved
            ? item.remember
              ? "Approved (remembered)"
              : "Approved"
            : "Denied"
          : "Approval needed"}{" "}
        · {TOOL_LABELS[item.tool || ""] || item.tool}
      </div>
      <pre className="approval-reason">{item.reason}</pre>
      {!item.resolved && (
        <div className="approval-actions">
          <button className="btn primary" disabled={busy} onClick={() => decide(true, false)}>
            Approve
          </button>
          {item.suggestion && (
            <button className="btn" disabled={busy} onClick={() => decide(true, true)}>
              {item.suggestion.label}
            </button>
          )}
          <button className="btn" disabled={busy} onClick={() => decide(false, false)}>
            Deny
          </button>
        </div>
      )}
    </div>
  );
}

/** The web pages an answer drew on, as links under it. */
export function Sources({ sources }: { sources: Source[] }) {
  return (
    <nav className="sources" aria-label="Sources">
      <span className="sources-label">Sources</span>
      <ol>
        {sources.map((s) => (
          <li key={s.url}>
            <a className="source" href={s.url} target="_blank" rel="noopener noreferrer" title={s.url}>
              <span className="source-host">{hostOf(s.url)}</span>
              {s.title && <span className="source-title">{s.title}</span>}
            </a>
          </li>
        ))}
      </ol>
    </nav>
  );
}

export function UsageLine({ item }: { item: Item }) {
  const input = (item.input_tokens || 0) + (item.cache_read_tokens || 0) + (item.cache_write_tokens || 0);
  return (
    <div className="usage">
      {item.model || "model"} · {tokens(input)} in / {tokens(item.output_tokens)} out
      {item.cost_usd !== undefined && ` · $${item.cost_usd.toFixed(3)} list price`}
      {item.status && item.status !== "done" && ` · ${item.status}`}
    </div>
  );
}

export function Conversation({
  items,
  running,
  onDecide,
}: {
  items: Item[];
  running: boolean;
  onDecide: (approvalId: string, approved: boolean, remember?: boolean) => void;
}) {
  const results = new Map(items.filter((i) => i.kind === "tool_result" && i.id).map((i) => [i.id, i]));
  const sources = sourcesByAnswer(items, running);
  return (
    <>
      {items.map((item, n) => {
        switch (item.kind) {
          case "user":
            return (
              <div key={n} className="msg user">
                {!!item.attachments?.length && <AttachedFiles files={item.attachments} />}
                {item.text && <div className="bubble">{item.text}</div>}
              </div>
            );
          case "assistant":
            return (
              <div key={n} className="msg assistant">
                <Markdown text={item.text || ""} />
                {sources.has(n) && <Sources sources={sources.get(n)!} />}
              </div>
            );
          case "tool_call":
            return <ToolCard key={n} call={item} result={results.get(item.id)} running={running} />;
          case "approval":
            return <ApprovalCard key={n} item={item} onDecide={(ok, rem) => onDecide(item.approval_id!, ok, rem)} />;
          case "error":
            return (
              <div key={n} className="error-box">
                {item.message}
              </div>
            );
          case "usage":
            return <UsageLine key={n} item={item} />;
          case "notice":
            return (
              <div key={n} className="notice">
                {item.text}
              </div>
            );
          default:
            return null;
        }
      })}
    </>
  );
}
