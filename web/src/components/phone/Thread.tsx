import { ChevronLeft, ExternalLink, FileDiff, GitPullRequest, MonitorUp, Octagon, PackageCheck, ScrollText, ShieldAlert, Terminal } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { api } from "../../lib/api";
import { ago } from "../../lib/format";
import { useStore } from "../../lib/store";
import type { Artifact, Session } from "../../types";
import { ArtifactView } from "../ArtifactView";
import { Composer, LiveView } from "../Stage";
import { Empty, shownStatus, SourceIcon, StatusPill, Verified } from "../ui";
import { ApprovalButtons } from "./Home";
import { useNav } from "./nav";

/** One session: where it stands, its thread or what's on screen, and a way to answer it. */
export function Thread({ id }: { id: string }) {
  const s = useStore((st) => st.sessions[id]);
  const tab = useStore((st) => st.tab);
  const setTab = useStore((st) => st.setTab);
  const unseen = useStore((st) => st.artifactUnseen);
  const shared = useStore((st) => st.artifact);
  const hasEvents = useStore((st) => !!st.events[id]);
  const setEvents = useStore((st) => st.setEvents);
  const focus = useStore((st) => st.focus);
  // A deliverable opened here, on this phone only. What the call shows replaces it.
  const [own, setOwn] = useState<Artifact | null>(null);

  useEffect(() => {
    focus(id);
    if (!hasEvents) api.session(id).then((d) => setEvents(id, d.events)).catch(() => {});
  }, [id, hasEvents, focus, setEvents]);
  useEffect(() => setOwn(null), [shared?.id]);

  if (!s)
    return (
      <div className="phone-view">
        <BackBar title="Session" />
        <Empty icon={<Terminal size={22} />} title="That session is gone" />
      </div>
    );

  const openOwn = (a: Artifact) => {
    setOwn(a);
    setTab("screen");
  };

  return (
    <div className={`phone-view${tab === "screen" ? " reading" : ""}`}>
      <BackBar title={s.title}>
        <StatusPill status={shownStatus(s)} />
      </BackBar>
      <div className="thread-meta">
        <SourceIcon source={s.source} />
        {s.repo && <span className="mono">{s.repo}</span>}
        {s.branch && <span className="mono dim">{s.branch}</span>}
        <Verified s={s} />
        <span className="dim">· {ago(s.last_activity)} ago</span>
      </div>
      {s.status_reason && <div className="thread-reason">{s.status_reason}</div>}
      <Actions s={s} onOpen={openOwn} />
      <div className="seg-tabs" role="tablist">
        <button role="tab" aria-selected={tab === "live"} onClick={() => setTab("live")}>
          <Terminal size={15} /> Thread
        </button>
        <button role="tab" aria-selected={tab === "screen"} onClick={() => setTab("screen")}>
          <MonitorUp size={15} /> On screen
          {unseen && <span className="tab-dot" />}
        </button>
      </div>
      {s.pending_approval && (
        <div className="thread-approval">
          <div className="approval-head">
            <ShieldAlert size={16} />
            <span>
              Wants to run <b>{s.pending_approval.tool}</b>
            </span>
            <span className="dim">{ago(s.pending_approval.created_at)}</span>
          </div>
          <ApprovalButtons s={s} />
        </div>
      )}
      <div className="thread-body">{tab === "live" ? <LiveView s={s} /> : <ArtifactView artifact={own ?? shared} />}</div>
      {tab === "live" && <Composer s={s} placeholder="Reply… Parley checks it first" />}
    </div>
  );
}

/** What you can do to a session from here. Diff, PR and transcript go on everyone's screen, like on the desktop. */
function Actions({ s, onOpen }: { s: Session; onOpen: (a: Artifact) => void }) {
  const name = useStore((st) => st.name) || "you";
  const isHost = useStore((st) => st.config?.is_host);
  const delivered = useStore((st) => (s.delivered?.artifact_id ? st.artifacts[s.delivered.artifact_id] : undefined));
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const show = async (kind: string) => {
    setBusy(kind);
    setErr(null);
    try {
      await api.show(kind, s.id, name);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };
  const prUrl = delivered?.pr?.url;
  return (
    <>
      <div className="chips" role="toolbar" aria-label="Session actions">
        {delivered && (
          <Chip onClick={() => onOpen(delivered)} accent>
            <PackageCheck size={15} /> {s.delivered?.kind === "pr" ? "Its PR" : "Deliverable"}
          </Chip>
        )}
        {prUrl && (
          <a className="chip-btn" href={prUrl} target="_blank" rel="noopener noreferrer">
            <ExternalLink size={15} /> GitHub
          </a>
        )}
        <Chip onClick={() => show("diff")} busy={busy === "diff"}>
          <FileDiff size={15} /> Diff
        </Chip>
        {isHost && s.source === "claude-code" && (
          <Chip onClick={() => show("pr")} busy={busy === "pr"}>
            <GitPullRequest size={15} /> Pull request
          </Chip>
        )}
        <Chip onClick={() => show("transcript")} busy={busy === "transcript"}>
          <ScrollText size={15} /> Transcript
        </Chip>
        {isHost && s.status === "working" && (s.managed || s.source === "demo") && (
          <Chip onClick={() => api.stop(s.id).catch((e) => setErr(String(e)))} danger>
            <Octagon size={15} /> Stop
          </Chip>
        )}
      </div>
      {err && <div className="form-error thread-err">{err}</div>}
    </>
  );
}

function Chip({ onClick, busy, accent, danger, children }: { onClick: () => void; busy?: boolean; accent?: boolean; danger?: boolean; children: ReactNode }) {
  return (
    <button className={`chip-btn${accent ? " accent" : ""}${danger ? " danger" : ""}`} onClick={onClick} disabled={busy}>
      {children}
    </button>
  );
}

function BackBar({ title, children }: { title: string; children?: ReactNode }) {
  const back = useNav((n) => n.back);
  return (
    <div className="backbar">
      <button className="back" onClick={back} aria-label="Back to what needs you">
        <ChevronLeft size={22} />
      </button>
      <h1 className="backbar-title">{title}</h1>
      {children}
    </div>
  );
}

/** Something the call put on screen that belongs to no session (a recap, a file). */
export function ScreenView() {
  const artifact = useStore((s) => s.artifact);
  return (
    <div className="phone-view">
      <BackBar title="On screen" />
      <div className="thread-body">
        <ArtifactView artifact={artifact} />
      </div>
    </div>
  );
}
