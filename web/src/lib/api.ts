import type { Artifact, Config, Decision, Session, SessionEvent, Workspace } from "../types";

/** The server refused because this device isn't paired (it came in through the phone tunnel). */
export class NotPaired extends Error {}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
  });
  if (!res.ok) {
    let detail = res.statusText;
    let pair = false;
    try {
      const body = await res.json();
      detail = body.detail ?? detail;
      pair = !!body.pair;
    } catch {
      /* not json */
    }
    throw pair ? new NotPaired(detail) : new Error(detail);
  }
  return res.json() as Promise<T>;
}

const post = <T,>(path: string, body: unknown) => req<T>(path, { method: "POST", body: JSON.stringify(body) });

export const api = {
  config: () => req<Config>("/api/config"),
  pair: () => post<{ url: string; expires_in: number; qr_svg: string }>("/api/pair", {}),
  saveKeys: (keys: Record<string, string>) => post<{ written: string[] }>("/api/config/keys", keys),
  token: (name: string, room: string) => post<{ token: string; identity: string; room: string }>("/api/token", { name, room }),
  summon: (room: string) => post<{ agent: string }>("/api/agent/summon", { name: "summon", room }),
  session: (id: string) => req<{ session: Session; events: SessionEvent[] }>(`/api/sessions/${encodeURIComponent(id)}`),
  send: (id: string, text: string, by: string, check = true) =>
    post<{ forwarded: boolean; stance?: string; decision?: Decision }>(`/api/sessions/${encodeURIComponent(id)}/message`, {
      text,
      by,
      check,
    }),
  start: (cwd: string, prompt: string, by: string) => post<Session>("/api/sessions", { cwd, prompt, by }),
  branches: (cwd: string) => req<{ branches: string[]; default: string }>(`/api/branches?cwd=${encodeURIComponent(cwd)}`),
  workspace: (cwd: string, base: string, prompt: string, by: string) =>
    post<{ workspace: Workspace; session: Session | null }>("/api/workspaces", { cwd, base, prompt, by }),
  stop: (id: string) => post(`/api/sessions/${encodeURIComponent(id)}/stop`, {}),
  approve: (id: string, approval_id: string, allow: boolean, by: string) =>
    post(`/api/sessions/${encodeURIComponent(id)}/approval`, { approval_id, allow, by }),
  merge: (artifactId: string, by: string) => post<{ merged: boolean; number: number; base: string }>(`/api/artifacts/${encodeURIComponent(artifactId)}/merge`, { by }),
  show: (kind: string, session_id: string, by: string, path?: string) =>
    post<Artifact>("/api/artifacts", { kind, session_id, by, path }),
};
