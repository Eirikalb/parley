import { Plus, Radar } from "lucide-react";
import { useMemo, useState } from "react";
import { ago, firstLine } from "../lib/format";
import { sortSessions, useStore } from "../lib/store";
import type { Session } from "../types";
import { NewSession } from "./NewSession";
import { Empty, shownStatus, SourceIcon, StatusDot, Verified } from "./ui";

const GROUPS: { key: string; label: string; match: (s: Session) => boolean }[] = [
  { key: "needs", label: "Needs you", match: (s) => s.status === "waiting" || s.status === "error" || s.status === "stalled" || s.attention >= 0.6 },
  { key: "working", label: "Working", match: (s) => s.status === "working" },
  { key: "rest", label: "Idle and done", match: () => true },
];

export function SessionRail() {
  const sessions = useStore((s) => s.sessions);
  const focusId = useStore((s) => s.focusId);
  const focus = useStore((s) => s.focus);
  const isHost = useStore((s) => s.config?.is_host);
  const [creating, setCreating] = useState(false);

  const groups = useMemo(() => {
    const seen = new Set<string>();
    const all = sortSessions(Object.values(sessions));
    return GROUPS.map((g) => {
      const items = all.filter((s) => !seen.has(s.id) && g.match(s));
      items.forEach((s) => seen.add(s.id));
      return { ...g, items };
    }).filter((g) => g.items.length);
  }, [sessions]);

  return (
    <aside className="rail">
      <div className="rail-head">
        <span className="rail-title">Sessions</span>
        {isHost && (
          <button className="btn btn-ghost btn-sm" onClick={() => setCreating(true)} title="Start a new Claude Code session">
            <Plus size={14} /> New
          </button>
        )}
      </div>
      <div className="rail-scroll">
        {groups.length === 0 && (
          <Empty icon={<Radar size={22} />} title="Looking for sessions">
            Parley reads your Claude Code transcripts from <code>~/.claude/projects</code>. Start one in a terminal, or press New.
          </Empty>
        )}
        {groups.map((g) => (
          <section key={g.key} className="rail-group">
            <div className="rail-group-label">
              {g.label} <span className="count">{g.items.length}</span>
            </div>
            {g.items.map((s) => (
              <SessionCard key={s.id} s={s} active={s.id === focusId} onClick={() => focus(s.id)} />
            ))}
          </section>
        ))}
      </div>
      {creating && <NewSession onClose={() => setCreating(false)} />}
    </aside>
  );
}

function SessionCard({ s, active, onClick }: { s: Session; active: boolean; onClick: () => void }) {
  const line = s.pending_approval
    ? `Wants to run ${s.pending_approval.summary}`
    : s.status === "working"
      ? s.status_reason || s.last_tool
      : firstLine(s.last_assistant || s.status_reason, 110);
  return (
    <button className={`card status-${shownStatus(s)}${active ? " active" : ""}`} onClick={onClick} data-id={s.id}>
      <div className="card-top">
        <StatusDot status={shownStatus(s)} />
        <span className="card-title">{s.title}</span>
        <span className="card-ago">{ago(s.last_activity)}</span>
      </div>
      <div className="card-meta">
        <SourceIcon source={s.source} />
        {s.repo && <span className="mono">{s.repo}</span>}
        {s.branch && <span className="mono dim">{s.branch}</span>}
        <Verified s={s} />
      </div>
      {line && <div className={`card-line${s.pending_approval ? " needs" : ""}`}>{line}</div>}
    </button>
  );
}
