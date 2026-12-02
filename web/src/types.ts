export type Status = "working" | "waiting" | "idle" | "done" | "error" | "stalled";

export interface Workspace {
  path: string;
  branch: string;
  base: string;
  commit: string;
  repo: string;
  note: string;
}

export interface Approval {
  id: string;
  tool: string;
  summary: string;
  input: Record<string, unknown>;
  created_at: number;
}

export interface Session {
  id: string;
  source: "claude-code" | "viktor" | "demo";
  title: string;
  cwd: string;
  repo: string;
  branch: string;
  status: Status;
  status_reason: string;
  verified: boolean | null;
  last_activity: number;
  last_assistant: string;
  last_user: string;
  last_tool: string;
  managed: boolean;
  controllable: boolean;
  pending_approval: Approval | null;
  cost_usd: number | null;
  turns: number;
  attention: number;
  /** When the current request's deliverable is due (ms). Null when nothing was asked. */
  deliver_by?: number | null;
  delivered?: Delivery | null;
}

export interface Delivery {
  kind: "pr" | "file" | "changes" | "message";
  title: string;
  summary: string;
  artifact_id: string;
  /** Parley showed it because the session didn't deliver in time. */
  by_parley: boolean;
  at: number;
}

export type EventKind = "user" | "assistant" | "tool" | "tool_result" | "status" | "approval" | "result" | "error" | "note";

export interface SessionEvent {
  id: string;
  session_id: string;
  kind: EventKind;
  text: string;
  by: string;
  ts: number;
  data: Record<string, unknown>;
}

export interface Decision {
  id: string;
  kind: "triage" | "interrupt" | "instruction" | "endpoint";
  session_id: string | null;
  question: string;
  answers: Record<string, number | boolean | Record<string, number>>;
  outcome: string;
  source: "jev" | "heuristic";
  latency_ms: number;
  ts: number;
}

export interface PrComment {
  by: string;
  body: string;
  at: string;
  state?: string;
}

export interface PrThread {
  path: string;
  line: number | null;
  side: "LEFT" | "RIGHT";
  comments: PrComment[];
}

export interface PullRequest {
  number: number;
  title: string;
  body: string;
  state: "OPEN" | "DRAFT" | "MERGED" | "CLOSED";
  author: string;
  base: string;
  head: string;
  url: string;
  created_at: string;
  additions: number;
  deletions: number;
  changed_files: number;
  conflicts: boolean;
  review: string;
  checks: { name: string; state: "pass" | "fail" | "skip" | "pending"; url: string }[];
  commits: { oid: string; title: string }[];
  conversation: PrComment[];
  threads: PrThread[];
  note: string;
}

export interface Artifact {
  id: string;
  kind: "diff" | "message" | "transcript" | "file" | "plan" | "recap" | "pr";
  title: string;
  session_id: string | null;
  content: string;
  language: string;
  events?: SessionEvent[]; // what a transcript is made of
  pr?: PullRequest | null;
  assets?: string[]; // media it shows, as written in the text
  shown_by: string;
  ts: number;
}

export interface Recap {
  id: string;
  room: string;
  text: string;
  ts: number;
}

export interface Announcement {
  session_id: string;
  session: string;
  category: "finished" | "question" | "blocked" | "approval" | "progress";
  urgency: number;
  verified: boolean | null;
  summary: string;
}

export interface Config {
  version: string;
  livekit_url: string;
  has_voice: boolean;
  has_jev: boolean;
  has_viktor: boolean;
  demo: boolean;
  stance: string;
  permission_mode: string;
  voice_model: string;
  is_host: boolean;
  /** The https address phones use (a tunnel), when Parley was started with --phone. */
  public_url: string;
  /** This browser is on the host machine, so it can pair a phone. */
  can_pair: boolean;
  /** Changes when the web app is rebuilt: a page still running the old one offers to reload. */
  build?: string;
}
