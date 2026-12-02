import { CircleCheck, CircleDashed, CircleMinus, CircleX, ExternalLink, GitMerge, GitPullRequest, GitPullRequestClosed, GitPullRequestDraft } from "lucide-react";
import { ago } from "../../lib/format";
import type { Artifact, PrComment, PrThread, PullRequest } from "../../types";
import { Avatar } from "../ui";
import { DiffView } from "./DiffView";
import { Markdown } from "./Markdown";

export type PrTab = "overview" | "files";

const STATE = {
  OPEN: ["Open", GitPullRequest],
  DRAFT: ["Draft", GitPullRequestDraft],
  MERGED: ["Merged", GitMerge],
  CLOSED: ["Closed", GitPullRequestClosed],
} as const;
const REVIEW: Record<string, string> = { APPROVED: "Approved", CHANGES_REQUESTED: "Changes requested", REVIEW_REQUIRED: "Review needed", DISMISSED: "Review dismissed" };
const CHECK = { pass: CircleCheck, fail: CircleX, pending: CircleDashed, skip: CircleMinus };
const CHECK_WORD = { pass: "passed", fail: "failed", pending: "running", skip: "skipped" };

const when = (iso: string) => {
  const t = Date.parse(iso);
  if (!t) return "";
  const a = ago(t);
  return a === "now" ? "just now" : `${a} ago`;
};

export function PrView({ a, pr, tab, setTab, wrap, split }: { a: Artifact; pr: PullRequest; tab: PrTab; setTab: (t: PrTab) => void; wrap: boolean; split: boolean }) {
  const [label, Icon] = STATE[pr.state] ?? STATE.OPEN;
  const open = pr.threads.filter((t) => t.line == null);
  return (
    <div className="pr">
      <div className="pr-meta">
        <span className={`pr-state pr-${pr.state.toLowerCase()}`}>
          <Icon size={13} /> {label}
        </span>
        <span>
          <b>{pr.author}</b> wants to merge <span className="mono ref">{pr.head}</span> into <span className="mono ref">{pr.base}</span>
        </span>
        <span className="dim">{when(pr.created_at)}</span>
        {REVIEW[pr.review] && <span className={`pr-review ${pr.review.toLowerCase()}`}>{REVIEW[pr.review]}</span>}
        {pr.conflicts && <span className="pr-review changes_requested">Conflicts with {pr.base}</span>}
        <a href={pr.url} target="_blank" rel="noopener noreferrer">
          GitHub <ExternalLink size={12} />
        </a>
      </div>
      {pr.note && <div className="notice">{pr.note}</div>}
      <div className="pr-tabs" role="tablist">
        <button role="tab" aria-selected={tab === "overview"} onClick={() => setTab("overview")}>
          Overview
        </button>
        <button role="tab" aria-selected={tab === "files"} onClick={() => setTab("files")}>
          Files <span className="count">{pr.changed_files}</span>
          <span className="counts">
            <span className="plus">+{pr.additions}</span>
            <span className="minus">−{pr.deletions}</span>
          </span>
        </button>
      </div>
      {tab === "files" ? (
        <DiffView text={a.content} wrap={wrap} split={split} threads={pr.threads} />
      ) : (
        <div className="pr-cols">
          <div className="pr-main">
            {pr.body.trim() ? <Markdown className="doc" text={pr.body} /> : <p className="dim">No description.</p>}
            {pr.conversation.length > 0 && <h2 className="pr-h">Conversation</h2>}
            {pr.conversation.map((c, i) => (
              <Comment key={i} c={c} />
            ))}
            {open.length > 0 && <h2 className="pr-h">On code that has changed since</h2>}
            {open.map((t, i) => (
              <Thread key={i} t={t} showPath />
            ))}
          </div>
          <aside className="pr-side">
            <h3>Checks</h3>
            {pr.checks.length === 0 && <p className="dim">None</p>}
            {pr.checks.map((c, i) => {
              const I = CHECK[c.state];
              const inside = (
                <>
                  <I size={14} aria-hidden /> <span className="path">{c.name}</span> <span className="dim">{CHECK_WORD[c.state]}</span>
                </>
              );
              return /^https?:/.test(c.url) ? (
                <a key={i} className={`check check-${c.state}`} href={c.url} target="_blank" rel="noopener noreferrer">
                  {inside}
                </a>
              ) : (
                <div key={i} className={`check check-${c.state}`}>
                  {inside}
                </div>
              );
            })}
            <h3>Commits</h3>
            {pr.commits.map((c) => (
              <div key={c.oid} className="commit">
                <span className="mono dim">{c.oid}</span> {c.title}
              </div>
            ))}
          </aside>
        </div>
      )}
    </div>
  );
}

const VERDICT: Record<string, string> = { APPROVED: "approved", CHANGES_REQUESTED: "requested changes", DISMISSED: "review dismissed", COMMENTED: "reviewed" };

function Comment({ c }: { c: PrComment }) {
  return (
    <div className={`pr-comment ${(c.state ?? "").toLowerCase()}`}>
      <div className="pr-comment-head">
        <Avatar name={c.by} size={20} />
        <b>{c.by}</b>
        {c.state && VERDICT[c.state] && <span className="verdict">{VERDICT[c.state]}</span>}
        <span className="dim">{when(c.at)}</span>
      </div>
      {c.body.trim() && <Markdown text={c.body} />}
    </div>
  );
}

export function Thread({ t, showPath }: { t: PrThread; showPath?: boolean }) {
  return (
    <div className="thread">
      {showPath && <div className="mono dim thread-path">{t.path}</div>}
      {t.comments.map((c, i) => (
        <Comment key={i} c={c} />
      ))}
    </div>
  );
}
