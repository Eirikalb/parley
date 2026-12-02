import { useParticipantAttributes, useRoomContext, useVoiceAssistant } from "@livekit/components-react";
import { LayoutList, Microscope } from "lucide-react";

/**
 * Which mode Parley is in, from the attributes the voice agent publishes:
 * the desk (many sessions, brief) or deep on one session (everything else held).
 * Clicking it while deep steps back to the desk, the same as saying "step back".
 */
export function ModeIndicator() {
  const va = useVoiceAssistant();
  const room = useRoomContext();
  const { attributes } = useParticipantAttributes({ participant: va.agent });
  if (!va.agent || !attributes?.["parley.mode"]) return null;
  const deep = attributes["parley.mode"] === "deep";
  const focus = attributes["parley.focus"] ?? "";
  const held = Number(attributes["parley.held"] ?? 0) || 0;

  if (!deep) {
    return (
      <span className="chip mode-chip" title="Desk mode: brief news across all sessions. Say “let's dig into …” to go deep on one.">
        <LayoutList size={12} /> Desk{held > 0 ? ` · ${held} waiting` : ""}
      </span>
    );
  }
  const stepBack = () =>
    room.localParticipant
      .performRpc({ destinationIdentity: va.agent!.identity, method: "parley.mode", payload: JSON.stringify({ mode: "desk" }) })
      .catch(() => undefined);
  return (
    <button
      className="chip mode-chip mode-deep"
      onClick={stepBack}
      title="Deep mode: Parley is staying on one session and holding everything else. Click, or say “step back”, to return to the desk."
    >
      <Microscope size={12} /> Deep · <span className="mode-focus">{focus}</span>
      {held > 0 ? ` · ${held} held` : ""}
    </button>
  );
}
