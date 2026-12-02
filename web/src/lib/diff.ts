/** Parses what `git diff` prints. Hunk line counts decide what is content, so a removed "-- comment" is not mistaken for a header. */

export interface DiffLine {
  kind: "ctx" | "add" | "del" | "meta";
  text: string;
  old?: number;
  new?: number;
}
export interface Hunk {
  header: string;
  context: string;
  lines: DiffLine[];
}
export interface DiffFile {
  path: string;
  from: string | null; // the old path, when renamed
  status: "modified" | "added" | "deleted" | "renamed";
  binary: boolean;
  notes: string[]; // anything between files we don't recognise; shown, never dropped
  hunks: Hunk[];
  adds: number;
  dels: number;
}
export interface ParsedDiff {
  heading: string;
  untracked: string[];
  message: string;
  files: DiffFile[];
  truncated: boolean;
}

const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$/;
const TRUNCATED = "… (diff truncated)";

/** Git quotes unusual paths C-style, with non-ASCII bytes as octal. */
export function unquote(p: string): string {
  if (!(p.length > 1 && p.startsWith('"') && p.endsWith('"'))) return p;
  const esc: Record<string, number> = { n: 10, t: 9, r: 13, a: 7, b: 8, f: 12, v: 11 };
  const bytes: number[] = [];
  const body = p.slice(1, -1);
  for (let i = 0; i < body.length; ) {
    const octal = /^\\([0-7]{3})/.exec(body.slice(i, i + 4));
    if (octal) {
      bytes.push(parseInt(octal[1]!, 8));
      i += 4;
    } else if (body[i] === "\\" && i + 1 < body.length) {
      const c = body[i + 1]!;
      bytes.push(esc[c] ?? c.charCodeAt(0));
      i += 2;
    } else {
      const ch = String.fromCodePoint(body.codePointAt(i)!);
      bytes.push(...new TextEncoder().encode(ch));
      i += ch.length;
    }
  }
  return new TextDecoder().decode(new Uint8Array(bytes));
}

/** "a/src/x.ts" → "src/x.ts". Also i/ w/ c/ o/ from diff.mnemonicPrefix. */
function cleanPath(raw: string): string {
  return unquote(raw.replace(/\t.*$/, "")).replace(/^[abciow]\//, "");
}

function pathFromGitLine(rest: string): string {
  // Both sides are the same path unless renamed (and then "rename to" follows), so split in the middle.
  const quoted = /"((?:[^"\\]|\\.)*)"$/.exec(rest);
  if (quoted) return cleanPath(quoted[0]);
  return cleanPath(rest.slice(Math.floor(rest.length / 2) + 1));
}

export function parseDiff(text: string): ParsedDiff {
  const lines = text.replace(/\n+$/, "").split("\n");
  const out: ParsedDiff = { heading: "", untracked: [], message: "", files: [], truncated: false };
  let file: DiffFile | null = null;
  let hunk: Hunk | null = null;
  let o = 0, n = 0, oLeft = 0, nLeft = 0;

  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i]!;
    const line = raw.replace(/\r$/, "");
    if (i === lines.length - 1 && line === TRUNCATED) {
      out.truncated = true;
      continue;
    }
    if (hunk && file && (oLeft > 0 || nLeft > 0)) {
      const c = line[0] ?? " ";
      const body = line.slice(1);
      if (c === "+" && nLeft > 0) {
        hunk.lines.push({ kind: "add", text: body, new: n++ });
        nLeft--;
        file.adds++;
        continue;
      }
      if (c === "-" && oLeft > 0) {
        hunk.lines.push({ kind: "del", text: body, old: o++ });
        oLeft--;
        file.dels++;
        continue;
      }
      if (c === " ") {
        hunk.lines.push({ kind: "ctx", text: body, old: o++, new: n++ });
        oLeft--;
        nLeft--;
        continue;
      }
    }
    if (hunk && line.startsWith("\\ ")) {
      hunk.lines.push({ kind: "meta", text: line.slice(2) });
      continue;
    }
    const git = /^diff --(?:git|cc|combined) (.*)$/.exec(line);
    if (git) {
      const combined = !line.startsWith("diff --git");
      file = {
        path: combined ? unquote(git[1]!) : pathFromGitLine(git[1]!),
        from: null, status: "modified", binary: false, notes: [], hunks: [], adds: 0, dels: 0,
      };
      out.files.push(file);
      hunk = null;
      continue;
    }
    if (!file) {
      if (line.startsWith("# ") && !out.heading) out.heading = line.slice(2);
      else if (line.startsWith("?? ")) out.untracked.push(unquote(line.slice(3)));
      else if (/^\(.*\)$/.test(line)) out.message = line.slice(1, -1);
      // The rest is --stat and --short output, which the file list replaces.
      continue;
    }
    const h = HUNK.exec(line);
    if (h) {
      o = +h[1]!;
      oLeft = h[2] === undefined ? 1 : +h[2];
      n = +h[3]!;
      nLeft = h[4] === undefined ? 1 : +h[4];
      hunk = { header: line.slice(0, line.indexOf("@@", 2) + 2), context: h[5]!, lines: [] };
      file.hunks.push(hunk);
      continue;
    }
    if (!hunk) {
      if (line.startsWith("new file mode")) file.status = "added";
      else if (line.startsWith("deleted file mode")) file.status = "deleted";
      else if (line.startsWith("rename from ")) {
        file.from = unquote(line.slice(12));
        file.status = "renamed";
      } else if (line.startsWith("rename to ")) file.path = unquote(line.slice(10));
      else if (line.startsWith("--- ")) {
        if (file.status === "deleted" && line !== "--- /dev/null") file.path = cleanPath(line.slice(4));
      } else if (line.startsWith("+++ ")) {
        if (line !== "+++ /dev/null") file.path = cleanPath(line.slice(4));
      } else if (/^Binary files .* differ$/.test(line) || line === "GIT binary patch") file.binary = true;
      else if (!/^(index |similarity index |dissimilarity index )/.test(line) && line) file.notes.push(line);
      continue;
    }
    if (line) file.notes.push(raw);
  }
  return out;
}

export type Range = [start: number, end: number];

/** For each removed line, the added line that replaced it: the i-th of one run with the i-th of the next. */
export function pairLines(lines: DiffLine[]): Map<number, number> {
  const pairs = new Map<number, number>();
  for (let i = 0; i < lines.length; ) {
    const del: number[] = [];
    const add: number[] = [];
    while (lines[i]?.kind === "del" || (del.length && lines[i]?.kind === "meta")) {
      if (lines[i]!.kind === "del") del.push(i);
      i++;
    }
    while (del.length && lines[i]?.kind === "add") add.push(i++);
    del.forEach((d, k) => add[k] !== undefined && pairs.set(d, add[k]!));
    if (!del.length) i++;
  }
  return pairs;
}

const MAX_WORDS = 200;

/** The parts that changed between two versions of a line. Null when they are too different for that to help. */
export function wordDiff(a: string, b: string): { a: Range[]; b: Range[] } | null {
  const split = (s: string) => s.match(/[\p{L}\p{N}_]+|\s+|[^\p{L}\p{N}_\s]/gu) ?? [];
  const x = split(a);
  const y = split(b);
  if (!x.length || !y.length || x.length > MAX_WORDS || y.length > MAX_WORDS) return null;
  const w = y.length + 1;
  const t = new Uint16Array((x.length + 1) * w);
  for (let i = x.length - 1; i >= 0; i--)
    for (let j = y.length - 1; j >= 0; j--)
      t[i * w + j] = x[i] === y[j] ? t[(i + 1) * w + j + 1]! + 1 : Math.max(t[(i + 1) * w + j]!, t[i * w + j + 1]!);

  const ra: Range[] = [];
  const rb: Range[] = [];
  const push = (r: Range[], s: number, e: number) => {
    const last = r[r.length - 1];
    if (last && last[1] === s) last[1] = e;
    else r.push([s, e]);
  };
  let i = 0, j = 0, pa = 0, pb = 0, common = 0;
  while (i < x.length || j < y.length) {
    if (i < x.length && j < y.length && x[i] === y[j]) {
      const len = x[i]!.length;
      common += x[i]!.trim().length;
      pa += len;
      pb += len;
      i++;
      j++;
    } else if (j >= y.length || (i < x.length && t[(i + 1) * w + j]! >= t[i * w + j + 1]!)) {
      push(ra, pa, pa + x[i]!.length);
      pa += x[i++]!.length;
    } else {
      push(rb, pb, pb + y[j]!.length);
      pb += y[j++]!.length;
    }
  }
  const solid = (s: string) => s.replace(/\s+/g, "").length;
  return common < 0.4 * Math.max(solid(a), solid(b)) ? null : { a: ra, b: rb };
}

export interface Token {
  text: string;
  color?: string;
  italic?: boolean;
}

/** Cuts highlighted tokens at the edges of the changed ranges, so both can be drawn. */
export function markTokens(tokens: Token[], ranges: Range[]): (Token & { mark: boolean })[] {
  const out: (Token & { mark: boolean })[] = [];
  let pos = 0;
  for (const tok of tokens) {
    let rest = tok.text;
    while (rest) {
      const inside = ranges.find(([s, e]) => pos >= s && pos < e);
      const edge = inside ? inside[1] : Math.min(...ranges.filter(([s]) => s > pos).map(([s]) => s), Infinity);
      const len = Math.min(rest.length, edge - pos);
      out.push({ ...tok, text: rest.slice(0, len), mark: !!inside });
      pos += len;
      rest = rest.slice(len);
    }
  }
  return out;
}

/** Files nobody reads line by line start folded. */
export function startsFolded(f: DiffFile): boolean {
  const base = f.path.split("/").pop() ?? "";
  return (
    /^(package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|yarn\.lock|bun\.lockb?|uv\.lock|poetry\.lock|Cargo\.lock|go\.sum|Gemfile\.lock|composer\.lock)$/.test(base) ||
    /\.(min\.(js|css)|map|snap|tsbuildinfo)$/.test(base) ||
    f.adds + f.dels > 800
  );
}
