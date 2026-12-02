import { memo } from "react";
import type { SessionEvent } from "../types";
import { ToolRow } from "./ToolRow";
import { Markdown } from "./viewer/Markdown";

const KIND_LABEL: Partial<Record<SessionEvent["kind"], string>> = {
  assistant: "Agent",
  result: "Result",
  error: "Error",
  approval: "Approval",
};

export const EventRow = memo(function EventRow({ e, sid }: { e: SessionEvent; sid?: string }) {
  if (e.kind === "tool") return <ToolRow text={e.text} data={e.data ?? {}} sid={sid} />;
  if (e.kind === "note") return <div className="ev ev-note">{e.text}</div>;
  if (e.kind === "user")
    return (
      <div className="ev ev-user">
        <div className="ev-who">{e.by && !e.by.startsWith("parley") ? e.by : "You"}</div>
        <div className="ev-bubble">{e.text}</div>
      </div>
    );
  return (
    <div className={`ev ev-${e.kind}`}>
      <div className="ev-who">{KIND_LABEL[e.kind] ?? e.kind}</div>
      <Markdown className="ev-body" text={e.text} />
    </div>
  );
});
