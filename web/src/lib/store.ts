import { create } from "zustand";
import type { Announcement, Artifact, Config, Decision, Recap, Session, SessionEvent } from "../types";

export type StageTab = "live" | "screen";

interface State {
  config: Config | null;
  /** The server now serves a newer web app than this page is running (a fix went live). */
  updated: boolean;
  connected: boolean;
  sessions: Record<string, Session>;
  events: Record<string, SessionEvent[]>;
  decisions: Decision[];
  artifact: Artifact | null;
  /** Everything shown this run, by id, so a session's deliverable can be opened again. */
  artifacts: Record<string, Artifact>;
  artifactUnseen: boolean;
  recaps: Recap[];
  announcements: (Announcement & { at: number })[];
  focusId: string | null;
  tab: StageTab;
  follow: boolean;
  name: string;
  room: string;

  setConfig: (c: Config) => void;
  setConnected: (v: boolean) => void;
  snapshot: (s: { sessions: Session[]; decisions: Decision[]; artifacts: Artifact[]; recaps: Recap[] }) => void;
  upsertSession: (s: Session) => void;
  addEvent: (e: SessionEvent) => void;
  setEvents: (id: string, evs: SessionEvent[]) => void;
  addDecision: (d: Decision) => void;
  showArtifact: (a: Artifact) => void;
  addRecap: (r: Recap) => void;
  announce: (a: Announcement) => void;
  focus: (id: string | null) => void;
  setTab: (t: StageTab) => void;
  setFollow: (v: boolean) => void;
  setName: (n: string) => void;
}

const params = new URLSearchParams(location.search);

export const useStore = create<State>((set) => ({
  config: null,
  updated: false,
  connected: false,
  sessions: {},
  events: {},
  decisions: [],
  artifact: null,
  artifacts: {},
  artifactUnseen: false,
  recaps: [],
  announcements: [],
  focusId: null,
  tab: "live",
  follow: true,
  name: localStorage.getItem("parley.name") || "",
  room: params.get("room") || localStorage.getItem("parley.room") || "parley",

  setConfig: (config) =>
    set((st) => ({ config, updated: st.updated || (!!st.config?.build && !!config.build && config.build !== st.config.build) })),
  setConnected: (connected) => set({ connected }),
  snapshot: ({ sessions, decisions, artifacts, recaps }) =>
    set((st) => ({
      sessions: Object.fromEntries(sessions.map((s) => [s.id, s])),
      decisions,
      recaps,
      artifact: artifacts[artifacts.length - 1] ?? st.artifact,
      artifacts: Object.fromEntries(artifacts.slice(-40).map((a) => [a.id, a])),
      focusId: st.focusId ?? sessions[0]?.id ?? null,
    })),
  upsertSession: (s) =>
    set((st) => ({ sessions: { ...st.sessions, [s.id]: s }, focusId: st.focusId ?? s.id })),
  addEvent: (e) =>
    set((st) => {
      const list = st.events[e.session_id];
      if (!list) return {};
      if (list.some((x) => x.id === e.id)) return {};
      return { events: { ...st.events, [e.session_id]: [...list, e].slice(-300) } };
    }),
  setEvents: (id, evs) => set((st) => ({ events: { ...st.events, [id]: evs } })),
  addDecision: (d) => set((st) => ({ decisions: [...st.decisions, d].slice(-200) })),
  showArtifact: (a) =>
    set((st) => ({
      artifact: a,
      artifacts: Object.fromEntries([...Object.entries(st.artifacts).slice(-39), [a.id, a]]),
      tab: st.follow ? "screen" : st.tab,
      focusId: st.follow && a.session_id ? a.session_id : st.focusId,
      artifactUnseen: !st.follow,
    })),
  addRecap: (r) => set((st) => ({ recaps: [...st.recaps, r].slice(-20) })),
  announce: (a) => set((st) => ({ announcements: [...st.announcements, { ...a, at: Date.now() }].slice(-30) })),
  focus: (focusId) => set({ focusId }),
  setTab: (tab) => set((st) => ({ tab, artifactUnseen: tab === "screen" ? false : st.artifactUnseen })),
  setFollow: (follow) => set({ follow }),
  setName: (name) => {
    localStorage.setItem("parley.name", name);
    set({ name });
  },
}));

export const sortSessions = (list: Session[]) => {
  const order: Record<string, number> = { waiting: 0, error: 1, stalled: 2, working: 3, done: 4, idle: 5 };
  return [...list].sort(
    (a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9) || b.attention - a.attention || b.last_activity - a.last_activity,
  );
};
