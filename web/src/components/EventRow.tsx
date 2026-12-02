import { Terminal } from "lucide-react";
import { memo, useState } from "react";
import type { Attachment, SessionEvent } from "../types";
import { AttachmentChip } from "./Attach";
import { Markdown } from "./viewer/Markdown";

const KIND_LABEL: Partial<Record<SessionEvent["kind"], string>> = {
  assistant: "Agent",
  result: "Result",
  error: "Error",
  approval: "Approval",
};

export const EventRow = memo(function EventRow({ e }: { e: SessionEvent }) {
  const [open, setOpen] = useState(false);
  if (e.kind === "tool")
    return (
      <button className={`ev ev-tool${open ? " open" : ""}`} aria-expanded={open} title={open ? undefined : e.text} onClick={() => setOpen(!open)}>
        <Terminal size={12} />
        <span className="mono">{e.text}</span>
      </button>
    );
  if (e.kind === "note") return <div className="ev ev-note">{e.text}</div>;
  if (e.kind === "user")
    return (
      <div className="ev ev-user">
        <div className="ev-who">{e.by && !e.by.startsWith("parley") ? e.by : "You"}</div>
        {Array.isArray(e.data?.attachments) && (
          <div className="att-tray">
            {(e.data.attachments as Attachment[]).map((a) => (
              <AttachmentChip key={a.id} a={a} />
            ))}
          </div>
        )}
        {e.text && <div className="ev-bubble">{e.text}</div>}
      </div>
    );
  return (
    <div className={`ev ev-${e.kind}`}>
      <div className="ev-who">{KIND_LABEL[e.kind] ?? e.kind}</div>
      <Markdown className="ev-body" text={e.text} />
    </div>
  );
});
