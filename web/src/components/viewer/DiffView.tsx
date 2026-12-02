import { ChevronDown, ChevronRight } from "lucide-react";
import { Fragment, memo, useEffect, useMemo, useRef, useState } from "react";
import { markTokens, pairLines, parseDiff, startsFolded, wordDiff, type DiffFile, type DiffLine, type Hunk, type Range, type Token } from "../../lib/diff";
import { useHighlight } from "../../lib/highlight";
import { langOfPath } from "../../lib/lang";
import type { PrThread } from "../../types";
import { CodeView, Tokens } from "./CodeView";
import { Thread } from "./PrView";

const NONE: PrThread[] = [];

export function DiffView({ text, wrap, split, threads = NONE }: { text: string; wrap: boolean; split: boolean; threads?: PrThread[] }) {
  const diff = useMemo(() => parseDiff(text), [text]);
  const [folded, setFolded] = useState(() => new Set(diff.files.flatMap((f, i) => (startsFolded(f) ? [i] : []))));
  const [viewed, setViewed] = useState(() => new Set<number>());
  const roots = useRef<(HTMLElement | null)[]>([]);

  // Nothing we understand as a diff: show exactly what came.
  if (!diff.files.length && !diff.message && !diff.untracked.length && text.trim()) return <CodeView text={text} lang="diff" wrap={wrap} />;

  const adds = diff.files.reduce((n, f) => n + f.adds, 0);
  const dels = diff.files.reduce((n, f) => n + f.dels, 0);
  const fold = (i: number, on?: boolean) =>
    setFolded((cur) => {
      const next = new Set(cur);
      if (on ?? !next.has(i)) next.add(i);
      else next.delete(i);
      return next;
    });
  const allFolded = diff.files.length > 0 && folded.size === diff.files.length;

  return (
    <div className="diff">
      <div className="diff-sum">
        {diff.heading && <span className="mono">{diff.heading}</span>}
        {diff.files.length > 0 && (
          <>
            <span>
              {diff.files.length} {diff.files.length === 1 ? "file" : "files"}
            </span>
            <Counts adds={adds} dels={dels} />
          </>
        )}
        {diff.files.length > 1 && (
          <button className="btn btn-ghost btn-sm" onClick={() => setFolded(new Set(allFolded ? [] : diff.files.keys()))}>
            {allFolded ? "Unfold all" : "Fold all"}
          </button>
        )}
      </div>
      {diff.truncated && <div className="notice">This diff is too long to show in full. The end is cut off.</div>}
      {diff.message && <p className="dim">{diff.message}</p>}
      {diff.files.length > 1 && (
        <div className="diff-files">
          {diff.files.map((f, i) => (
            <button
              key={i}
              onClick={() => {
                fold(i, false);
                roots.current[i]?.scrollIntoView({ block: "start" });
              }}
            >
              <span className="mono path">{f.path}</span>
              <Counts adds={f.adds} dels={f.dels} />
            </button>
          ))}
        </div>
      )}
      {diff.untracked.length > 0 && (
        <div className="diff-untracked">
          <b>New, not in git yet</b> (contents not shown)
          <ul>
            {diff.untracked.map((p) => (
              <li key={p} className="mono">
                {p}
              </li>
            ))}
          </ul>
        </div>
      )}
      {diff.files.map((f, i) => (
        <section key={i} className={`dfile${viewed.has(i) ? " viewed" : ""}`} ref={(el) => void (roots.current[i] = el)}>
          <div className="dfile-bar">
          <button className="dfile-head" aria-expanded={!folded.has(i)} onClick={() => fold(i)}>
            {folded.has(i) ? <ChevronRight size={14} /> : <ChevronDown size={14} />}
            <span className="mono path">
              {f.from && <span className="dim">{f.from} → </span>}
              {f.path}
            </span>
            {f.status !== "modified" && <span className={`dstatus ${f.status}`}>{f.status}</span>}
            {threads.some((t) => t.path === f.path && t.line != null) && <span className="dstatus">has comments</span>}
            <Counts adds={f.adds} dels={f.dels} />
          </button>
            <label className="viewed-box">
              <input
                type="checkbox"
                checked={viewed.has(i)}
                onChange={(e) => {
                  const on = e.target.checked;
                  setViewed((cur) => {
                    const next = new Set(cur);
                    if (on) next.add(i);
                    else next.delete(i);
                    return next;
                  });
                  fold(i, on);
                }}
              />
              Viewed
            </label>
          </div>
          {!folded.has(i) && <FileBody threads={threads} file={f} wrap={wrap} split={split} />}
        </section>
      ))}
    </div>
  );
}

function Counts({ adds, dels }: { adds: number; dels: number }) {
  return (
    <span className="counts">
      {adds > 0 && <span className="plus">+{adds}</span>}
      {dels > 0 && <span className="minus">−{dels}</span>}
    </span>
  );
}

const FileBody = memo(function FileBody({ file, wrap, split, threads }: { threads: PrThread[]; file: DiffFile; wrap: boolean; split: boolean }) {
  const lang = langOfPath(file.path);
  const mine = threads.filter((t) => t.path === file.path && t.line != null);
  const placed = new Set(file.hunks.flatMap((h) => mine.filter((t) => h.lines.some((l) => at(t, l)))));
  const widest = Math.max(1, ...file.hunks.flatMap((h) => h.lines.map((l) => Math.max(l.old ?? 0, l.new ?? 0))));
  return (
    <div className={`dbody${wrap || split ? " wrap" : ""}`} style={{ "--ln": `${String(widest).length}ch` } as React.CSSProperties}>
      <div className="code-inner">
        {file.notes.map((n, i) => (
          <div key={i} className="dnote">
            {n}
          </div>
        ))}
        {file.binary && <div className="dnote">Binary file, not shown.</div>}
        {!file.hunks.length && !file.notes.length && !file.binary && <div className="dnote">No text changes.</div>}
        {mine.filter((t) => !placed.has(t)).map((t, i) => (
          <Thread key={i} t={t} showPath />
        ))}
        {file.hunks.map((h, i) => (
          <HunkView threads={mine} key={i} hunk={h} lang={lang} split={split} />
        ))}
      </div>
    </div>
  );
});

type Row = { line: DiffLine; content: React.ReactNode; notes?: React.ReactNode };

const at = (t: PrThread, l: DiffLine) => t.line === (t.side === "LEFT" ? l.old : l.new);

function HunkView({ hunk, lang, split, threads }: { threads: PrThread[]; hunk: Hunk; lang: string; split: boolean }) {
  const { lines } = hunk;
  // Each side is highlighted as its own code; interleaved, neither would parse.
  const oldTokens = useHighlight(useMemo(() => side(lines, "add"), [lines]), lang);
  const newTokens = useHighlight(useMemo(() => side(lines, "del"), [lines]), lang);
  const { pairs, marks } = useMemo(() => {
    const pairs = pairLines(lines);
    const marks = new Map<number, Range[]>();
    for (const [d, a] of pairs) {
      const w = wordDiff(lines[d]!.text, lines[a]!.text);
      if (w) {
        marks.set(d, w.a);
        marks.set(a, w.b);
      }
    }
    return { pairs, marks };
  }, [lines]);

  let oi = 0, ni = 0;
  const rows: Row[] = lines.map((line, i) => {
    let row: Token[] | undefined;
    if (line.kind === "del") row = oldTokens?.[oi++];
    else if (line.kind === "add") row = newTokens?.[ni++];
    else if (line.kind === "ctx") {
      row = newTokens?.[ni++];
      oi++;
    }
    if (!row?.length) row = [{ text: line.text }];
    const m = marks.get(i);
    const on = threads.filter((t) => at(t, line));
    const notes = on.length ? on.map((t, k) => <Thread key={k} t={t} />) : undefined;
    return { line, notes, content: line.text ? <Tokens row={m ? markTokens(row, m) : row} /> : "\n" };
  });

  return (
    <>
      <div className="dhunk">
        {hunk.header} <span>{hunk.context}</span>
      </div>
      {split ? <SplitRows rows={rows} pairs={pairs} /> : rows.map((r, i) => (
        <Fragment key={i}>
          <UnifiedRow {...r} />
          {r.notes}
        </Fragment>
      ))}
    </>
  );
}

const side = (lines: DiffLine[], skip: "add" | "del") =>
  lines.filter((l) => l.kind !== skip && l.kind !== "meta").map((l) => l.text).join("\n");

const SIGN = { add: "+", del: "−", ctx: "", meta: "" };

function UnifiedRow({ line, content }: Row) {
  if (line.kind === "meta") return <div className="dnote">{line.text}</div>;
  return (
    <div className={`cl ${line.kind}`}>
      <span className="ln" data-n={line.old ?? ""} />
      <span className="ln" data-n={line.new ?? ""} />
      <span className="sign" data-n={SIGN[line.kind]} />
      <span className="lc">{content}</span>
    </div>
  );
}

function SplitRows({ rows, pairs }: { rows: Row[]; pairs: Map<number, number> }) {
  const paired = new Set(pairs.values());
  return rows.map((r, i) => {
    if (r.line.kind === "meta") return <div key={i} className="dnote">{r.line.text}</div>;
    if (paired.has(i)) return null; // drawn beside the line it replaced
    const right = r.line.kind === "del" ? (pairs.has(i) ? rows[pairs.get(i)!] : undefined) : r;
    return (
      <Fragment key={i}>
        <div className="drow">
          <Half row={r.line.kind === "add" ? undefined : r} n={r.line.old} />
          <Half row={right} n={right?.line.new} />
        </div>
        {r.notes && <div className={r.line.kind === "del" ? "" : "on-right"}>{r.notes}</div>}
        {right !== r && right?.notes && <div className="on-right">{right.notes}</div>}
      </Fragment>
    );
  });
}

function Half({ row, n }: { row?: Row; n?: number }) {
  if (!row) return <div className="cl gap" />;
  return (
    <div className={`cl ${row.line.kind}`}>
      <span className="ln" data-n={n ?? ""} />
      <span className="sign" data-n={SIGN[row.line.kind]} />
      <span className="lc">{row.content}</span>
    </div>
  );
}

/** Too narrow for side by side. */
export function useNarrow() {
  const q = "(max-width: 820px)";
  const [narrow, set] = useState(() => matchMedia(q).matches);
  useEffect(() => {
    const m = matchMedia(q);
    const on = () => set(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return narrow;
}
