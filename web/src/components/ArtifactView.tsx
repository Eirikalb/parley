import { MonitorUp } from "lucide-react";
import { useState } from "react";
import { ago, md } from "../lib/format";
import type { Artifact } from "../types";
import { Empty } from "./ui";

export function ArtifactView({ artifact }: { artifact: Artifact | null }) {
  if (!artifact)
    return (
      <div className="screen">
        <Empty icon={<MonitorUp size={22} />} title="Nothing on screen yet">
          Ask Parley to “show me the diff” or “put the last message up”. It shows things here instead of reading them aloud.
        </Empty>
      </div>
    );
  return (
    <div className="screen">
      <div className="screen-head">
        <span className="screen-title">{artifact.title}</span>
        <span className="dim">
          shown by {artifact.shown_by} · {ago(artifact.ts)} ago
        </span>
      </div>
      <div className="screen-body">
        {artifact.language === "diff" ? (
          <Diff text={artifact.content} />
        ) : artifact.language === "markdown" ? (
          <div className="md doc" dangerouslySetInnerHTML={{ __html: md(artifact.content) }} />
        ) : artifact.language === "svg" ? (
          <Diagram key={artifact.id} svg={artifact.content} title={artifact.title} />
        ) : (
          <Code text={artifact.content} />
        )}
      </div>
    </div>
  );
}

type DiagramMode = "fit" | "full" | "source";
const DIAGRAM_MODES: [DiagramMode, string][] = [
  ["fit", "Fit"],
  ["full", "Full size"],
  ["source", "Source"],
];

/** The SVG comes from a repository, so it is untrusted. Inside <img> it can't run scripts or load anything. */
function Diagram({ svg, title }: { svg: string; title: string }) {
  const [mode, setMode] = useState<DiagramMode>("fit");
  const [broken, setBroken] = useState(false);

  // Not valid SVG, or cut off at the file size limit: the source is better than a broken image.
  if (broken)
    return (
      <>
        <div className="diagram-bar dim">This SVG could not be drawn. Showing its source.</div>
        <Code text={svg} />
      </>
    );
  return (
    <>
      <div className="diagram-bar">
        {DIAGRAM_MODES.map(([m, label]) => (
          <button key={m} className="btn btn-ghost btn-sm" aria-pressed={mode === m} onClick={() => setMode(m)}>
            {label}
          </button>
        ))}
      </div>
      {mode === "source" ? (
        <Code text={svg} />
      ) : (
        <div className={`diagram diagram-${mode}`}>
          <img
            src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`}
            alt={title}
            onError={() => setBroken(true)}
          />
        </div>
      )}
    </>
  );
}

function Diff({ text }: { text: string }) {
  const lines = text.split("\n");
  return (
    <pre className="code diff">
      {lines.map((l, i) => {
        const cls = l.startsWith("+++") || l.startsWith("---") ? "meta" : l.startsWith("+") ? "add" : l.startsWith("-") ? "del" : l.startsWith("@@") ? "hunk" : l.startsWith("diff ") ? "file" : "";
        return (
          <div key={i} className={`dl ${cls}`}>
            {l || " "}
          </div>
        );
      })}
    </pre>
  );
}

function Code({ text }: { text: string }) {
  return (
    <pre className="code numbered">
      {text.split("\n").map((l, i) => (
        <div key={i} className="cl">
          <span className="ln">{i + 1}</span>
          <span>{l || " "}</span>
        </div>
      ))}
    </pre>
  );
}
