import { memo } from "react";
import type { Token } from "../../lib/diff";
import { useHighlight } from "../../lib/highlight";

export const CodeView = memo(function CodeView({ text, lang, wrap }: { text: string; lang: string; wrap: boolean }) {
  const src = text.replace(/\r\n/g, "\n").replace(/\n$/, "");
  const tokens = useHighlight(src, lang);
  const lines = src.split("\n");
  return (
    <pre className={`code${wrap ? " wrap" : ""}`} style={{ "--ln": `${String(lines.length).length}ch` } as React.CSSProperties}>
      <div className="code-inner">
        {lines.map((l, i) => (
          <div key={i} className="cl">
            <span className="ln" data-n={i + 1} />
            <span className="lc">{tokens?.[i]?.length ? <Tokens row={tokens[i]!} /> : l || "\n"}</span>
          </div>
        ))}
      </div>
    </pre>
  );
});

export function Tokens({ row }: { row: (Token & { mark?: boolean })[] }) {
  return row.map((t, i) =>
    t.color || t.italic || t.mark ? (
      <span key={i} className={t.mark ? "mark" : undefined} style={{ color: t.color, fontStyle: t.italic ? "italic" : undefined }}>
        {t.text}
      </span>
    ) : (
      t.text
    ),
  );
}
