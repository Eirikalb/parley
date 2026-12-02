import { Check, Columns2, Copy, Maximize2, Minimize2, MonitorUp, WrapText } from "lucide-react";
import { useState, type ReactNode } from "react";
import { copyText } from "../lib/clipboard";
import { ago } from "../lib/format";
import { langOf, langOfPath } from "../lib/lang";
import { usePrefs } from "../lib/prefs";
import type { Artifact } from "../types";
import { EventRow } from "./EventRow";
import { Empty } from "./ui";
import { CodeView } from "./viewer/CodeView";
import { DiffView, useNarrow } from "./viewer/DiffView";
import { openLightbox } from "./viewer/Lightbox";
import { Markdown } from "./viewer/Markdown";
import { PrView, type PrTab } from "./viewer/PrView";

export function ArtifactView({ artifact }: { artifact: Artifact | null }) {
  if (!artifact)
    return (
      <div className="screen">
        <Empty icon={<MonitorUp size={22} />} title="Nothing on screen yet">
          Ask Parley to “show me the diff” or “put the last message up”. It shows things here instead of reading them aloud.
        </Empty>
      </div>
    );
  // Keyed, so a new artifact starts at the top with nothing folded or toggled from the last one.
  return <Screen key={artifact.id} a={artifact} />;
}

type Mode = "rendered" | "source";
const CUT = "\n… (truncated)";

function Screen({ a }: { a: Artifact }) {
  const [mode, setMode] = useState<Mode>("rendered");
  const [prTab, setPrTab] = useState<PrTab>("overview");
  const { wrap, split: wantsSplit, wide, toggle } = usePrefs();
  const split = !useNarrow() && wantsSplit;

  const isFile = a.kind === "file";
  const cut = isFile && a.content.endsWith(CUT);
  const text = cut ? a.content.slice(0, -CUT.length) : a.content;
  const isMedia = isFile && !text && (a.assets?.length ?? 0) > 0;
  const isDiff = a.language === "diff" && !(a.pr && prTab === "overview");
  const isDoc = /^(markdown|md|mdx)$/i.test(a.language);
  const isSvg = a.language.toLowerCase() === "svg";
  const events = a.events ?? [];
  const isEvents = a.kind === "transcript" && events.length > 0;
  const rendered = isMedia || (!!a.pr && prTab === "overview") || (isDoc || isSvg || isEvents) && mode === "rendered";
  // The server's one-line answers, like "(No such file: x)".
  const isNote = a.language === "text" && /^\([^\n]*\)$/.test(text);

  let body: ReactNode;
  if (isNote) body = <p className="dim">{text.slice(1, -1)}</p>;
  else if (isMedia) body = <Media src={`/api/artifacts/${a.id}/assets/0`} kind={a.language} title={a.title} />;
  else if (a.pr) body = <PrView a={a} pr={a.pr} tab={prTab} setTab={setPrTab} wrap={wrap} split={split} />;
  else if (isEvents && rendered)
    body = events.map((e) => <EventRow key={e.id} e={e} sid={e.session_id} />);
  else if (isDiff) body = <DiffView text={text} wrap={wrap} split={split} />;
  else if (isDoc && rendered) body = <Markdown className="doc" text={text} artifact={a} flavor={isFile ? "doc" : "chat"} toc />;
  else if (isSvg && rendered) body = <Diagram svg={text} title={a.title} />;
  else body = <CodeView text={text} lang={isDoc ? "markdown" : langOf(a.language) || (isFile ? langOfPath(a.title) : "")} wrap={wrap} />;

  return (
    <div className="screen">
      <div className="screen-head">
        <div className="screen-what">
          <span className={`screen-title${isFile ? " mono" : ""}`}>{a.title}</span>
          <span className="dim">
            shown by {a.shown_by} · {ago(a.ts)} ago
          </span>
        </div>
        <div className="screen-tools">
          {(isDoc || isSvg || isEvents) && !isNote && (
            <div className="seg" role="group" aria-label="View">
              {(["rendered", "source"] as const).map((m) => (
                <button key={m} aria-pressed={mode === m} onClick={() => setMode(m)}>
                  {m === "rendered" ? "Rendered" : "Source"}
                </button>
              ))}
            </div>
          )}
          {isDiff && (
            <Tool label="Side by side" on={split} onClick={() => toggle("split")} className="tool-split">
              <Columns2 size={15} />
            </Tool>
          )}
          {!rendered && !(isDiff && split) && !isNote && (
            <Tool label="Wrap long lines" on={wrap} onClick={() => toggle("wrap")}>
              <WrapText size={15} />
            </Tool>
          )}
          {!isMedia && <CopyTool text={a.pr && prTab === "overview" ? a.pr.body : text} />}
          <Tool label={wide ? "Show the side panels" : "Hide the side panels"} on={wide} onClick={() => toggle("wide")} className="tool-wide">
            {wide ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
          </Tool>
        </div>
      </div>
      <div className="screen-body">
        {cut && <div className="notice">This file is too long to show in full. The end is cut off.</div>}
        {body}
      </div>
    </div>
  );
}

function Tool({ label, on, onClick, className = "", children }: { label: string; on?: boolean; onClick: () => void; className?: string; children: ReactNode }) {
  return (
    <button className={`icon-btn tool ${className}`} title={label} aria-label={label} aria-pressed={on} onClick={onClick}>
      {children}
    </button>
  );
}

function CopyTool({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      className="icon-btn tool"
      title="Copy all"
      aria-label={done ? "Copied" : "Copy all"}
      onClick={async () => {
        if (!(await copyText(text))) return;
        setDone(true);
        setTimeout(() => setDone(false), 1500);
      }}
    >
      {done ? <Check size={15} /> : <Copy size={15} />}
    </button>
  );
}

function Media({ src, kind, title }: { src: string; kind: string; title: string }) {
  const [broken, setBroken] = useState(false);
  const [size, setSize] = useState("");
  if (broken) return <p className="dim">This browser can't show that file, or it is no longer there.</p>;
  if (kind === "video") return <video className="stage-media" src={src} controls preload="metadata" onError={() => setBroken(true)} />;
  if (kind === "audio") return <audio className="stage-audio" src={src} controls preload="metadata" onError={() => setBroken(true)} />;
  if (kind === "pdf") return <iframe className="stage-pdf" src={src} title={title} />;
  return (
    <>
      <button className="stage-image" aria-label={`Open ${title} full size`} onClick={() => openLightbox(src, title)}>
        <img src={src} alt={title} onError={() => setBroken(true)} onLoad={(e) => setSize(`${e.currentTarget.naturalWidth} × ${e.currentTarget.naturalHeight}`)} />
      </button>
      <p className="dim">{size}</p>
    </>
  );
}

/** The SVG comes from a repository, so it is untrusted. Inside <img> it can't run scripts or load anything. */
function Diagram({ svg, title }: { svg: string; title: string }) {
  const [full, setFull] = useState(false);
  const [broken, setBroken] = useState(false);

  // Not valid SVG, or cut off at the file size limit: the source is better than a broken image.
  if (broken)
    return (
      <>
        <div className="notice">This SVG could not be drawn. Showing its source.</div>
        <CodeView text={svg} lang="xml" wrap={false} />
      </>
    );
  return (
    <>
      <div className="diagram-bar">
        {([false, true] as const).map((f) => (
          <button key={String(f)} className="btn btn-ghost btn-sm" aria-pressed={full === f} onClick={() => setFull(f)}>
            {f ? "Full size" : "Fit"}
          </button>
        ))}
      </div>
      <div className={`diagram diagram-${full ? "full" : "fit"}`}>
        <img src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`} alt={title} onError={() => setBroken(true)} />
      </div>
    </>
  );
}
