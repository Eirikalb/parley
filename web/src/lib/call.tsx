import { RoomContext } from "@livekit/components-react";
import { ConnectionState, Room, RoomEvent, type RemoteParticipant } from "livekit-client";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "./api";
import { earcons } from "./earcons";
import { useStore } from "./store";

type CallState = "idle" | "connecting" | "connected" | "error";

interface Call {
  room: Room;
  state: CallState;
  error: string | null;
  micOn: boolean;
  ptt: boolean;
  quiet: boolean;
  identity: string | null;
  join: () => Promise<void>;
  leave: () => Promise<void>;
  setMic: (on: boolean) => Promise<void>;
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

/**
 * The call lives above everything else in the tree, so nothing you click
 * (switching sessions, opening a diff) can end it. People hated voice agents
 * that hung up when they looked at something else.
 */
export function CallProvider({ children }: { children: ReactNode }) {
  const room = useMemo(() => new Room({ adaptiveStream: true, dynacast: true }), []);
  const [state, setState] = useState<CallState>("idle");
  const [error, setError] = useState<string | null>(null);
  const [micOn, setMicOn] = useState(false);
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

  const setMic = useCallback(
    async (on: boolean) => {
      await room.localParticipant.setMicrophoneEnabled(on, { echoCancellation: true, noiseSuppression: true, autoGainControl: true });
      setMicOn(on);
    },
    [room],
  );

  const takeFloor = useCallback(async () => {
    await rpc("parley.floor");
  }, [rpc]);

  const join = useCallback(async () => {
    const { config, name, room: roomName } = useStore.getState();
    if (!config) return;
    setState("connecting");
    setError(null);
    try {
      const t = await api.token(name || "you", roomName);
      await room.connect(config.livekit_url, t.token);
      setIdentity(t.identity);
      try {
        await setMic(!pttRef.current);
      } catch {
        // No microphone permission: stay on the call and listen. Typing still works.
        setError("Microphone blocked: you can listen, but Parley can't hear you. Allow the mic and rejoin.");
      }
      earcons.join();
      setState("connected");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setState("error");
    }
  }, [room, setMic]);

  const leave = useCallback(async () => {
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
    const onDisc = () => setState("idle");
    room.on(RoomEvent.ParticipantConnected, onJoin);
    room.on(RoomEvent.Disconnected, onDisc);
    return () => {
      room.off(RoomEvent.ParticipantConnected, onJoin);
      room.off(RoomEvent.Disconnected, onDisc);
    };
  }, [room, takeFloor]);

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

  const value: Call = { room, state, error, micOn, ptt, quiet, identity, join, leave, setMic, setPtt, toggleQuiet, takeFloor, stopTalking, type };
  return (
    <RoomContext.Provider value={room}>
      <CallCtx.Provider value={value}>{children}</CallCtx.Provider>
    </RoomContext.Provider>
  );
}
