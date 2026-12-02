import { Check, ChevronRight, Copy, FilePen } from "lucide-react";
import { useEffect, useState } from "react";
import { copyText } from "../lib/clipboard";
import { duration, foldLabel, type Turn } from "../lib/turns";
import { EventRow } from "./EventRow";
import { ToolIcon } from "./ToolRow";

export function TurnView({ t, sid }: { t: Turn; sid: string }) {
  const [open, setOpen] = useState(false);
  const answer = t.shown.findLast((e) => e.kind === "assistant" || e.kind === "result");
  const kinds = [...new Set(t.folded.filter((e) => e.kind === "tool").map((e) => String(e.data?.tool ?? e.text.split(":")[0])))].slice(0, 6);
  const failed = t.folded.filter((e) => e.data?.state === "error").length;
  const files = t.files.slice(0, 4);
  return (
    <section className="turn">
      {t.user && <EventRow e={t.user} sid={sid} />}
      {t.folded.length > 0 && (
        <div className={`fold${open ? " open" : ""}`}>
          <button className="fold-head" aria-expanded={open} onClick={() => setOpen(!open)}>
            <ChevronRight size={14} aria-hidden />
            {foldLabel(t.tools, t.messages)}
            <span className="fold-icons">
              {kinds.map((k) => (
                <ToolIcon key={k} tool={k} size={12} />
              ))}
            </span>
            {failed > 0 && <span className="trow-fail">{failed} failed</span>}
          </button>
          {open && (
            <div className="fold-body">
              {t.folded.map((e) => (
                <EventRow key={e.id} e={e} sid={sid} />
              ))}
            </div>
          )}
        </div>
      )}
      {t.shown.map((e) => (
        <EventRow key={e.id} e={e} sid={sid} />
      ))}
      {!t.live && (files.length > 0 || answer) && (
        <footer className="turn-foot">
          {files.map((f) => (
            <span className="fchip" key={f.path} title={f.path}>
              <FilePen size={12} aria-hidden /> {f.path.split("/").pop()} <i className="add">+{f.adds}</i> {f.dels > 0 && <i className="del">−{f.dels}</i>}
            </span>
          ))}
          {t.files.length > files.length && <span className="fchip">+{t.files.length - files.length} more</span>}
          {t.user && t.end > t.start && <span>{duration(t.end - t.start)}</span>}
          {answer && <CopyButton text={answer.text} />}
        </footer>
      )}
    </section>
  );
}

function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  useEffect(() => {
    if (!done) return;
    const t = setTimeout(() => setDone(false), 1500);
    return () => clearTimeout(t);
  }, [done]);
  return (
    <button className="copy" aria-label={done ? "Copied" : "Copy answer"} title="Copy answer" onClick={() => void copyText(text).then(setDone)}>
      {done ? <Check size={13} /> : <Copy size={13} />}
    </button>
  );
}

export function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  return <span className="elapsed">{duration(now - since)}</span>;
}
