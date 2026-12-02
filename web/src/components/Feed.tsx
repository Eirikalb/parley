import { Bell, Brain, NotebookPen } from "lucide-react";
import { useState } from "react";
import { ago, codeMarks } from "../lib/format";
import { md } from "../lib/markdown";
import { useStore } from "../lib/store";
import type { Decision } from "../types";
import { Empty } from "./ui";

type Tab = "decisions" | "updates" | "recaps";

const KIND: Record<Decision["kind"], string> = {
  triage: "Triage",
  interrupt: "Interrupt?",
  instruction: "Instruction check",
  endpoint: "Endpoint",
};

export function Feed() {
  const [tab, setTab] = useState<Tab>("decisions");
  const decisions = useStore((s) => s.decisions);
  const updates = useStore((s) => s.announcements);
  const recaps = useStore((s) => s.recaps);
  const hasJev = useStore((s) => s.config?.has_jev);
  const focus = useStore((s) => s.focus);

  return (
    <aside className="feed">
      <div className="feed-tabs">
        <button className={tab === "decisions" ? "on" : ""} onClick={() => setTab("decisions")}>
          <Brain size={14} /> Decisions
        </button>
        <button className={tab === "updates" ? "on" : ""} onClick={() => setTab("updates")}>
          <Bell size={14} /> Updates {updates.length > 0 && <span className="count">{updates.length}</span>}
        </button>
        <button className={tab === "recaps" ? "on" : ""} onClick={() => setTab("recaps")}>
          <NotebookPen size={14} /> Recaps
        </button>
      </div>
      <div className="feed-scroll">
        {tab === "decisions" &&
          (decisions.length ? (
            [...decisions].reverse().map((d) => <DecisionCard key={d.id} d={d} onClick={() => d.session_id && focus(d.session_id)} />)
          ) : (
            <Empty icon={<Brain size={22} />} title="No decisions yet">
              Every judgment Parley makes shows up here with its probabilities: what a session needs, whether to interrupt you,
              whether an instruction is safe to forward.
              {!hasJev && <p className="dim">Running on heuristics. Add a Jev key for calibrated judgments.</p>}
            </Empty>
          ))}
        {tab === "updates" &&
          (updates.length ? (
            [...updates].reverse().map((a, i) => (
              <button key={i} className={`update update-${a.category}`} onClick={() => focus(a.session_id)}>
                <div className="update-top">
                  <span className="update-cat">{a.category}</span>
                  <span className="dim">{ago(a.at)}</span>
                </div>
                <div className="md" dangerouslySetInnerHTML={{ __html: md(codeMarks(a.summary)) }} />
              </button>
            ))
          ) : (
            <Empty icon={<Bell size={22} />} title="Quiet">
              When a session finishes, gets stuck or needs an approval, the update lands here and Parley says it at the next pause.
            </Empty>
          ))}
        {tab === "recaps" &&
          (recaps.length ? (
            [...recaps].reverse().map((r) => (
              <div key={r.id} className="recap">
                <div className="dim">{new Date(r.ts).toLocaleString()}</div>
                <div className="md" dangerouslySetInnerHTML={{ __html: md(r.text) }} />
              </div>
            ))
          ) : (
            <Empty icon={<NotebookPen size={22} />} title="No recaps yet">
              When a call ends, Parley writes down what was decided and where every session stands.
            </Empty>
          ))}
      </div>
    </aside>
  );
}

export function DecisionCard({ d, compact, onClick }: { d: Decision; compact?: boolean; onClick?: () => void }) {
  const rows: { label: string; p: number; chosen?: boolean }[] = [];
  for (const [k, v] of Object.entries(d.answers)) {
    if (typeof v === "number") rows.push({ label: k.replace(/_/g, " "), p: v });
    else if (typeof v === "boolean") rows.push({ label: k.replace(/_/g, " "), p: v ? 1 : 0 });
    else if (v && typeof v === "object") {
      // Show the winner and any runner-up with real weight; zeros are noise.
      const entries = Object.entries(v).sort((a, b) => b[1] - a[1]);
      entries
        .filter(([, p], i) => i === 0 || p >= 0.05)
        .slice(0, 3)
        .forEach(([opt, p], i) => rows.push({ label: `${k.replace(/_/g, " ")}: ${opt.replace(/_/g, " ")}`, p, chosen: i === 0 }));
    }
  }
  return (
    <div className={`decision${compact ? " compact" : ""}${onClick ? " clickable" : ""}`} onClick={onClick}>
      <div className="decision-top">
        <span className="decision-kind">{KIND[d.kind]}</span>
        <span className={`decision-src ${d.source}`}>{d.source === "jev" ? `Jev · ${d.latency_ms} ms` : "heuristic"}</span>
        {!compact && <span className="dim">{ago(d.ts)}</span>}
      </div>
      <div className="decision-q md" dangerouslySetInnerHTML={{ __html: md(codeMarks(d.question)) }} />
      <div className="bars">
        {rows.map((r) => (
          <div key={r.label} className={`bar${r.chosen ? " chosen" : ""}`}>
            <span className="bar-label">{r.label}</span>
            <span className="bar-track">
              <span className="bar-fill" style={{ width: `${Math.round(r.p * 100)}%` }} />
            </span>
            <span className="bar-p">{r.p.toFixed(2)}</span>
          </div>
        ))}
      </div>
      <div className="decision-out">→ {d.outcome}</div>
    </div>
  );
}
