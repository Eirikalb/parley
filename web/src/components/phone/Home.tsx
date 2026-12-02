import { Check, ChevronDown, ChevronRight, MonitorUp, Radar, ShieldAlert, X } from "lucide-react";
import { useMemo, useState } from "react";
import { api } from "../../lib/api";
import { ago, codeMarks, firstLine } from "../../lib/format";
import { md } from "../../lib/markdown";
import { sortSessions, useStore } from "../../lib/store";
import type { Session } from "../../types";
import { Deliverable, Empty, shownStatus, SourceIcon, StatusDot, Verified } from "../ui";
import { useNav } from "./nav";

/** An approval, a question, or stuck. A session that's working again doesn't need you, whatever it last said. */
const needsYou = (s: Session) => !!s.pending_approval || ["waiting", "error", "stalled"].includes(shownStatus(s));

/** The glance: what needs you first, then what's running, then the rest folded away. */
export function Home() {
  const sessions = useStore((s) => s.sessions);
  const { needs, working, rest } = useMemo(() => {
    const all = sortSessions(Object.values(sessions));
    const needs = all.filter(needsYou);
    const working = all.filter((s) => !needsYou(s) && s.status === "working");
    const rest = all.filter((s) => !needsYou(s) && s.status !== "working");
    return { needs, working, rest };
  }, [sessions]);
  const [showRest, setShowRest] = useState(false);

  if (!Object.keys(sessions).length)
    return (
      <div className="phone-scroll">
        <Empty icon={<Radar size={22} />} title="Looking for sessions">
          Parley reads the Claude Code transcripts on the host. Start a session there, or start a call and ask for one.
        </Empty>
      </div>
    );

  return (
    <div className="phone-scroll home">
      <OnScreenCard />
      <section className="home-section">
        <h2 className="home-h">
          Needs you <span className="count">{needs.length}</span>
        </h2>
        {needs.length ? (
          needs.map((s) => <NeedsCard key={s.id} s={s} />)
        ) : (
          <p className="home-clear">Nothing needs you right now.</p>
        )}
      </section>
      {working.length > 0 && (
        <section className="home-section">
          <h2 className="home-h">
            Working <span className="count">{working.length}</span>
          </h2>
          {working.map((s) => (
            <Row key={s.id} s={s} />
          ))}
        </section>
      )}
      {rest.length > 0 && (
        <section className="home-section">
          <button className="home-h home-fold" aria-expanded={showRest} onClick={() => setShowRest(!showRest)}>
            Idle and done <span className="count">{rest.length}</span>
            <ChevronDown size={16} className="fold-icon" />
          </button>
          {showRest && rest.map((s) => <Row key={s.id} s={s} />)}
        </section>
      )}
      <Latest />
    </div>
  );
}

/** A session that needs you: why, in one or two lines, and the answer when it's a yes/no. */
function NeedsCard({ s }: { s: Session }) {
  const go = useNav((n) => n.go);
  const status = shownStatus(s);
  const ap = s.pending_approval;
  const why = ap ? null : firstLine(s.last_assistant || s.status_reason, 220);
  return (
    <article className={`ncard status-${status}`}>
      <button className="ncard-open" onClick={() => go({ kind: "session", id: s.id })}>
        <div className="ncard-top">
          <StatusDot status={status} />
          <span className="ncard-title">{s.title}</span>
          <span className="card-ago">{ago(s.last_activity)}</span>
          <ChevronRight size={16} className="dim" />
        </div>
        <div className="ncard-meta">
          <SourceIcon source={s.source} />
          {s.repo && <span className="mono">{s.repo}</span>}
          <Verified s={s} />
          <Deliverable s={s} />
        </div>
        {ap ? (
          <div className="ncard-ask">
            <ShieldAlert size={14} /> Wants to run <b>{ap.tool}</b>
          </div>
        ) : (
          why && <div className="ncard-why">{why}</div>
        )}
      </button>
      {ap && <ApprovalButtons s={s} />}
    </article>
  );
}

export function ApprovalButtons({ s }: { s: Session }) {
  const ap = s.pending_approval!;
  const name = useStore((st) => st.name) || "you";
  const isHost = useStore((st) => st.config?.is_host);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const command = (ap.input.command as string) || (ap.input.file_path as string) || ap.summary;
  const answer = async (allow: boolean) => {
    setBusy(true);
    setErr(null);
    try {
      await api.approve(s.id, ap.id, allow, name);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="ncard-approval">
      {command && <pre className="ncard-cmd">{command}</pre>}
      {isHost ? (
        <div className="big-actions">
          <button className="big-btn primary" disabled={busy} onClick={() => answer(true)}>
            <Check size={18} /> Approve
          </button>
          <button className="big-btn" disabled={busy} onClick={() => answer(false)}>
            <X size={18} /> Deny
          </button>
        </div>
      ) : (
        <p className="hint">Only the host can approve this. Ask on the call.</p>
      )}
      {err && <div className="form-error">{err}</div>}
    </div>
  );
}

function Row({ s }: { s: Session }) {
  const go = useNav((n) => n.go);
  const status = shownStatus(s);
  const line = s.status === "working" ? s.status_reason || s.last_tool : firstLine(s.last_assistant || s.status_reason, 90);
  return (
    <button className="prow" onClick={() => go({ kind: "session", id: s.id })}>
      <StatusDot status={status} />
      <span className="prow-text">
        <span className="prow-title">{s.title}</span>
        {line && <span className="prow-line">{line}</span>}
      </span>
      <span className="card-ago">{ago(s.last_activity)}</span>
      <ChevronRight size={16} className="dim" />
    </button>
  );
}

/** What the call last put on screen, one tap away. */
function OnScreenCard() {
  const a = useStore((s) => s.artifact);
  const unseen = useStore((s) => s.artifactUnseen);
  const go = useNav((n) => n.go);
  if (!a || Date.now() - a.ts > 30 * 60_000) return null;
  return (
    <button className={`onscreen${unseen ? " unseen" : ""}`} onClick={() => go(a.session_id ? { kind: "session", id: a.session_id } : { kind: "screen" })}>
      <MonitorUp size={18} />
      <span className="prow-text">
        <span className="onscreen-label">On screen · {ago(a.ts)}</span>
        <span className="prow-title">{a.title}</span>
      </span>
      <ChevronRight size={16} />
    </button>
  );
}

/** The last few things Parley announced, newest first. */
function Latest() {
  const updates = useStore((s) => s.announcements);
  const go = useNav((n) => n.go);
  if (!updates.length) return null;
  return (
    <section className="home-section">
      <h2 className="home-h">Latest</h2>
      {[...updates]
        .reverse()
        .slice(0, 4)
        .map((a, i) => (
          <button key={i} className={`update update-${a.category}`} onClick={() => go({ kind: "session", id: a.session_id })}>
            <div className="update-top">
              <span className="update-cat">{a.category}</span>
              <span className="dim">{ago(a.at)}</span>
            </div>
            <div className="md" dangerouslySetInnerHTML={{ __html: md(codeMarks(a.summary)) }} />
          </button>
        ))}
    </section>
  );
}
