import { Bot, ChevronRight, FilePen, FileText, Globe, Search, Sparkles, Terminal, Wrench } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type ToolDetail } from "../lib/api";
import { langOfPath } from "../lib/lang";
import { useStore } from "../lib/store";
import { duration } from "../lib/turns";
import { CodeView } from "./viewer/CodeView";

type Data = Record<string, unknown>;

export function ToolIcon({ tool, size = 13 }: { tool: string; size?: number }) {
  const Icon =
    tool === "Bash" ? Terminal
    : /Edit|Write/.test(tool) ? FilePen
    : tool === "Read" ? FileText
    : /^(Grep|Glob|ToolSearch)$/.test(tool) ? Search
    : /^Web/.test(tool) ? Globe
    : /^(Agent|Task)$/.test(tool) ? Bot
    : tool === "Skill" ? Sparkles
    : Wrench;
  return <Icon size={size} aria-hidden />;
}

const toolName = (t: string) => (t.startsWith("mcp__") ? t.split("__").slice(1).join(" · ") : t);

export function ToolRow({ text, data, sid }: { text: string; data: Data; sid?: string }) {
  const [open, setOpen] = useState(false);
  const at = text.search(/:\s/);
  const tool = String(data.tool ?? (at < 0 ? text : text.slice(0, at)));
  const arg = at < 0 ? "" : text.slice(at + 2);
  const state = data.state as string | undefined;
  return (
    <div className={`trow${open ? " open" : ""}${state ? ` is-${state}` : ""}`}>
      <button className="trow-head" aria-expanded={open} onClick={() => setOpen(!open)} title={open ? undefined : text}>
        <span className="trow-icon">
          <ToolIcon tool={tool} />
        </span>
        <b>{toolName(tool)}</b>
        {data.label ? <span className="trow-label">{String(data.label)}</span> : <span className="trow-arg mono">{arg}</span>}
        {state === "error" && <span className="trow-fail">failed</span>}
        {state === "ok" && Number(data.ms) >= 1000 && <span className="trow-ms">{duration(Number(data.ms))}</span>}
        <ChevronRight className="trow-chev" size={13} aria-hidden />
      </button>
      {open && <ToolBody text={arg || text} data={data} sid={sid} />}
    </div>
  );
}

function ToolBody({ text, data, sid }: { text: string; data: Data; sid?: string }) {
  const isHost = useStore((s) => s.config?.is_host);
  const [d, setD] = useState<ToolDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const id = data.tool_id as string | undefined;
  const ask = !!(sid && id && isHost);
  const running = data.state === "running";

  useEffect(() => {
    if (!ask) return;
    let off = false;
    const load = () =>
      api.tool(sid!, id!).then(
        (r) => !off && (setD(r), setErr(null)),
        (e) => !off && setErr(e instanceof Error ? e.message : String(e)),
      );
    void load();
    const t = running ? setInterval(load, 3000) : undefined;
    return () => {
      off = true;
      clearInterval(t);
    };
  }, [ask, sid, id, running]);

  if (!ask || (err && !d)) return <div className="trow-body"><pre>{text}</pre>{err && <p className="trow-none">{err}</p>}</div>;
  if (!d) return <div className="trow-body trow-none">Loading…</div>;
  const { input } = d;
  const path = input.file_path ?? input.notebook_path ?? "";
  return (
    <div className="trow-body">
      <ToolInput input={input} path={path} />
      {d.steps.length > 0 && (
        <div className="trow-steps">
          {d.steps.map((s, i) => (
            <ToolRow key={String(s.tool_id ?? i)} text={String(s.text)} data={{ ...s, tool_id: undefined }} />
          ))}
        </div>
      )}
      {d.output ? (
        <div className={`trow-out${d.error ? " bad" : ""}`}>
          <CodeView text={d.output} lang="" wrap={false} />
        </div>
      ) : (
        <p className="trow-none">{d.output === null ? "Still running" : "No output"}</p>
      )}
    </div>
  );
}

function ToolInput({ input, path }: { input: Record<string, string>; path: string }) {
  if (input.command) return <CodeView text={input.command} lang="bash" wrap />;
  if (input.old_string !== undefined)
    return (
      <div className="trow-edit">
        {path && <div className="trow-path mono">{path}</div>}
        {input.old_string && <pre className="del">{input.old_string}</pre>}
        {input.new_string && <pre className="add">{input.new_string}</pre>}
      </div>
    );
  if (path && input.content) return <><div className="trow-path mono">{path}</div><CodeView text={input.content} lang={langOfPath(path)} wrap={false} /></>;
  return (
    <dl className="trow-args">
      {Object.entries(input).map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd className="mono">{v}</dd>
        </div>
      ))}
    </dl>
  );
}
