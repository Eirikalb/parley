import {
  RoomAudioRenderer,
  useMultibandTrackVolume,
  useParticipantAttributes,
  useParticipants,
  useTranscriptions,
  useVoiceAssistant,
} from "@livekit/components-react";
import { BellOff, Hand, Mic, MicOff, PhoneOff, Radio, Square, Volume2, VolumeX } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import { useCall } from "../lib/call";
import { earcons } from "../lib/earcons";
import { useStore } from "../lib/store";
import { ModeIndicator } from "./ModeIndicator";
import { Avatar, Kbd } from "./ui";

export const STATE_LABEL: Record<string, string> = {
  disconnected: "Waiting for Parley…",
  connecting: "Waiting for Parley…",
  "pre-connect-buffering": "Connecting…",
  initializing: "Parley is joining…",
  listening: "Listening",
  thinking: "Thinking",
  speaking: "Speaking",
  failed: "Parley could not join",
};

export function CallDock() {
  const call = useCall();
  const config = useStore((s) => s.config);
  if (!config) return null;
  return (
    <div className={`dock dock-${call.state}`}>
      <RoomAudioRenderer />
      {call.state === "connected" ? <Live /> : <Idle />}
    </div>
  );
}

function Idle() {
  const call = useCall();
  const hasVoice = useStore((s) => s.config?.has_voice);
  return (
    <div className="dock-idle">
      <button className="call-btn" onClick={call.join} disabled={call.state === "connecting" || !hasVoice}>
        <span className="call-glyph">
          <Radio size={18} />
        </span>
        {call.link === "rejoining" ? "Rejoining…" : call.state === "connecting" ? "Connecting…" : "Start call"}
      </button>
      <div className="dock-hint">
        {call.link === "rejoining" ? (
          <span className="err">
            The call dropped. Rejoining…{" "}
            <button className="linkish" onClick={call.leave}>
              Hang up
            </button>
          </span>
        ) : !hasVoice ? (
          "Add a Gemini key to talk to Parley."
        ) : call.error ? (
          <span className="err">{call.error}</span>
        ) : (
          <>
            Ask <i>“what needs me?”</i> · <Kbd>Esc</Kbd> stops it talking · calls survive clicking around
          </>
        )}
      </div>
    </div>
  );
}

function Live() {
  const call = useCall();
  const va = useVoiceAssistant();
  const bands = useMultibandTrackVolume(va.audioTrack, { bands: 9, loPass: 80, hiPass: 220 });
  const participants = useParticipants();
  const humans = participants.filter((p) => !p.isAgent);
  const { attributes } = useParticipantAttributes({ participant: va.agent });
  const floor = attributes?.["parley.floor"];
  const floorName = humans.find((p) => p.identity === floor)?.name;
  const iHaveFloor = !floor || floor === call.identity;
  const [sound, setSound] = useState(earcons.enabled);
  const [agentLate, setAgentLate] = useState(false);
  useEffect(() => {
    if (va.agent) return setAgentLate(false);
    const t = setTimeout(() => setAgentLate(true), 10000);
    return () => clearTimeout(t);
  }, [va.agent]);

  return (
    <div className="dock-live">
      <div className={`orb orb-${va.state}`} title={STATE_LABEL[va.state] ?? va.state}>
        {bands.map((v, i) => (
          <span key={i} style={{ transform: `scaleY(${Math.max(0.12, Math.min(1, v * 1.6))})` }} />
        ))}
      </div>
      <div className="dock-mid">
        <div className="dock-status">
          <span className={`state state-${va.state}`}>{STATE_LABEL[va.state] ?? va.state}</span>
          {floorName && humans.length > 1 && <span className="dim">· talking with {floorName}</span>}
          <ModeIndicator />
          {call.quiet && <span className="chip">quiet</span>}
        </div>
        {agentLate && !va.agent && (
          <div className="captions warn">
            Parley hasn't joined.{" "}
            <button className="linkish" onClick={() => api.summon(useStore.getState().room)}>
              Call it in
            </button>{" "}
            or check the terminal where you ran parley up.
          </div>
        )}
        {call.error && <div className="captions warn">{call.error}</div>}
        {call.link === "reconnecting" && <div className="captions warn">Connection lost. Reconnecting…</div>}
        {call.link === "back" && <div className="captions ok">Back on the call.</div>}
        {call.audioBlocked && (
          <div className="captions warn">
            The browser is holding Parley's voice.{" "}
            <button className="linkish" onClick={call.startAudio}>
              Turn sound on
            </button>
          </div>
        )}
        {call.micPaused && (
          <div className="captions warn">
            The microphone was paused by the system.{" "}
            <button className="linkish" onClick={call.restartMic}>
              Turn it back on
            </button>
          </div>
        )}
        {call.micError && (
          <div className="captions warn" role="alert">
            {call.micError}{" "}
            {window.isSecureContext && (
              <button className="linkish" onClick={call.retryMic}>
                Try again
              </button>
            )}
          </div>
        )}
        <Captions agentIdentity={va.agent?.identity} />
        <TypeToParley />
      </div>
      <div className="dock-people">
        {humans.map((p) => (
          <span key={p.identity} className={`person${p.isSpeaking ? " speaking" : ""}${p.identity === floor ? " floor" : ""}`}>
            <Avatar name={p.name || p.identity} size={26} ring={p.isSpeaking} />
          </span>
        ))}
      </div>
      <div className="dock-controls">
        {!iHaveFloor && humans.length > 1 && (
          <button className="ctl" onClick={call.takeFloor} title="Make Parley listen to you">
            <Hand size={16} />
            <span>Take floor</span>
          </button>
        )}
        {call.ptt ? (
          <button className={`ctl${call.micOn ? " hot" : ""}`} onClick={() => call.setPtt(false)} title="Push to talk is on: hold Space. Click for open mic.">
            {call.micOn ? <Mic size={16} /> : <MicOff size={16} />}
            <span>
              Hold <Kbd>Space</Kbd>
            </span>
          </button>
        ) : (
          <button className={`ctl${call.micOn ? "" : " off"}`} onClick={() => call.setMic(!call.micOn)} title="Mute or unmute">
            {call.micOn ? <Mic size={16} /> : <MicOff size={16} />}
            <span>{call.micOn ? "Mic on" : call.micError ? "No mic" : "Muted"}</span>
          </button>
        )}
        <button className="ctl" onClick={() => call.setPtt(!call.ptt)} title="Switch between open mic and push to talk">
          <span className="ctl-small">{call.ptt ? "PTT" : "Open"}</span>
        </button>
        <button className="ctl" onClick={call.stopTalking} title="Stop Parley talking without ending the call (Esc)" disabled={va.state !== "speaking"}>
          <Square size={14} />
          <span>Stop</span>
        </button>
        <button className={`ctl${call.quiet ? " on" : ""}`} onClick={call.toggleQuiet} title="Hold routine updates; approvals and blockers still come through">
          <BellOff size={16} />
        </button>
        <button
          className="ctl"
          onClick={() => {
            earcons.enabled = !sound;
            setSound(!sound);
          }}
          title="Sounds for done, needs-you and working"
        >
          {sound ? <Volume2 size={16} /> : <VolumeX size={16} />}
        </button>
        <button className="ctl leave" onClick={call.leave} title="Leave the call">
          <PhoneOff size={16} />
        </button>
      </div>
    </div>
  );
}

function Captions({ agentIdentity }: { agentIdentity?: string }) {
  const segments = useTranscriptions();
  const participants = useParticipants();
  const names = useMemo(() => Object.fromEntries(participants.map((p) => [p.identity, p.name || p.identity])), [participants]);
  const last = segments.slice(-2);
  if (!last.length) return <div className="captions dim">Captions appear here.</div>;
  return (
    <div className="captions">
      {last.map((s) => {
        const mine = s.participantInfo.identity !== agentIdentity;
        return (
          <div key={s.streamInfo.id} className={`cap${mine ? " cap-user" : ""}`}>
            <b>{mine ? names[s.participantInfo.identity] ?? "You" : "Parley"}</b> {s.text}
          </div>
        );
      })}
    </div>
  );
}

function TypeToParley() {
  const call = useCall();
  const [text, setText] = useState("");
  return (
    <form
      className="type-to"
      onSubmit={(e) => {
        e.preventDefault();
        if (!text.trim()) return;
        void call.type(text.trim());
        setText("");
      }}
    >
      <input value={text} onChange={(e) => setText(e.target.value)} placeholder="…or type to Parley" aria-label="Type to Parley" />
    </form>
  );
}
