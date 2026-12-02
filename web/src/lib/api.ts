import type { Artifact, Attachment, Config, Decision, Screen, Session, SessionEvent, Workspace } from "../types";

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* not json */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

const post = <T,>(path: string, body: unknown) => req<T>(path, { method: "POST", body: JSON.stringify(body) });

export const api = {
  config: () => req<Config>("/api/config"),
  saveKeys: (keys: Record<string, string>) => post<{ written: string[] }>("/api/config/keys", keys),
  token: (name: string, room: string) => post<{ token: string; identity: string; room: string }>("/api/token", { name, room }),
  summon: (room: string) => post<{ agent: string }>("/api/agent/summon", { name: "summon", room }),
  session: (id: string) => req<{ session: Session; events: SessionEvent[] }>(`/api/sessions/${encodeURIComponent(id)}`),
  send: (id: string, text: string, by: string, check = true, attachments: string[] = []) =>
    post<{ forwarded: boolean; stance?: string; decision?: Decision }>(`/api/sessions/${encodeURIComponent(id)}/message`, {
      text,
      by,
      check,
      attachments,
    }),
  start: (cwd: string, prompt: string, by: string, attachments: string[] = []) =>
    post<Session>("/api/sessions", { cwd, prompt, by, attachments }),
  upload: (f: File) =>
    req<Attachment>("/api/media", {
      method: "POST",
      body: f,
      headers: { "Content-Type": "application/octet-stream", "X-Parley-Name": encodeURIComponent(f.name || "file") },
    }),
  shareScreen: (share_id: string, session_ids: string[], by: string) => post<Screen>("/api/screen", { share_id, session_ids, by }),
  stopScreen: (id: string) => req(`/api/screen/${id}`, { method: "DELETE", keepalive: true }),
  /** Null says "still here, nothing changed". False when the server no longer knows this share. */
  screenFrame: async (id: string, frame: Blob | null) => {
    const r = await fetch("/api/screen/frame", {
      method: "POST",
      body: frame,
      headers: { "Content-Type": "image/jpeg", "X-Parley-Share": id },
    });
    return r.status !== 409;
  },
  branches: (cwd: string) => req<{ branches: string[]; default: string }>(`/api/branches?cwd=${encodeURIComponent(cwd)}`),
  workspace: (cwd: string, base: string, prompt: string, by: string, attachments: string[] = []) =>
    post<{ workspace: Workspace; session: Session | null }>("/api/workspaces", { cwd, base, prompt, by, attachments }),
  stop: (id: string) => post(`/api/sessions/${encodeURIComponent(id)}/stop`, {}),
  approve: (id: string, approval_id: string, allow: boolean, by: string) =>
    post(`/api/sessions/${encodeURIComponent(id)}/approval`, { approval_id, allow, by }),
  show: (kind: string, session_id: string, by: string, path?: string) =>
    post<Artifact>("/api/artifacts", { kind, session_id, by, path }),
};
