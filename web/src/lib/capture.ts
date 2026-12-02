import { api } from "./api";
import { useStore } from "./store";

const MAX_EDGE = 2560;
const FRAME_MS = 1000;
/** About what fits under the upload limit at the bitrate below, with room to spare. */
const MAX_CLIP_MS = 10 * 60 * 1000;

export const canCapture = () => window.isSecureContext && !!navigator.mediaDevices?.getDisplayMedia;

/** Null when the person closed the picker without choosing. */
async function pickScreen(stayHere = false): Promise<MediaStream | null> {
  const opts: DisplayMediaStreamOptions & { controller?: unknown } = { video: { frameRate: 15 }, audio: false };
  // Chrome jumps to the tab or window you pick. For a screenshot you want to stay with your message.
  const CC = (window as unknown as { CaptureController?: new () => { setFocusBehavior(b: string): void } }).CaptureController;
  if (stayHere && CC) {
    const c = new CC();
    c.setFocusBehavior("no-focus-change");
    opts.controller = c;
  }
  try {
    return await navigator.mediaDevices.getDisplayMedia(opts);
  } catch (e) {
    if (!(e instanceof DOMException) || e.name !== "NotAllowedError") throw e;
    if (/system/i.test(e.message)) throw new Error("Your system blocks screen recording for this browser. Allow it in privacy settings.");
    return null;
  }
}

const stop = (s: MediaStream) => s.getTracks().forEach((t) => t.stop());

async function play(stream: MediaStream): Promise<HTMLVideoElement> {
  const v = document.createElement("video");
  v.muted = true;
  v.playsInline = true;
  v.srcObject = stream;
  await v.play();
  if (!v.videoWidth) await new Promise((r) => v.addEventListener("loadeddata", r, { once: true }));
  return v;
}

function draw(src: CanvasImageSource, w: number, h: number): HTMLCanvasElement {
  const k = Math.min(1, MAX_EDGE / Math.max(w, h));
  const c = document.createElement("canvas");
  c.width = Math.max(1, Math.round(w * k));
  c.height = Math.max(1, Math.round(h * k));
  c.getContext("2d")!.drawImage(src, 0, 0, c.width, c.height);
  return c;
}

const toBlob = (c: HTMLCanvasElement, type: string, q?: number) =>
  new Promise<Blob>((res, rej) => c.toBlob((b) => (b ? res(b) : rej(new Error("could not read the screen"))), type, q));

const stamp = () => new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");

export async function screenshot(): Promise<File | null> {
  const stream = await pickScreen(true);
  if (!stream) return null;
  try {
    const v = await play(stream);
    const blob = await toBlob(draw(v, v.videoWidth, v.videoHeight), "image/png");
    return new File([blob], `screenshot-${stamp()}.png`, { type: "image/png" });
  } finally {
    stop(stream);
  }
}

/** Records until stop() is called, the browser's own "stop sharing" is used, or the clip gets too long. */
export async function recordClip(): Promise<{ stop: () => void; file: Promise<File> } | null> {
  const stream = await pickScreen();
  if (!stream) return null;
  const type = ["video/webm;codecs=vp9", "video/webm", "video/mp4"].find((t) => MediaRecorder.isTypeSupported(t));
  const rec = new MediaRecorder(stream, { mimeType: type, videoBitsPerSecond: 4_000_000 });
  const parts: Blob[] = [];
  rec.ondataavailable = (e) => e.data.size && parts.push(e.data);
  const end = () => rec.state !== "inactive" && rec.stop();
  const timer = setTimeout(end, MAX_CLIP_MS);
  stream.getVideoTracks()[0]!.addEventListener("ended", end);
  const file = new Promise<File>((res, rej) => {
    rec.onerror = () => rej(new Error("recording failed"));
    rec.onstop = () => {
      clearTimeout(timer);
      stop(stream);
      const mp4 = rec.mimeType.includes("mp4");
      res(new File(parts, `clip-${stamp()}.${mp4 ? "mp4" : "webm"}`, { type: rec.mimeType }));
    };
  });
  rec.start(1000);
  return { stop: end, file };
}

// ------------------------------------------------------------------ live sharing

interface Live {
  id: string;
  stream: MediaStream;
  stop: () => void;
}
let live: Live | null = null;

/** A worker's clock: page timers slow to a crawl once this tab is in the background, which is where it is
 * while you share another window. */
function ticker(fn: () => void): () => void {
  const url = URL.createObjectURL(new Blob([`setInterval(() => postMessage(0), ${FRAME_MS})`], { type: "text/javascript" }));
  const w = new Worker(url);
  w.onmessage = fn;
  return () => {
    w.terminate();
    URL.revokeObjectURL(url);
  };
}

interface Grabber {
  grabFrame(): Promise<ImageBitmap>;
}

/** Null when the screen hasn't changed: the grab waits for a frame and none comes. */
function grabber(stream: MediaStream, video: HTMLVideoElement): () => Promise<HTMLCanvasElement | null> {
  const IC = (window as unknown as { ImageCapture?: new (t: MediaStreamTrack) => Grabber }).ImageCapture;
  const fromVideo = () => draw(video, video.videoWidth, video.videoHeight);
  if (!IC) return async () => fromVideo();
  const ic = new IC(stream.getVideoTracks()[0]!);
  let waiting: Promise<ImageBitmap> | null = null;
  let first = true;
  return async () => {
    if (first) {
      first = false;
      return fromVideo();
    }
    waiting ??= ic.grabFrame();
    const mine = waiting;
    const bmp = await Promise.race([
      mine.catch(() => {
        waiting = null; // the next tick asks again
        return null;
      }),
      new Promise<null>((r) => setTimeout(() => r(null), 700)),
    ]);
    if (!bmp) return document.hidden ? null : fromVideo();
    waiting = null;
    const c = draw(bmp, bmp.width, bmp.height);
    bmp.close();
    return c;
  };
}

export async function startSharing(sessionIds: string[]): Promise<void> {
  if (live) return setSharedWith(sessionIds);
  const stream = await pickScreen();
  if (!stream) return;
  const id = crypto.randomUUID();
  try {
    await api.shareScreen(id, sessionIds, useStore.getState().name || "you");
    const video = await play(stream);
    const grab = grabber(stream, video);
    let busy = false;
    const tick = async () => {
      if (busy || live?.id !== id) return;
      busy = true;
      try {
        const c = await grab();
        const ok = await api.screenFrame(id, c ? await toBlob(c, "image/jpeg", 0.85) : null);
        if (!ok) end(id, false); // replaced or timed out on the server
      } catch {
        /* the server may be restarting; keep trying */
      } finally {
        busy = false;
      }
    };
    const stopTicks = ticker(() => void tick());
    live = {
      id,
      stream,
      stop: () => {
        stopTicks();
        video.srcObject = null;
        stop(stream);
      },
    };
    useStore.setState({ sharingHere: true });
    stream.getVideoTracks()[0]!.addEventListener("ended", () => end(id));
    if (stream.getVideoTracks()[0]!.readyState === "ended") return end(id); // stopped while we were setting up
    void tick();
  } catch (e) {
    stop(stream);
    void api.stopScreen(id).catch(() => {});
    throw e;
  }
}

function end(id: string, tell = true) {
  if (live?.id !== id) return;
  live.stop();
  live = null;
  useStore.setState({ sharingHere: false });
  if (tell) void api.stopScreen(id).catch(() => {});
}

export async function setSharedWith(sessionIds: string[]): Promise<void> {
  if (!live) return;
  if (!sessionIds.length) return end(live.id);
  await api.shareScreen(live.id, sessionIds, useStore.getState().name || "you");
}

export const stopSharing = () => live && end(live.id);

window.addEventListener("pagehide", stopSharing);
