import { PackageCheck, ShieldCheck, ShieldQuestion, Timer } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { hue, initials } from "../lib/format";
import type { Session, Status } from "../types";

export const STATUS_LABEL: Record<Status, string> = {
  working: "Working",
  waiting: "Needs you",
  idle: "Idle",
  done: "Done",
  error: "Blocked",
  stalled: "Stalled",
};

/** A session that finished its turn by asking you something is, to you, waiting. */
export function shownStatus(s: Session): Status {
  return s.status === "idle" && s.attention >= 0.6 ? "waiting" : s.status;
}

export function StatusDot({ status }: { status: Status }) {
  return <span className={`dot dot-${status}`} aria-hidden />;
}

export function StatusPill({ status }: { status: Status }) {
  return (
    <span className={`pill pill-${status}`}>
      <StatusDot status={status} />
      {STATUS_LABEL[status]}
    </span>
  );
}

/** The current request's deliverable: what came back, or how long it has left. */
export function Deliverable({ s }: { s: Session }) {
  const [now, setNow] = useState(Date.now());
  const due = s.deliver_by ?? null;
  useEffect(() => {
    if (!due || s.delivered) return;
    const t = setInterval(() => setNow(Date.now()), 5000);
    return () => clearInterval(t);
  }, [due, s.delivered]);
  const d = s.delivered;
  if (d) {
    const what = { pr: "PR delivered", file: "file delivered", changes: "changes shown", message: "reply shown" }[d.kind];
    return (
      <span className={`badge ${d.by_parley ? "badge-warn" : "badge-ok"}`} title={`${d.title}${d.summary ? ` · ${d.summary}` : ""}`}>
        <PackageCheck size={12} /> {what}
      </span>
    );
  }
  if (!due) return null;
  const left = Math.ceil((due - now) / 60000);
  return (
    <span className={`badge ${left > 0 ? "" : "badge-warn"}`} title="Every request ends in a pull request or a file to review, on screen, by then.">
      <Timer size={12} /> {left > 0 ? `deliverable due in ${left} min` : "deliverable overdue"}
    </span>
  );
}

export function Verified({ s }: { s: Session }) {
  if (s.verified === true)
    return (
      <span className="badge badge-ok" title="Jev read the transcript: the work was checked (tests, build, or command output).">
        <ShieldCheck size={12} /> verified
      </span>
    );
  if (s.verified === false)
    return (
      <span className="badge badge-warn" title="It says it's done, but nothing in the transcript shows it checked its work.">
        <ShieldQuestion size={12} /> unverified
      </span>
    );
  return null;
}

export function SourceIcon({ source }: { source: Session["source"] }) {
  const label = source === "claude-code" ? "Claude Code" : source === "viktor" ? "Viktor" : "Demo";
  return <span className={`src src-${source}`}>{label}</span>;
}

export function Avatar({ name, size = 26, ring }: { name: string; size?: number; ring?: boolean }) {
  return (
    <span
      className={`avatar${ring ? " avatar-ring" : ""}`}
      style={{ width: size, height: size, background: `hsl(${hue(name)} 45% 32%)`, fontSize: size * 0.4 }}
      title={name}
    >
      {initials(name)}
    </span>
  );
}

export function Empty({ icon, title, children }: { icon: ReactNode; title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <div className="empty-icon">{icon}</div>
      <div className="empty-title">{title}</div>
      {children && <div className="empty-body">{children}</div>}
    </div>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="kbd">{children}</kbd>;
}
