import type { SessionEvent } from "../types";

export interface FileChange {
  path: string;
  adds: number;
  dels: number;
}

export interface Turn {
  key: string;
  user: SessionEvent | null;
  /** Steps behind the fold: tool calls and what the agent said on the way. */
  folded: SessionEvent[];
  /** Always on screen: the latest message and what followed it, plus errors, approvals and notes. */
  shown: SessionEvent[];
  tools: number;
  messages: number;
  files: FileChange[];
  live: boolean;
  start: number;
  end: number;
}

const FOLDS = new Set(["tool", "assistant"]);
const said = (e: SessionEvent) => e.kind === "assistant" || e.kind === "result";

/** One turn per human message. Only the last can be live. */
export function turns(events: SessionEvent[], live: boolean): Turn[] {
  const calls = new Set(events.filter((e) => e.kind === "tool").map((e) => e.data?.tool_id));
  const groups: { user: SessionEvent | null; rest: SessionEvent[] }[] = [];
  for (const e of events) {
    if (e.data?.meta || e.kind === "status") continue;
    // its row already says it failed
    if (e.kind === "tool_result" && e.data?.tool_id && calls.has(e.data.tool_id)) continue;
    if (e.kind === "user") groups.push({ user: e, rest: [] });
    else {
      if (!groups.length) groups.push({ user: null, rest: [] });
      groups[groups.length - 1]!.rest.push(e);
    }
  }
  return groups.map(({ user, rest }, i) => {
    // A run's result repeats its last message.
    const steps = rest.filter((e, j) => !(e.kind === "assistant" && rest.slice(j + 1).some((r) => r.kind === "result" && r.text === e.text)));
    const last = steps.findLastIndex(said);
    const isLive = live && i === groups.length - 1;
    // Finished: everything but the answer folds. Live: what came before the latest message does.
    const folds = (e: SessionEvent, j: number) => FOLDS.has(e.kind) && j !== last && (isLive ? j < last : last >= 0);
    const folded = steps.filter(folds);
    const files = new Map<string, FileChange>();
    for (const { kind, data } of steps) {
      if (kind !== "tool" || typeof data.file !== "string" || data.state !== "ok") continue;
      const f = files.get(data.file) ?? { path: data.file, adds: 0, dels: 0 };
      files.set(data.file, { ...f, adds: f.adds + Number(data.adds ?? 0), dels: f.dels + Number(data.dels ?? 0) });
    }
    return {
      key: user?.id ?? steps[0]?.id ?? "start",
      user,
      folded,
      shown: steps.filter((e, j) => !folds(e, j)),
      tools: folded.filter((e) => e.kind === "tool").length,
      messages: folded.filter((e) => e.kind === "assistant").length,
      files: [...files.values()],
      live: isLive,
      start: user?.ts ?? steps[0]?.ts ?? 0,
      end: steps[steps.length - 1]?.ts ?? user?.ts ?? 0,
    };
  });
}

export function foldLabel(tools: number, messages: number): string {
  const n = (c: number, w: string) => (c ? [`${c} ${w}${c === 1 ? "" : "s"}`] : []);
  return [...n(tools, "tool call"), ...n(messages, "message")].join(", ");
}

export function duration(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}
