import { RoomContext } from "@livekit/components-react";
import {
  ConnectionState,
  DisconnectReason,
  MediaDeviceFailure,
  Room,
  RoomEvent,
  Track,
  createLocalAudioTrack,
  type LocalTrackPublication,
  type RemoteParticipant,
} from "livekit-client";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "./api";
import { earcons } from "./earcons";
import { keepAlive } from "./keepalive";
import { useStore } from "./store";

type CallState = "idle" | "connecting" | "connected" | "error";
/**
 * How the line is holding up, said on screen. Phones lose the network, lock,
 * and switch apps; the call should come back by itself and say so.
 * - reconnecting: LiveKit is resuming the same call (seconds)
 * - rejoining: the call dropped; joining again until it works or you hang up
 * - back: it recovered (shown briefly)
 */
export type CallLink = "ok" | "reconnecting" | "rejoining" | "back";

interface Call {
  room: Room;
  state: CallState;
  error: string | null;
  micError: string | null;
  micOn: boolean;
  ptt: boolean;
  quiet: boolean;
  identity: string | null;
  link: CallLink;
  /** The browser won't play Parley's voice until you tap (iOS after a lock, autoplay rules). */
  audioBlocked: boolean;
  startAudio: () => Promise<void>;
  /** The phone itself paused the mic: screen locked, another app took it, a Bluetooth switch. */
  micPaused: boolean;
  restartMic: () => Promise<void>;
  /** Keep the screen on during a call (phones only). */
  keepAwake: boolean;
  setKeepAwake: (on: boolean) => void;
  join: () => Promise<void>;
  leave: () => Promise<void>;
  setMic: (on: boolean) => Promise<void>;
  retryMic: () => Promise<void>;
  setPtt: (on: boolean) => void;
  toggleQuiet: () => Promise<void>;
  takeFloor: () => Promise<void>;
  stopTalking: () => Promise<void>;
  type: (text: string) => Promise<void>;
}

const CallCtx = createContext<Call | null>(null);

/** Reload into a new version of Parley, on purpose: no "Leave site?" prompt for that. */
export function reloadForUpdate() {
  reloading = true;
  location.reload();
}
let reloading = false;

export const useCall = () => {
  const c = useContext(CallCtx);
  if (!c) throw new Error("useCall outside CallProvider");
  return c;
};

const agentOf = (room: Room): RemoteParticipant | undefined =>
  [...room.remoteParticipants.values()].find((p) => p.isAgent || p.identity.startsWith("agent"));

const MIC_OPTIONS = { echoCancellation: true, noiseSuppression: true, autoGainControl: true };
const touch = typeof matchMedia !== "undefined" && matchMedia("(pointer: coarse)").matches;
/** Drops we rejoin after. Hanging up, being removed, or joining twice as the same person are final. */
/**
 * LiveKit's connect() can hang for good after LiveKit itself went away mid-attempt (a restart after
 * a merge, say): it logs "disconnected" but never settles. Give each attempt a deadline instead.
 */
const CONNECT_DEADLINE_MS = 20000;
async function connectWithin(room: Room, url: string, token: string) {
  let timer: number | undefined;
  const deadline = new Promise<never>((_, reject) => {
    timer = window.setTimeout(() => reject(new Error("LiveKit didn't answer in time.")), CONNECT_DEADLINE_MS);
  });
  try {
    await Promise.race([room.connect(url, token), deadline]);
  } finally {
    clearTimeout(timer);
  }
}
const FINAL = new Set<DisconnectReason | undefined>([DisconnectReason.CLIENT_INITIATED, DisconnectReason.DUPLICATE_IDENTITY, DisconnectReason.PARTICIPANT_REMOVED]);

/** What went wrong with the mic, and what the person can do about it. */
function micProblem(e: unknown): string {
  if (!window.isSecureContext) return "Browsers only allow the microphone over https or on the host's own machine. You can still listen and type.";
  switch (MediaDeviceFailure.getFailure(e)) {
    case MediaDeviceFailure.PermissionDenied:
      return "Microphone blocked. Allow it in this site's settings and in your system's privacy settings. Embedded browser panes may never allow it; open this page in Chrome or Safari instead.";
    case MediaDeviceFailure.NotFound:
      return "No microphone found. Plug one in or pick one in your system's sound settings.";
    case MediaDeviceFailure.DeviceInUse:
      return "The microphone couldn't start. Another app may be using it.";
    default:
      return `Microphone failed: ${e instanceof Error ? e.message : String(e)}`;
  }
}

/**
 * The call lives above everything else in the tree, so nothing you click
 * (switching sessions, opening a diff) can end it. People hated voice agents
 * that hung up when they looked at something else.
 */
export function CallProvider({ children }: { children: ReactNode }) {
  // Not LiveKit's own disconnect-on-leave: it hangs up on `beforeunload`, before you get to answer
  // "Leave site?" (Android's back button). We hang up on `pagehide`, when the page is really going.
  const room = useMemo(() => new Room({ adaptiveStream: true, dynacast: true, disconnectOnPageLeave: false }), []);
  const [state, setState] = useState<CallState>("idle");
  const [error, setError] = useState<string | null>(null);
  const [micError, setMicError] = useState<string | null>(null);
  const [micOn, setMicOn] = useState(false);
  const wantMic = useRef(false);
  const opening = useRef<Promise<void> | null>(null);
  const [ptt, setPttState] = useState(localStorage.getItem("parley.ptt") === "on");
  const [quiet, setQuiet] = useState(false);
  const [identity, setIdentity] = useState<string | null>(null);
  const [link, setLink] = useState<CallLink>("ok");
  const [audioBlocked, setAudioBlocked] = useState(false);
  const [micPaused, setMicPaused] = useState(false);
  // Off by default: the call carries on with the screen off (see keepalive.ts), and a screen kept on
  // in a pocket drains the battery and takes stray taps. On for watching diffs during a call.
  const [keepAwake, setKeepAwakeState] = useState(localStorage.getItem("parley.awake") === "on" && touch);
  const pttRef = useRef(ptt);
  pttRef.current = ptt;
  // You meant to be on the call: set by Start call, cleared only by hanging up.
  const wantCall = useRef(false);
  const retry = useRef<{ timer: number | undefined; attempt: number }>({ timer: undefined, attempt: 0 });
  // Set while we drop a failed attempt ourselves: that "disconnect" isn't you hanging up.
  const abandoning = useRef(false);

  const rpc = useCallback(
    async (method: string, payload = "{}") => {
      const agent = agentOf(room);
      if (!agent) return null;
      try {
        return await room.localParticipant.performRpc({ destinationIdentity: agent.identity, method, payload });
      } catch {
        return null;
      }
    },
    [room],
  );

  // Capture before publishing. setMicrophoneEnabled reserves the publication first, and
  // when capture is denied that leaves the room unable to publish the mic on a retry.
  const openMic = useCallback(() => {
    opening.current ??= (async () => {
      const track = await createLocalAudioTrack(MIC_OPTIONS);
      // Muted, released Space or left while the permission prompt was open.
      if (!wantMic.current || room.state !== ConnectionState.Connected) return track.stop();
      try {
        await room.localParticipant.publishTrack(track, { source: Track.Source.Microphone });
      } catch (e) {
        track.stop();
        throw e;
      }
    })().finally(() => {
      opening.current = null;
    });
    return opening.current;
  }, [room]);

  const setMic = useCallback(
    async (on: boolean) => {
      wantMic.current = on;
      const me = room.localParticipant;
      try {
        if (!on) await me.setMicrophoneEnabled(false);
        else if (me.getTrackPublication(Track.Source.Microphone)) await me.setMicrophoneEnabled(true);
        else await openMic();
        if (on && !wantMic.current) await me.setMicrophoneEnabled(false);
        if (on) setMicError(null);
      } catch (e) {
        // No microphone: stay on the call and listen. Typing still works.
        if (on && room.state === ConnectionState.Connected) setMicError(micProblem(e));
      }
      setMicOn(me.isMicrophoneEnabled);
    },
    [room, openMic],
  );

  const retryMic = useCallback(async () => {
    await setMic(true);
    if (pttRef.current) await setMic(false); // only checking access; Space opens the mic
  }, [setMic]);

  const takeFloor = useCallback(async () => {
    await rpc("parley.floor");
  }, [rpc]);

  /** Get into the room. `rejoin` keeps the mic as it was and says "back" instead of chiming. */
  const connect = useCallback(
    async (rejoin: boolean) => {
      const { config, name, room: roomName } = useStore.getState();
      if (!config) return;
      const micWas = rejoin ? wantMic.current : !pttRef.current;
      setState("connecting");
      setError(null);
      setMicError(null);
      try {
        const t = await api.token(name || "you", roomName);
        if (!wantCall.current) return; // hung up while the token was on its way
        await connectWithin(room, config.livekit_url, t.token);
        setIdentity(t.identity);
        retry.current.attempt = 0;
        if (rejoin) setLink("back");
        else earcons.join();
        setState("connected");
        setAudioBlocked(!room.canPlaybackAudio);
        // After joining, so an unanswered permission prompt can't hold up the call.
        void setMic(micWas && !pttRef.current);
      } catch (e) {
        if (room.state !== ConnectionState.Disconnected) {
          abandoning.current = true; // drop the half-open attempt, so the next one starts clean
          await room.disconnect().catch(() => {});
          window.setTimeout(() => (abandoning.current = false)); // after its Disconnected event
        }
        if (rejoin && wantCall.current) return scheduleRejoin.current();
        wantCall.current = false;
        setError(e instanceof Error ? e.message : String(e));
        setState("error");
      }
    },
    [room, setMic],
  );

  // Rejoin with backoff: 1, 2, 4, 8, then every 15 s. A hidden page waits until it's back in front.
  const scheduleRejoin = useRef<() => void>(() => {});
  scheduleRejoin.current = () => {
    if (!wantCall.current) return;
    setLink("rejoining");
    setState("connecting");
    clearTimeout(retry.current.timer);
    const wait = Math.min(15000, 1000 * 2 ** retry.current.attempt++);
    retry.current.timer = window.setTimeout(() => {
      if (document.visibilityState === "hidden") return; // resumed by the visibility listener
      void connect(true);
    }, wait);
  };

  const join = useCallback(async () => {
    // iOS only lets audio start inside the tap itself, so unlock playback before anything awaits.
    void room.startAudio().catch(() => {});
    earcons.unlock();
    keepAlive.start(); // keeps the call running with the screen off

    wantCall.current = true;
    retry.current.attempt = 0;
    setLink("ok");
    await connect(false);
  }, [room, connect]);

  const leave = useCallback(async () => {
    wantCall.current = false;
    wantMic.current = false;
    keepAlive.stop();
    clearTimeout(retry.current.timer);
    setLink("ok");
    await room.disconnect();
    setState("idle");
    setMicOn(false);
  }, [room]);

  const startAudio = useCallback(async () => {
    await room.startAudio().catch(() => {});
    setAudioBlocked(!room.canPlaybackAudio);
  }, [room]);

  // The OS can pause the mic under us (lock screen, a phone call, Siri). Say so, and pick it back up.
  const watchMic = useCallback((mst: MediaStreamTrack | undefined) => {
    if (!mst) return;
    mst.addEventListener("mute", () => setMicPaused(true));
    mst.addEventListener("unmute", () => setMicPaused(false));
    mst.addEventListener("ended", () => setMicPaused(true));
  }, []);

  const restartMic = useCallback(async () => {
    const pub = room.localParticipant.getTrackPublication(Track.Source.Microphone);
    try {
      await pub?.audioTrack?.restartTrack(MIC_OPTIONS);
      watchMic(pub?.audioTrack?.mediaStreamTrack); // a new track underneath: watch it too
      setMicPaused(false);
    } catch (e) {
      setMicError(micProblem(e));
    }
  }, [room, watchMic]);

  const setKeepAwake = useCallback((on: boolean) => {
    localStorage.setItem("parley.awake", on ? "on" : "off");
    setKeepAwakeState(on);
  }, []);

  const setPtt = useCallback(
    (on: boolean) => {
      localStorage.setItem("parley.ptt", on ? "on" : "off");
      setPttState(on);
      if (room.state === ConnectionState.Connected) void setMic(!on);
    },
    [room, setMic],
  );

  const toggleQuiet = useCallback(async () => {
    const res = await rpc("parley.quiet", JSON.stringify({ on: !quiet }));
    setQuiet(res ? JSON.parse(res).quiet : !quiet);
  }, [rpc, quiet]);

  const stopTalking = useCallback(async () => {
    await rpc("parley.interrupt");
  }, [rpc]);

  // Typing to Parley: the agent treats lk.chat text like speech from whoever has the floor.
  const type = useCallback(
    async (text: string) => {
      await takeFloor();
      await room.localParticipant.sendText(text, { topic: "lk.chat" });
    },
    [room, takeFloor],
  );

  // When the agent arrives after us, claim the floor if nobody else is talking to it.
  useEffect(() => {
    const onJoin = (p: RemoteParticipant) => {
      if (p.isAgent && room.remoteParticipants.size <= 1) void takeFloor();
    };
    const onDisc = (reason?: DisconnectReason) => {
      if (abandoning.current) return;
      setMicOn(false);
      setMicError(null);
      setMicPaused(false);
      if (wantCall.current && !FINAL.has(reason)) return scheduleRejoin.current();
      keepAlive.stop();
      wantCall.current = false;
      wantMic.current = false;
      setLink("ok");
      setState("idle");
    };
    const onReconnecting = () => setLink("reconnecting");
    const onReconnected = () => setLink("back");
    const onPlayback = () => setAudioBlocked(!room.canPlaybackAudio);
    const onPublished = (pub: LocalTrackPublication) => {
      if (pub.source === Track.Source.Microphone) watchMic(pub.track?.mediaStreamTrack);
    };
    room.on(RoomEvent.ParticipantConnected, onJoin);
    room.on(RoomEvent.Disconnected, onDisc);
    room.on(RoomEvent.Reconnecting, onReconnecting);
    room.on(RoomEvent.SignalReconnecting, onReconnecting);
    room.on(RoomEvent.Reconnected, onReconnected);
    room.on(RoomEvent.AudioPlaybackStatusChanged, onPlayback);
    room.on(RoomEvent.LocalTrackPublished, onPublished);
    return () => {
      room.off(RoomEvent.ParticipantConnected, onJoin);
      room.off(RoomEvent.Disconnected, onDisc);
      room.off(RoomEvent.Reconnecting, onReconnecting);
      room.off(RoomEvent.SignalReconnecting, onReconnecting);
      room.off(RoomEvent.Reconnected, onReconnected);
      room.off(RoomEvent.AudioPlaybackStatusChanged, onPlayback);
      room.off(RoomEvent.LocalTrackPublished, onPublished);
    };
  }, [room, takeFloor, watchMic]);

  // "Back" is news for a moment, then it's just a call again.
  useEffect(() => {
    if (link !== "back") return;
    const t = setTimeout(() => setLink("ok"), 3500);
    return () => clearTimeout(t);
  }, [link]);

  // Coming back to the page (unlocking the phone, switching back from another app, the network
  // returning): rejoin now instead of waiting out the backoff, and check the mic and speaker.
  useEffect(() => {
    const resume = () => {
      if (document.visibilityState !== "visible" || !wantCall.current) return;
      keepAlive.resume();
      if (room.state === ConnectionState.Disconnected) {
        retry.current.attempt = 0;
        clearTimeout(retry.current.timer);
        setLink("rejoining");
        void connect(true);
      }
      setAudioBlocked(!room.canPlaybackAudio);
      const mst = room.localParticipant.getTrackPublication(Track.Source.Microphone)?.track?.mediaStreamTrack;
      if (mst) setMicPaused(mst.muted || mst.readyState === "ended");
    };
    document.addEventListener("visibilitychange", resume);
    window.addEventListener("online", resume);
    window.addEventListener("pageshow", resume);
    return () => {
      document.removeEventListener("visibilitychange", resume);
      window.removeEventListener("online", resume);
      window.removeEventListener("pageshow", resume);
    };
  }, [room, connect]);

  // Android's back button on the list, a reload, or closing the tab would end the call: ask first.
  useEffect(() => {
    if (state !== "connected" && link !== "rejoining") return;
    const ask = (e: BeforeUnloadEvent) => {
      if (reloading) return;
      e.preventDefault();
      e.returnValue = ""; // older Chrome needs this to show the prompt
    };
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, [state, link]);
  useEffect(() => {
    const gone = () => {
      wantCall.current = false;
      clearTimeout(retry.current.timer);
      void room.disconnect();
    };
    window.addEventListener("pagehide", gone);
    return () => window.removeEventListener("pagehide", gone);
  }, [room]);

  // Keep the screen on while on a call, so it doesn't lock (and pause the mic) mid-sentence.
  useEffect(() => {
    if (state !== "connected" || !keepAwake || !("wakeLock" in navigator)) return;
    let lock: WakeLockSentinel | null = null;
    let gone = false;
    const grab = async () => {
      if (document.visibilityState !== "visible" || (lock && !lock.released)) return;
      try {
        const l = await navigator.wakeLock.request("screen");
        if (gone) void l.release();
        else lock = l;
      } catch {
        /* low battery mode, or not allowed: the screen may lock */
      }
    };
    void grab();
    document.addEventListener("visibilitychange", grab);
    return () => {
      gone = true;
      document.removeEventListener("visibilitychange", grab);
      void lock?.release();
    };
  }, [state, keepAwake]);

  // Lock screen, notification and headset controls. The call shows as media that's playing.
  // The keep-alive never stops, so Android always sees "playing" and its button (on the
  // notification, the lock screen, a headset) always sends pause: pause toggles the mic.
  useEffect(() => {
    const ms = navigator.mediaSession;
    if (!ms) return;
    const on = state === "connected";
    const toggle = () => void setMic(!room.localParticipant.isMicrophoneEnabled);
    const handlers: [string, MediaSessionActionHandler | null][] = [
      ["togglemicrophone", on ? toggle : null],
      ["play", on ? () => void setMic(true) : null],
      ["pause", on ? toggle : null],
      ["stop", on ? () => void leave() : null],
      ["hangup", on ? () => void leave() : null],
    ];
    for (const [action, fn] of handlers) {
      try {
        ms.setActionHandler(action as MediaSessionAction, fn);
      } catch {
        /* this browser doesn't know that action */
      }
    }
    if (state === "idle") ms.metadata = null;
  }, [state, room, setMic, leave]);
  useEffect(() => {
    const ms = navigator.mediaSession as (MediaSession & { setMicrophoneActive?: (on: boolean) => void }) | undefined;
    try {
      ms?.setMicrophoneActive?.(micOn);
    } catch {
      /* not supported */
    }
    if (!ms || state !== "connected" || typeof MediaMetadata === "undefined") return;
    ms.playbackState = "playing";
    ms.metadata = new MediaMetadata({
      title: micOn ? "On a call with Parley" : "On a call with Parley · muted",
      artist: micOn ? "Pause button mutes" : "Pause button unmutes",
      artwork: [{ src: "/icon-512.png", sizes: "512x512", type: "image/png" }],
    });
  }, [micOn, state]);

  // Recover as soon as the mic is allowed in browser settings, without rejoining.
  useEffect(() => {
    if (!micError || !navigator.permissions) return;
    let status: PermissionStatus | undefined;
    let gone = false;
    const onChange = () => {
      if (status?.state !== "granted" || room.state !== ConnectionState.Connected) return;
      if (pttRef.current) setMicError(null);
      else if (wantMic.current) void setMic(true);
    };
    navigator.permissions
      .query({ name: "microphone" as PermissionName })
      .then((s) => {
        if (gone) return;
        status = s;
        s.addEventListener("change", onChange);
      })
      .catch(() => {}); // Not every browser can be asked; "Try again" still works.
    return () => {
      gone = true;
      status?.removeEventListener("change", onChange);
    };
  }, [micError, room, setMic]);

  // Push to talk: hold Space. Holding it also takes the floor.
  useEffect(() => {
    const typing = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      return !!t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable);
    };
    const down = (e: KeyboardEvent) => {
      if (room.state !== ConnectionState.Connected || typing(e)) return;
      if (e.code === "Escape") void stopTalking();
      if (e.code === "Space" && pttRef.current && !e.repeat) {
        e.preventDefault();
        void takeFloor();
        void setMic(true);
      }
    };
    const up = (e: KeyboardEvent) => {
      if (e.code === "Space" && pttRef.current && room.state === ConnectionState.Connected && !typing(e)) {
        e.preventDefault();
        void setMic(false);
      }
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
    };
  }, [room, setMic, stopTalking, takeFloor]);

  useEffect(
    () => () => {
      wantCall.current = false;
      clearTimeout(retry.current.timer);
      void room.disconnect();
    },
    [room],
  );

  const value: Call = {
    room,
    state,
    error,
    micError,
    micOn,
    ptt,
    quiet,
    identity,
    link,
    audioBlocked,
    startAudio,
    micPaused,
    restartMic,
    keepAwake,
    setKeepAwake,
    join,
    leave,
    setMic,
    retryMic,
    setPtt,
    toggleQuiet,
    takeFloor,
    stopTalking,
    type,
  };
  return (
    <RoomContext.Provider value={room}>
      <CallCtx.Provider value={value}>{children}</CallCtx.Provider>
    </RoomContext.Provider>
  );
}
