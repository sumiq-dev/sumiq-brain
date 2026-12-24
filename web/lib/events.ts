import type { Item, RunEvent } from "./api";

/** The conversation after one more event of a running answer. */
export function applyEvent(items: Item[], e: RunEvent): Item[] {
  const next = items.slice();
  const last = next[next.length - 1];
  switch (e.type) {
    case "run_started":
      if (e.text || e.attachments?.length) {
        next.push({ kind: "user", text: e.text, ...(e.attachments?.length ? { attachments: e.attachments } : {}) });
      }
      return next;
    case "text":
      if (last?.kind === "assistant") next[next.length - 1] = { ...last, text: (last.text || "") + (e.delta || "") };
      else next.push({ kind: "assistant", text: e.delta || "" });
      return next;
    case "tool_call":
    case "tool_result":
    case "error":
    case "notice":
      next.push({ ...e, kind: e.type } as Item);
      return next;
    case "tool_output":
      if (!e.id || !e.delta) return items;
      return next.map((i) => {
        if (i.kind !== "tool_call" || i.id !== e.id) return i;
        const combined = (i.live_output || "") + e.delta;
        return { ...i, live_output: combined.length > 24000 ? "…\n" + combined.slice(-24000) : combined };
      });
    case "approval_request":
      next.push({
        kind: "approval",
        approval_id: e.approval_id,
        tool: e.tool,
        reason: e.reason,
        args: e.args,
        ...(e.suggestion ? { suggestion: e.suggestion } : {}),
      });
      return next;
    case "approval_resolved":
      return next.map((i) =>
        i.kind === "approval" && i.approval_id === e.approval_id
          ? { ...i, resolved: true, approved: e.approved, ...(e.remember ? { remember: true } : {}) }
          : i,
      );
    case "done":
      if (e.usage && (Object.keys(e.usage).length || e.model)) {
        next.push({ kind: "usage", status: e.status, model: e.model, ...e.usage });
      }
      return next;
    default:
      return items;
  }
}
