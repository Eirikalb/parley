import { RoomContext } from "@livekit/components-react";
import { ConnectionState, MediaDeviceFailure, Room, RoomEvent, Track, createLocalAudioTrack, type RemoteParticipant } from "livekit-client";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "./api";
import { earcons } from "./earcons";
import { useStore } from "./store";

type CallState = "idle" | "connecting" | "connected" | "error";

interface Call {
  room: Room;
  state: CallState;
  error: string | null;
  micError: string | null;
  micOn: boolean;
  ptt: boolean;
  quiet: boolean;
  identity: string | null;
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

export const useCall = () => {
  const c = useContext(CallCtx);
  if (!c) throw new Error("useCall outside CallProvider");
  return c;
};

const agentOf = (room: Room): RemoteParticipant | undefined =>
  [...room.remoteParticipants.values()].find((p) => p.isAgent || p.identity.startsWith("agent"));

const MIC_OPTIONS = { echoCancellation: true, noiseSuppression: true, autoGainControl: true };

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
  const room = useMemo(() => new Room({ adaptiveStream: true, dynacast: true }), []);
  const [state, setState] = useState<CallState>("idle");
  const [error, setError] = useState<string | null>(null);
  const [micError, setMicError] = useState<string | null>(null);
  const [micOn, setMicOn] = useState(false);
  const wantMic = useRef(false);
  const opening = useRef<Promise<void> | null>(null);
  const [ptt, setPttState] = useState(localStorage.getItem("parley.ptt") === "on");
  const [quiet, setQuiet] = useState(false);
  const [identity, setIdentity] = useState<string | null>(null);
  const pttRef = useRef(ptt);
  pttRef.current = ptt;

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

  const join = useCallback(async () => {
    const { config, name, room: roomName } = useStore.getState();
    if (!config) return;
    setState("connecting");
    setError(null);
    setMicError(null);
    try {
      const t = await api.token(name || "you", roomName);
      await room.connect(config.livekit_url, t.token);
      setIdentity(t.identity);
      earcons.join();
      setState("connected");
      // After joining, so an unanswered permission prompt can't hold up the call.
      void setMic(!pttRef.current);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setState("error");
    }
  }, [room, setMic]);

  const leave = useCallback(async () => {
    wantMic.current = false;
    await room.disconnect();
    setState("idle");
    setMicOn(false);
  }, [room]);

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
    const onDisc = () => {
      wantMic.current = false;
      setMicOn(false);
      setMicError(null);
      setState("idle");
    };
    room.on(RoomEvent.ParticipantConnected, onJoin);
    room.on(RoomEvent.Disconnected, onDisc);
    return () => {
      room.off(RoomEvent.ParticipantConnected, onJoin);
      room.off(RoomEvent.Disconnected, onDisc);
    };
  }, [room, takeFloor]);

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

  useEffect(() => () => void room.disconnect(), [room]);

  const value: Call = { room, state, error, micError, micOn, ptt, quiet, identity, join, leave, setMic, retryMic, setPtt, toggleQuiet, takeFloor, stopTalking, type };
  return (
    <RoomContext.Provider value={room}>
      <CallCtx.Provider value={value}>{children}</CallCtx.Provider>
    </RoomContext.Provider>
  );
}
