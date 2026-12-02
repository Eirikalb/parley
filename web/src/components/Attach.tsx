import { AppWindow, Camera, File as FileIcon, FileText, Film, Image as ImageIcon, MonitorOff, MonitorUp, Paperclip, Video, X } from "lucide-react";
import { useEffect, useRef, useState, type ClipboardEvent, type DragEvent } from "react";
import { api } from "../lib/api";
import { canCapture, recordClip, screenshot, setSharedWith, startSharing, stopSharing } from "../lib/capture";
import { create } from "zustand";
import { useStore } from "../lib/store";
import type { Attachment, Session } from "../types";

interface Item {
  key: string;
  name: string;
  file: File;
  part: number; // how much is uploaded, 0 to 1
  done?: Attachment;
  error?: string;
}

/** Drafts belong to a session and outlive its composer: the call can switch what's on screen at any moment,
 * and a file or a half-recorded clip must neither vanish nor land in another session. */
interface Drafts {
  items: Record<string, Item[]>;
  text: Record<string, string>;
  clip: { stop: () => void } | null;
  queued: Record<string, boolean>; // send as soon as the files are ready
}
export const useDrafts = create<Drafts>(() => ({ items: {}, text: {}, clip: null, queued: {} }));
const NONE: Item[] = [];

const working = (i: Item) => !i.done && !i.error;

/** Waits until nothing is uploading, then says what can be sent. Null if the person cancelled meanwhile. */
export async function whenReady(draft: string): Promise<{ text: string; ids: string[]; failed: boolean } | null> {
  const ready = () => !useDrafts.getState().items[draft]?.some(working);
  if (!ready()) {
    setQueued(draft, true);
    await new Promise<void>((res) => {
      const off = useDrafts.subscribe((d) => {
        if (d.queued[draft] && !ready()) return;
        off();
        res();
      });
    });
    if (!useDrafts.getState().queued[draft]) return null;
    setQueued(draft, false);
  }
  const d = useDrafts.getState();
  const items = d.items[draft] ?? NONE;
  return { text: (d.text[draft] ?? "").trim(), ids: items.flatMap((i) => (i.done ? [i.done.id] : [])), failed: items.some((i) => i.error) };
}

export const setQueued = (draft: string, on: boolean) => useDrafts.setState((d) => ({ queued: { ...d.queued, [draft]: on } }));

export interface Attachments {
  items: Item[];
  ids: string[];
  busy: boolean;
  failed: boolean;
  dragging: boolean;
  add: (files: Iterable<File>) => void;
  retry: (key: string) => void;
  remove: (key: string) => void;
  clear: () => void;
  onPaste: (e: ClipboardEvent) => void;
  drop: {
    onDragOver: (e: DragEvent) => void;
    onDragLeave: (e: DragEvent) => void;
    onDrop: (e: DragEvent) => void;
  };
}

export function useAttachments(draft: string): Attachments {
  const items = useDrafts((s) => s.items[draft] ?? NONE);
  const setItems = (fn: (list: Item[]) => Item[]) =>
    useDrafts.setState((s) => ({ items: { ...s.items, [draft]: fn(s.items[draft] ?? NONE) } }));
  const [dragging, setDragging] = useState(false);
  const upload = (key: string, f: File) => {
    const set = (patch: Partial<Item>) => setItems((list) => list.map((i) => (i.key === key ? { ...i, ...patch } : i)));
    api
      .upload(f, (part) => set({ part }))
      .then((done) => set({ done }))
      .catch((e) => set({ error: e instanceof Error ? e.message : String(e) }));
  };
  const add = (files: Iterable<File>) => {
    for (const f of files) {
      const key = crypto.randomUUID();
      setItems((list) => [...list, { key, name: f.name, file: f, part: 0 }]);
      upload(key, f);
    }
  };
  return {
    items,
    ids: items.flatMap((i) => (i.done ? [i.done.id] : [])),
    busy: items.some(working),
    failed: items.some((i) => i.error),
    dragging,
    add,
    retry: (key) => {
      const i = items.find((x) => x.key === key);
      if (!i) return;
      setItems((list) => list.map((x) => (x.key === key ? { ...x, error: undefined, part: 0 } : x)));
      upload(key, i.file);
    },
    remove: (key) => setItems((list) => list.filter((i) => i.key !== key)),
    clear: () => setItems(() => []),
    onPaste: (e) => {
      const files = [...e.clipboardData.files];
      // Copying from a spreadsheet or a web page offers a picture next to the text; people mean the text.
      if (!files.length || e.clipboardData.getData("text/plain")) return;
      e.preventDefault();
      add(files);
    },
    drop: {
      onDragOver: (e) => {
        if (!e.dataTransfer.types.includes("Files")) return;
        e.preventDefault();
        setDragging(true);
      },
      onDragLeave: (e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
      },
      onDrop: (e) => {
        setDragging(false);
        if (!e.dataTransfer.types.includes("Files")) return;
        e.preventDefault();
        add(droppedFiles(e.dataTransfer));
      },
    },
  };
}

/** A folder arrives looking like an empty file and can't be uploaded; leave it out. */
function droppedFiles(d: DataTransfer): File[] {
  return [...d.items].flatMap((i) => {
    if (i.kind !== "file" || i.webkitGetAsEntry?.()?.isDirectory) return [];
    const f = i.getAsFile();
    return f ? [f] : [];
  });
}

/** A file dropped where nothing takes it would make the browser open it, replacing Parley and ending the call. */
export function useNoStrayDrops() {
  useEffect(() => {
    const block = (e: globalThis.DragEvent) => {
      if (e.defaultPrevented || !e.dataTransfer?.types.includes("Files")) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "none";
    };
    window.addEventListener("dragover", block);
    window.addEventListener("drop", block);
    return () => {
      window.removeEventListener("dragover", block);
      window.removeEventListener("drop", block);
    };
  }, []);
}

export const DropHint = ({ where }: { where: string }) => (
  <div className="drop-hint">
    <Paperclip size={18} /> Drop to attach to {where}
  </div>
);

const progress = (i: Item) => i.error ?? (i.part >= 1 ? "processing…" : i.part > 0 ? `uploading ${Math.round(i.part * 100)}%` : "uploading…");

const ICON = { image: ImageIcon, video: Film, pdf: FileText, text: FileText, file: FileIcon };

/** Previews are for the host; guests see what was attached, not its content. */
export function AttachmentChip({ a, onRemove }: { a: Attachment; onRemove?: () => void }) {
  const isHost = useStore((s) => s.config?.is_host);
  const [broken, setBroken] = useState(false);
  const Icon = ICON[a.kind];
  return (
    <span className="att" title={a.note}>
      {a.preview && isHost && !broken ? <img src={`/api/media/${a.id}/preview`} alt="" onError={() => setBroken(true)} /> : <Icon size={16} />}
      <span className="att-text">
        <span className="att-name">{a.name}</span>
        <span className="att-note">{a.note}</span>
      </span>
      {onRemove && (
        <button className="icon-btn" onClick={onRemove} aria-label={`Remove ${a.name}`}>
          <X size={13} />
        </button>
      )}
    </span>
  );
}

export function AttachmentTray({ att }: { att: Attachments }) {
  if (!att.items.length) return null;
  return (
    <div className="att-tray">
      {att.items.map((i) =>
        i.done ? (
          <AttachmentChip key={i.key} a={i.done} onRemove={() => att.remove(i.key)} />
        ) : (
          <span key={i.key} className={`att${i.error ? " att-error" : ""}`} role={i.error ? "alert" : undefined}>
            {!i.error && <span className="spinner" />}
            <span className="att-text">
              <span className="att-name">{i.name}</span>
              <span className="att-note">{progress(i)}</span>
            </span>
            {i.error && (
              <button className="linkish" onClick={() => att.retry(i.key)}>
                Retry
              </button>
            )}
            <button className="icon-btn" onClick={() => att.remove(i.key)} aria-label={`Remove ${i.name}`}>
              <X size={13} />
            </button>
          </span>
        ),
      )}
    </div>
  );
}

export function AttachButtons({ att, onError }: { att: Attachments; onError: (m: string | null) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const clip = useDrafts((s) => s.clip);
  const setClip = (c: Drafts["clip"]) => useDrafts.setState({ clip: c });

  const guard = async (fn: () => Promise<void>) => {
    onError(null);
    try {
      await fn();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  };
  const shoot = () =>
    guard(async () => {
      const f = await screenshot();
      if (f) att.add([f]);
    });
  const record = () =>
    guard(async () => {
      if (clip) return clip.stop();
      const c = await recordClip();
      if (!c) return;
      setClip(c);
      try {
        att.add([await c.file]);
      } finally {
        setClip(null);
      }
    });
  return (
    <span className="att-buttons">
      <input
        ref={input}
        type="file"
        multiple
        hidden
        onChange={(e) => {
          att.add([...(e.target.files ?? [])]);
          e.target.value = "";
        }}
      />
      <button type="button" className="icon-btn" onClick={() => input.current?.click()} title="Attach images, videos, PDFs or any file. You can also paste or drop them." aria-label="Attach files">
        <Paperclip size={16} />
      </button>
      {canCapture() && (
        <>
          <button type="button" className="icon-btn" onClick={shoot} title="Take a screenshot" aria-label="Take a screenshot">
            <Camera size={16} />
          </button>
          <button type="button" className={`icon-btn${clip ? " recording" : ""}`} onClick={record} title={clip ? "Stop recording" : "Record a clip of your screen"} aria-label={clip ? "Stop recording" : "Record a screen clip"} aria-pressed={!!clip}>
            <Video size={16} />
          </button>
        </>
      )}
    </span>
  );
}

export function ShareScreenButton({ s }: { s: Session }) {
  const screen = useStore((st) => st.screen);
  const isHost = useStore((st) => st.config?.is_host);
  const mine = useStore((st) => st.sharingHere);
  const [err, setErr] = useState<string | null>(null);
  if (!isHost || s.source === "viktor" || !canCapture()) return null;
  const here = screen.active && screen.sessions.includes(s.id);
  const elsewhere = screen.active && !mine;
  const toggle = async () => {
    setErr(null);
    try {
      if (here) await setSharedWith(screen.sessions.filter((x) => x !== s.id));
      else await startSharing([...(screen.active && mine ? screen.sessions : []), s.id]);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  };
  return (
    <>
      <button className={`btn btn-ghost btn-sm${here ? " sharing" : ""}`} onClick={toggle} disabled={here && elsewhere} aria-pressed={here} title={here && elsewhere ? "Shared from another tab; stop it there" : here ? "Stop letting this session see your screen" : "Let this session look at your screen whenever it needs to"}>
        {here ? <MonitorOff size={14} /> : <MonitorUp size={14} />} {here ? "Stop sharing screen" : "Share screen"}
      </button>
      {err && <span className="form-error-inline" role="alert">{err}</span>}
    </>
  );
}

/** Always in sight while the screen is shared, whichever session is open. */
export function SharingChip() {
  const screen = useStore((s) => s.screen);
  const sessions = useStore((s) => s.sessions);
  const mine = useStore((s) => s.sharingHere);
  if (!screen.active) return null;
  const who = screen.sessions.map((id) => sessions[id]?.title ?? "a session").join(", ");
  return (
    <span className="chip chip-sharing" title={`Can see the screen: ${who}`}>
      <AppWindow size={12} />
      <span className="chip-text">
        {screen.by} sharing screen with {screen.sessions.length === 1 ? who : `${screen.sessions.length} sessions`}
      </span>
      {mine && (
        <button className="linkish" onClick={stopSharing}>
          Stop
        </button>
      )}
    </span>
  );
}
