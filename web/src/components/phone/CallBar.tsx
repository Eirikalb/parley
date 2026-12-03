import { RoomAudioRenderer, useMultibandTrackVolume, useParticipantAttributes, useParticipants, useTranscriptions, useVoiceAssistant } from "@livekit/components-react";
import { ArrowUp, BellOff, Hand, Keyboard, Mic, MicOff, MoreHorizontal, PhoneOff, Radio, Square, Sun, Volume2, VolumeX } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api } from "../../lib/api";
import { useCall } from "../../lib/call";
import { earcons } from "../../lib/earcons";
import { useStore } from "../../lib/store";
import { STATE_LABEL } from "../CallDock";

/** The call, always at the bottom, under the thumb. */
export function CallBar() {
  const call = useCall();
  return (
    <div className={`callbar callbar-${call.state}`}>
      <RoomAudioRenderer />
      {call.state === "connected" ? <Live /> : <Idle />}
    </div>
  );
}

function Idle() {
  const call = useCall();
  const hasVoice = useStore((s) => s.config?.has_voice);
  const rejoining = call.link === "rejoining";
  return (
    <div className="callbar-idle">
      {call.error && (
        <div className="callbar-warn" role="alert">
          {call.error}
        </div>
      )}
      {rejoining && (
        <div className="callbar-link warn" role="status">
          <span className="spinner" /> The call dropped. Rejoining…
          <button className="linkish" onClick={call.leave}>
            Hang up
          </button>
        </div>
      )}
      <button className="call-big" onClick={call.join} disabled={call.state === "connecting" || !hasVoice}>
        <Radio size={20} />
        {rejoining ? "Rejoining…" : call.state === "connecting" ? "Connecting…" : "Start call"}
      </button>
      {!hasVoice && <div className="callbar-hint">The host hasn't added a voice key yet.</div>}
    </div>
  );
}

function Live() {
  const call = useCall();
  const va = useVoiceAssistant();
  const bands = useMultibandTrackVolume(va.audioTrack, { bands: 5, loPass: 80, hiPass: 220 });
  const humans = useParticipants().filter((p) => !p.isAgent);
  const { attributes } = useParticipantAttributes({ participant: va.agent });
  const floor = attributes?.["parley.floor"];
  const iHaveFloor = !floor || floor === call.identity;
  const [typing, setTyping] = useState(false);
  const [more, setMore] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [agentLate, setAgentLate] = useState(false);
  useEffect(() => {
    if (va.agent) return setAgentLate(false);
    const t = setTimeout(() => setAgentLate(true), 10000);
    return () => clearTimeout(t);
  }, [va.agent]);

  return (
    <div className="callbar-live">
      <button className="callbar-status" onClick={() => setExpanded(!expanded)} aria-expanded={expanded} aria-label="Show more of the conversation">
        <span className={`orb orb-mini orb-${va.state}`} aria-hidden>
          {bands.map((v, i) => (
            <span key={i} style={{ transform: `scaleY(${Math.max(0.15, Math.min(1, v * 1.6))})` }} />
          ))}
        </span>
        <span className="callbar-text">
          <span className={`state state-${va.state}`}>
            {STATE_LABEL[va.state] ?? va.state}
            {call.quiet && <span className="chip">quiet</span>}
            {humans.length > 1 && <span className="dim"> · {humans.length} on the call</span>}
          </span>
          <Captions agentIdentity={va.agent?.identity} lines={expanded ? 8 : 1} />
        </span>
      </button>

      <LinkStatus />
      {call.audioBlocked && (
        <button className="call-big" onClick={call.startAudio}>
          <Volume2 size={20} /> Tap to hear Parley
        </button>
      )}
      {call.micPaused && (
        <div className="callbar-warn" role="alert">
          Your phone paused the microphone (the screen locked, or another app took it).{" "}
          <button className="linkish" onClick={call.restartMic}>
            Turn it back on
          </button>
        </div>
      )}
      {agentLate && !va.agent && (
        <div className="callbar-warn">
          Parley hasn't joined.{" "}
          <button className="linkish" onClick={() => api.summon(useStore.getState().room)}>
            Call it in
          </button>
        </div>
      )}
      {call.micError && (
        <div className="callbar-warn" role="alert">
          {call.micError}{" "}
          {window.isSecureContext && (
            <button className="linkish" onClick={call.retryMic}>
              Try again
            </button>
          )}
        </div>
      )}
      {typing && <TypeToParley onDone={() => setTyping(false)} />}
      {more && (
        <div className="callbar-more">
          <button className={`more-row${call.ptt ? " on" : ""}`} onClick={() => call.setPtt(!call.ptt)}>
            <Mic size={18} /> {call.ptt ? "Hold to talk is on" : "Hold to talk"}
          </button>
          <button className={`more-row${call.quiet ? " on" : ""}`} onClick={call.toggleQuiet}>
            <BellOff size={18} /> {call.quiet ? "Quiet: routine news held" : "Quiet mode"}
          </button>
          <SoundToggle />
          {"wakeLock" in navigator && (
            <button className={`more-row${call.keepAwake ? " on" : ""}`} onClick={() => call.setKeepAwake(!call.keepAwake)}>
              <Sun size={18} /> {call.keepAwake ? "Screen stays on during calls" : "Keep the screen on (the call works with it off)"}
            </button>
          )}
          {!iHaveFloor && humans.length > 1 && (
            <button className="more-row" onClick={call.takeFloor}>
              <Hand size={18} /> Take the floor
            </button>
          )}
        </div>
      )}

      <div className="callbar-controls">
        <MicButton />
        <button className="cbtn" onClick={call.stopTalking} disabled={va.state !== "speaking"} aria-label="Stop Parley talking">
          <Square size={20} />
          <span>Stop</span>
        </button>
        <button className={`cbtn${typing ? " on" : ""}`} onClick={() => setTyping(!typing)} aria-label="Type to Parley">
          <Keyboard size={20} />
          <span>Type</span>
        </button>
        <button className={`cbtn${more ? " on" : ""}`} onClick={() => setMore(!more)} aria-label="More call settings" aria-expanded={more}>
          <MoreHorizontal size={20} />
          <span>More</span>
        </button>
        <button className="cbtn leave" onClick={call.leave} aria-label="Leave the call">
          <PhoneOff size={20} />
          <span>End</span>
        </button>
      </div>
    </div>
  );
}

/** Open mic: tap to mute. Hold to talk: press and hold, like a walkie-talkie; holding also takes the floor. */
function MicButton() {
  const call = useCall();
  if (!call.ptt)
    return (
      <button className={`cbtn${call.micOn ? " hot" : " off"}`} onClick={() => call.setMic(!call.micOn)} aria-pressed={call.micOn} aria-label={call.micOn ? "Mute" : "Unmute"}>
        {call.micOn ? <Mic size={20} /> : <MicOff size={20} />}
        <span>{call.micOn ? "Mute" : call.micError ? "No mic" : "Unmute"}</span>
      </button>
    );
  const down = (e: React.PointerEvent<HTMLButtonElement>) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    void call.takeFloor();
    void call.setMic(true);
  };
  const up = () => void call.setMic(false);
  return (
    <button
      className={`cbtn hold${call.micOn ? " hot" : ""}`}
      onPointerDown={down}
      onPointerUp={up}
      onPointerCancel={up}
      onContextMenu={(e) => e.preventDefault()}
      aria-label="Hold to talk"
    >
      <Mic size={20} />
      <span>{call.micOn ? "Talking" : "Hold"}</span>
    </button>
  );
}

/** The line, in words: losing it, getting it back. */
function LinkStatus() {
  const { link } = useCall();
  if (link === "reconnecting")
    return (
      <div className="callbar-link warn" role="status">
        <span className="spinner" /> Connection lost. Reconnecting…
      </div>
    );
  if (link === "back")
    return (
      <div className="callbar-link ok" role="status">
        Back on the call.
      </div>
    );
  return null;
}

function SoundToggle() {
  const [sound, setSound] = useState(earcons.enabled);
  return (
    <button
      className={`more-row${sound ? " on" : ""}`}
      onClick={() => {
        earcons.enabled = !sound;
        setSound(!sound);
      }}
    >
      {sound ? <Volume2 size={18} /> : <VolumeX size={18} />} {sound ? "Sounds on" : "Sounds off"}
    </button>
  );
}

function Captions({ agentIdentity, lines }: { agentIdentity?: string; lines: number }) {
  const segments = useTranscriptions();
  const participants = useParticipants();
  const names = useMemo(() => Object.fromEntries(participants.map((p) => [p.identity, p.name || p.identity])), [participants]);
  const last = segments.slice(-lines);
  if (!last.length) return <span className="callbar-cap dim">Ask “what needs me?”</span>;
  return (
    <span className={`callbar-caps${lines > 1 ? " open" : ""}`}>
      {last.map((s) => {
        const mine = s.participantInfo.identity !== agentIdentity;
        return (
          <span key={s.streamInfo.id} className={`callbar-cap${mine ? " cap-user" : ""}`}>
            <b>{mine ? names[s.participantInfo.identity] ?? "You" : "Parley"}</b> {s.text}
          </span>
        );
      })}
    </span>
  );
}

function TypeToParley({ onDone }: { onDone: () => void }) {
  const call = useCall();
  const [text, setText] = useState("");
  return (
    <form
      className="callbar-type"
      onSubmit={(e) => {
        e.preventDefault();
        if (!text.trim()) return;
        void call.type(text.trim());
        setText("");
        onDone();
      }}
    >
      <input autoFocus value={text} onChange={(e) => setText(e.target.value)} placeholder="Type to Parley" aria-label="Type to Parley" enterKeyHint="send" />
      <button className="send" disabled={!text.trim()} aria-label="Send">
        <ArrowUp size={18} />
      </button>
    </form>
  );
}
