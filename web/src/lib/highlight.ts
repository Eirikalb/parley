import type { HighlighterCore } from "@shikijs/core";
import { useEffect, useState } from "react";
import type { Token } from "./diff";

/** Each grammar is its own chunk, fetched the first time a file needs it. Nothing here is in the initial bundle. */
const GRAMMARS: Record<string, () => Promise<{ default: unknown }>> = {
  typescript: () => import("@shikijs/langs/typescript"),
  tsx: () => import("@shikijs/langs/tsx"),
  javascript: () => import("@shikijs/langs/javascript"),
  jsx: () => import("@shikijs/langs/jsx"),
  json: () => import("@shikijs/langs/json"),
  jsonc: () => import("@shikijs/langs/jsonc"),
  python: () => import("@shikijs/langs/python"),
  go: () => import("@shikijs/langs/go"),
  rust: () => import("@shikijs/langs/rust"),
  ruby: () => import("@shikijs/langs/ruby"),
  java: () => import("@shikijs/langs/java"),
  kotlin: () => import("@shikijs/langs/kotlin"),
  swift: () => import("@shikijs/langs/swift"),
  c: () => import("@shikijs/langs/c"),
  cpp: () => import("@shikijs/langs/cpp"),
  csharp: () => import("@shikijs/langs/csharp"),
  php: () => import("@shikijs/langs/php"),
  shellscript: () => import("@shikijs/langs/shellscript"),
  yaml: () => import("@shikijs/langs/yaml"),
  toml: () => import("@shikijs/langs/toml"),
  sql: () => import("@shikijs/langs/sql"),
  html: () => import("@shikijs/langs/html"),
  css: () => import("@shikijs/langs/css"),
  scss: () => import("@shikijs/langs/scss"),
  markdown: () => import("@shikijs/langs/markdown"),
  docker: () => import("@shikijs/langs/docker"),
  make: () => import("@shikijs/langs/make"),
  graphql: () => import("@shikijs/langs/graphql"),
  diff: () => import("@shikijs/langs/diff"),
  xml: () => import("@shikijs/langs/xml"),
  vue: () => import("@shikijs/langs/vue"),
  svelte: () => import("@shikijs/langs/svelte"),
  lua: () => import("@shikijs/langs/lua"),
  proto: () => import("@shikijs/langs/proto"),
  terraform: () => import("@shikijs/langs/terraform"),
  ini: () => import("@shikijs/langs/ini"),
  nix: () => import("@shikijs/langs/nix"),
  zig: () => import("@shikijs/langs/zig"),
  elixir: () => import("@shikijs/langs/elixir"),
};

const THEME = "parley";
const CHUNK = 150; // lines tokenized between yields, so a big file never freezes the call's controls
const MAX_CACHE = 80;

let core: Promise<HighlighterCore> | null = null;
function highlighter(): Promise<HighlighterCore> {
  core ??= Promise.all([import("@shikijs/core"), import("@shikijs/engine-javascript")])
    .then(([c, e]) =>
      c.createHighlighterCore({
        // Colours are CSS variables (--tok-*), so they follow light and dark like everything else.
        themes: [c.createCssVariablesTheme({ name: THEME, variablePrefix: "--tok-", fontStyle: true })],
        langs: [],
        engine: e.createJavaScriptRegexEngine({ forgiving: true }),
      }),
    )
    .catch((err) => {
      core = null; // a failed download should not turn highlighting off for good
      throw err;
    });
  return core;
}

const cache = new Map<string, Token[][]>();

export async function highlight(code: string, lang: string, stopped: () => boolean = () => false): Promise<Token[][] | null> {
  const load = GRAMMARS[lang];
  if (!load) return null;
  const key = `${lang}\n${code}`;
  const hit = cache.get(key);
  if (hit) return hit;

  const h = await highlighter();
  await h.loadLanguage((await load()).default as Parameters<HighlighterCore["loadLanguage"]>[0]);
  const lines = code.split("\n");
  const out: Token[][] = [];
  let state: ReturnType<HighlighterCore["getLastGrammarState"]> | undefined;
  for (let i = 0; i < lines.length; i += CHUNK) {
    if (i) await new Promise((r) => setTimeout(r));
    if (stopped()) return null;
    const part = h.codeToTokensBase(lines.slice(i, i + CHUNK).join("\n"), {
      lang,
      theme: THEME,
      grammarState: state,
      tokenizeMaxLineLength: 1000, // minified lines stay plain
    });
    state = h.getLastGrammarState(part);
    for (const row of part)
      out.push(
        row.map((t) => ({
          text: t.content,
          color: t.color && !t.color.includes("foreground") ? t.color : undefined,
          italic: !!((t.fontStyle ?? 0) & 1),
        })),
      );
  }
  if (cache.size >= MAX_CACHE) cache.delete(cache.keys().next().value!);
  cache.set(key, out);
  return out;
}

/** Highlighted lines, or null until they are ready (and always, for plain text). Show the plain text meanwhile. */
export function useHighlight(code: string, lang: string): Token[][] | null {
  const [done, setDone] = useState<{ code: string; lang: string; lines: Token[][] } | null>(null);
  useEffect(() => {
    let off = false;
    highlight(code, lang, () => off)
      .then((lines) => lines && !off && setDone({ code, lang, lines }))
      .catch(() => {}); // plain text is a fine fallback
    return () => {
      off = true;
    };
  }, [code, lang]);
  return done && done.code === code && done.lang === lang ? done.lines : null;
}
