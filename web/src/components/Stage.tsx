import { ArrowUp, Check, FileDiff, MonitorUp, Octagon, ScrollText, ShieldAlert, Terminal, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { ago, md } from "../lib/format";
import { useStore } from "../lib/store";
import type { Attachment, Decision, Session, SessionEvent } from "../types";
import { ArtifactView } from "./ArtifactView";
import { AttachButtons, AttachmentChip, AttachmentTray, ShareScreenButton, useAttachments, useDrafts } from "./Attach";
import { DecisionCard } from "./Feed";
import { Empty, shownStatus, SourceIcon, StatusPill, Verified } from "./ui";

export function Stage() {
  const focusId = useStore((s) => s.focusId);
  const s = useStore((st) => (st.focusId ? st.sessions[st.focusId] : undefined));
  const tab = useStore((st) => st.tab);
  const setTab = useStore((st) => st.setTab);
  const unseen = useStore((st) => st.artifactUnseen);
  const artifact = useStore((st) => st.artifact);
  const setEvents = useStore((st) => st.setEvents);
  const hasEvents = useStore((st) => (focusId ? !!st.events[focusId] : false));

  useEffect(() => {
    if (focusId && !hasEvents) api.session(focusId).then((d) => setEvents(focusId, d.events)).catch(() => {});
  }, [focusId, hasEvents, setEvents]);

  if (!s)
    return (
      <main className="stage">
        <Empty icon={<MonitorUp size={22} />} title="Nothing selected">
          Pick a session on the left, or start a call and ask “what needs me?”
        </Empty>
      </main>
    );

  return (
    <main className="stage">
      <StageHeader s={s} />
      <div className="tabs">
        <button className={`tab${tab === "live" ? " on" : ""}`} onClick={() => setTab("live")}>
          <Terminal size={14} /> Live
        </button>
        <button className={`tab${tab === "screen" ? " on" : ""}`} onClick={() => setTab("screen")}>
          <MonitorUp size={14} /> On screen
          {unseen && <span className="tab-dot" />}
        </button>
        <span className="tab-spacer" />
        <FollowToggle />
      </div>
      {s.pending_approval && <ApprovalCard s={s} />}
      {tab === "live" ? <LiveView s={s} /> : <ArtifactView artifact={artifact} />}
      {tab === "live" && <Composer key={s.id} s={s} />}
    </main>
  );
}

function StageHeader({ s }: { s: Session }) {
  const name = useStore((st) => st.name) || "you";
  const isHost = useStore((st) => st.config?.is_host);
  const [busy, setBusy] = useState<string | null>(null);
  const show = async (kind: string) => {
    setBusy(kind);
    try {
      await api.show(kind, s.id, name);
    } finally {
      setBusy(null);
    }
  };
  return (
    <header className="stage-head">
      <div className="stage-title-row">
        <h1 className="stage-title">{s.title}</h1>
        <StatusPill status={shownStatus(s)} />
        <Verified s={s} />
      </div>
      <div className="stage-meta">
        <SourceIcon source={s.source} />
        {s.repo && <span className="mono">{s.repo}</span>}
        {s.branch && <span className="mono dim">{s.branch}</span>}
        <span className="dim reason" title={s.status_reason}>· {s.status_reason}</span>
        {s.cost_usd != null && <span className="dim">· ${s.cost_usd.toFixed(2)}</span>}
        <span className="dim">· {ago(s.last_activity)} ago</span>
      </div>
      <div className="stage-actions">
        <button className="btn btn-ghost btn-sm" onClick={() => show("diff")} disabled={busy === "diff"} title="Show uncommitted changes to everyone on the call">
          <FileDiff size={14} /> Diff
        </button>
        <button className="btn btn-ghost btn-sm" onClick={() => show("transcript")} disabled={busy === "transcript"}>
          <ScrollText size={14} /> Transcript
        </button>
        <ShareScreenButton s={s} />
        {isHost && s.status === "working" && (s.managed || s.source === "demo") && (
          <button className="btn btn-ghost btn-sm danger" onClick={() => api.stop(s.id)}>
            <Octagon size={14} /> Stop
          </button>
        )}
      </div>
    </header>
  );
}

function FollowToggle() {
  const follow = useStore((s) => s.follow);
  const setFollow = useStore((s) => s.setFollow);
  return (
    <label className="follow" title="When someone (or Parley) puts something on screen, switch to it">
      <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
      <span className="switch" />
      Follow the call
    </label>
  );
}

function ApprovalCard({ s }: { s: Session }) {
  const ap = s.pending_approval!;
  const name = useStore((st) => st.name) || "you";
  const isHost = useStore((st) => st.config?.is_host);
  const [busy, setBusy] = useState(false);
  const answer = async (allow: boolean) => {
    setBusy(true);
    try {
      await api.approve(s.id, ap.id, allow, name);
    } finally {
      setBusy(false);
    }
  };
  const command = (ap.input.command as string) || (ap.input.file_path as string) || "";
  return (
    <div className="approval">
      <div className="approval-head">
        <ShieldAlert size={16} />
        <span>
          <b>{s.title}</b> wants to run <b>{ap.tool}</b>
        </span>
        <span className="dim">{ago(ap.created_at)} ago</span>
      </div>
      {command && <pre className="approval-cmd">{command}</pre>}
      <div className="approval-actions">
        {isHost ? (
          <>
            <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => answer(true)}>
              <Check size={14} /> Approve
            </button>
            <button className="btn btn-ghost btn-sm" disabled={busy} onClick={() => answer(false)}>
              <X size={14} /> Deny
            </button>
            <span className="hint">or say “approve it” on the call. Parley reads it back first.</span>
          </>
        ) : (
          <span className="hint">Only the host can approve this.</span>
        )}
      </div>
    </div>
  );
}

const KIND_LABEL: Partial<Record<SessionEvent["kind"], string>> = {
  assistant: "Agent",
  result: "Result",
  error: "Error",
  approval: "Approval",
};

function LiveView({ s }: { s: Session }) {
  const events = useStore((st) => st.events[s.id]);
  const end = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [stick, setStick] = useState(true);

  useEffect(() => {
    if (stick) end.current?.scrollIntoView({ block: "end" });
  }, [events?.length, stick, s.id]);

  if (!events) return <div className="live loading">Loading…</div>;
  if (!events.length)
    return (
      <div className="live">
        <Empty icon={<Terminal size={22} />} title="No activity yet" />
      </div>
    );
  return (
    <div
      className="live"
      ref={box}
      onScroll={(e) => {
        const el = e.currentTarget;
        setStick(el.scrollHeight - el.scrollTop - el.clientHeight < 60);
      }}
    >
      {events.map((e) => (
        <EventRow key={e.id} e={e} />
      ))}
      {s.status === "working" && (
        <div className="ev ev-working">
          <span className="spinner" /> {s.status_reason || "working"}
        </div>
      )}
      <div ref={end} />
    </div>
  );
}

function EventRow({ e }: { e: SessionEvent }) {
  if (e.kind === "tool")
    return (
      <div className="ev ev-tool">
        <Terminal size={12} />
        <span className="mono">{e.text}</span>
      </div>
    );
  if (e.kind === "note")
    return <div className="ev ev-note">{e.text}</div>;
  if (e.kind === "user")
    return (
      <div className="ev ev-user">
        <div className="ev-who">{e.by && !e.by.startsWith("parley") ? e.by : "You"}</div>
        {Array.isArray(e.data?.attachments) && (
          <div className="att-tray">
            {(e.data.attachments as Attachment[]).map((a) => (
              <AttachmentChip key={a.id} a={a} />
            ))}
          </div>
        )}
        {e.text && <div className="ev-bubble">{e.text}</div>}
      </div>
    );
  return (
    <div className={`ev ev-${e.kind}`}>
      <div className="ev-who">{KIND_LABEL[e.kind] ?? e.kind}</div>
      <div className="ev-body md" dangerouslySetInnerHTML={{ __html: md(e.text) }} />
    </div>
  );
}

function Composer({ s }: { s: Session }) {
  const name = useStore((st) => st.name) || "you";
  const isHost = useStore((st) => st.config?.is_host);
  const text = useDrafts((d) => d.text[s.id] ?? "");
  const setText = (t: string) => useDrafts.setState((d) => ({ text: { ...d.text, [s.id]: t } }));
  const [held, setHeld] = useState<Decision | null>(null);
  const att = useAttachments(s.id);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  if (!isHost) return <div className="composer composer-guest">Talk on the call to steer sessions. Only the host can type to them.</div>;

  const send = async (force = false) => {
    if (busy || att.busy || (!text.trim() && !att.ids.length)) return;
    setBusy(true);
    setErr(null);
    try {
      const r = await api.send(s.id, text.trim(), name, !force, att.ids);
      if (r.forwarded) {
        setText("");
        att.clear();
        setHeld(null);
      } else setHeld(r.decision ?? null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={`composer-wrap${att.dragging ? " dropping" : ""}`} {...att.drop}>
      {held && (
        <div className="held">
          <DecisionCard d={held} compact />
          <div className="held-actions">
            <button className="btn btn-ghost btn-sm" onClick={() => setHeld(null)}>
              Edit
            </button>
            <button className="btn btn-warn btn-sm" onClick={() => send(true)}>
              Send anyway
            </button>
          </div>
        </div>
      )}
      {err && <div className="form-error">{err}</div>}
      <AttachmentTray att={att} />
      <div className="composer">
        {s.source !== "viktor" && <AttachButtons att={att} onError={setErr} />}
        <textarea
          rows={1}
          onPaste={att.onPaste}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            setHeld(null);
          }}
          placeholder={`Message ${s.title}…  (Parley checks it first)`}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
        />
        <button className="send" disabled={(!text.trim() && !att.ids.length) || busy || att.busy} onClick={() => send()} aria-label="Send">
          <ArrowUp size={16} />
        </button>
      </div>
    </div>
  );
}
