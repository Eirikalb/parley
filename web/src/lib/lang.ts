/** Which grammar to use for a file name, a file extension or a Markdown fence label. "" means plain text. */

const ALIASES: Record<string, string> = {
  ts: "typescript", mts: "typescript", cts: "typescript", js: "javascript", mjs: "javascript", cjs: "javascript", node: "javascript",
  py: "python", pyi: "python", rs: "rust", rb: "ruby", golang: "go", kt: "kotlin", kts: "kotlin", cs: "csharp", "c#": "csharp",
  h: "c", cc: "cpp", cxx: "cpp", hpp: "cpp", "c++": "cpp", sh: "shellscript", bash: "shellscript", zsh: "shellscript",
  shell: "shellscript", console: "shellscript", yml: "yaml", md: "markdown", mdx: "markdown", patch: "diff", svg: "xml", plist: "xml",
  htm: "html", gql: "graphql", tf: "terraform", hcl: "terraform", dockerfile: "docker", makefile: "make", mk: "make",
  jsonl: "json", webmanifest: "json", cfg: "ini", conf: "ini", env: "ini", ex: "elixir", exs: "elixir", lock: "",
};

export const LANGS = new Set(
  ("typescript tsx javascript jsx json jsonc python go rust ruby java kotlin swift c cpp csharp php shellscript yaml toml sql html css scss " +
    "markdown docker make graphql diff xml vue svelte lua proto terraform ini nix zig elixir").split(" "),
);

const NAMES: Record<string, string> = {
  dockerfile: "docker", makefile: "make", gnumakefile: "make", gemfile: "ruby", rakefile: "ruby",
  ".bashrc": "shellscript", ".zshrc": "shellscript", ".profile": "shellscript",
  "cargo.lock": "toml", "uv.lock": "toml", "poetry.lock": "toml", "tsconfig.json": "jsonc",
};

export function langOf(label: string): string {
  const l = (label || "").trim().toLowerCase();
  const id = Object.hasOwn(ALIASES, l) ? ALIASES[l]! : l;
  return LANGS.has(id) ? id : "";
}

export function langOfPath(path: string): string {
  const base = (path.split("/").pop() ?? "").toLowerCase();
  if (Object.hasOwn(NAMES, base)) return NAMES[base]!;
  if (base.startsWith("dockerfile.")) return "docker";
  if (base === ".env" || base.startsWith(".env.")) return "ini";
  const dot = base.lastIndexOf(".");
  return dot < 0 ? "" : langOf(base.slice(dot + 1));
}
