import { MonitorUp } from "lucide-react";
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
        ) : (
          <Code text={artifact.content} />
        )}
      </div>
    </div>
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
