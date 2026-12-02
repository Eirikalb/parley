import assert from "node:assert/strict";
import { test } from "node:test";
import { markTokens, pairLines, parseDiff, startsFolded, unquote, wordDiff } from "../src/lib/diff.ts";
import { langOf, langOfPath } from "../src/lib/lang.ts";

const git = (path: string, body: string) => `diff --git a/${path} b/${path}\nindex 1..2 100644\n--- a/${path}\n+++ b/${path}\n${body}`;

test("reads Parley's preamble, files, counts and line numbers", () => {
  const d = parseDiff(
    `# parley · main\n\n a.ts | 2 +-\n 1 file changed\n\nM a.ts\n?? new file.txt\n\n${git("a.ts", "@@ -10,3 +10,4 @@ function f() {\n x\n-y\n+z\n+q\n w\n")}`,
  );
  assert.equal(d.heading, "parley · main");
  assert.deepEqual(d.untracked, ["new file.txt"]);
  const f = d.files[0]!;
  assert.deepEqual([f.path, f.adds, f.dels, f.hunks[0]!.context], ["a.ts", 2, 1, "function f() {"]);
  assert.deepEqual(f.hunks[0]!.lines.map((l) => [l.kind, l.old, l.new]), [
    ["ctx", 10, 10], ["del", 11, undefined], ["add", undefined, 11], ["add", undefined, 12], ["ctx", 12, 13],
  ]);
});

test("content that looks like a header stays content", () => {
  const d = parseDiff(git("q.sql", "@@ -1,2 +1,2 @@\n--- old comment\n+++ new comment\n select 1\n"));
  assert.equal(d.files.length, 1);
  assert.equal(d.files[0]!.path, "q.sql");
  assert.deepEqual(d.files[0]!.hunks[0]!.lines.map((l) => l.text), ["-- old comment", "++ new comment", "select 1"]);
});

test("renames, additions, deletions and binaries", () => {
  const d = parseDiff(
    "diff --git a/x y.ts b/z.ts\nsimilarity index 100%\nrename from x y.ts\nrename to z.ts\n" +
      "diff --git a/n b/n\nnew file mode 100644\n--- /dev/null\n+++ b/n\n@@ -0,0 +1 @@\n+hi\n\\ No newline at end of file\n" +
      "diff --git a/gone b/gone\ndeleted file mode 100644\n--- a/gone\n+++ /dev/null\n@@ -1 +0,0 @@\n-bye\n" +
      "diff --git a/my pic.png b/my pic.png\nindex 1..2 100644\nBinary files a/my pic.png and b/my pic.png differ\n",
  );
  assert.deepEqual(d.files.map((f) => [f.path, f.from, f.status, f.binary]), [
    ["z.ts", "x y.ts", "renamed", false], ["n", null, "added", false], ["gone", null, "deleted", false], ["my pic.png", null, "modified", true],
  ]);
  assert.equal(d.files[1]!.hunks[0]!.lines[1]!.kind, "meta");
});

test("a truncated diff keeps what arrived; mode changes are kept as notes", () => {
  const d = parseDiff(git("a", "@@ -1,9 +1,9 @@\n x\n-y") + "\n… (diff truncated)");
  assert.equal(d.truncated, true);
  assert.equal(d.files[0]!.hunks[0]!.lines.length, 2);
  assert.deepEqual(parseDiff("diff --git a/s b/s\nold mode 100644\nnew mode 100755\n").files[0]!.notes, ["old mode 100644", "new mode 100755"]);
});

test("a hunk header that overstates its length does not eat the next file", () => {
  const d = parseDiff(git("a", "@@ -1,22 +1,28 @@\n-x\n+y\n") + git("b", "@@ -1 +1 @@\n-p\n+q\n"));
  assert.deepEqual(d.files.map((f) => [f.path, f.adds]), [["a", 1], ["b", 1]]);
});

test("combined diffs show their lines rather than losing them", () => {
  const d = parseDiff("diff --cc a.ts\nindex 1,2..3\n--- a/a.ts\n+++ b/a.ts\n@@@ -1,1 -1,1 +1,2 @@@\n++both\n");
  assert.deepEqual([d.files[0]!.path, d.files[0]!.notes], ["a.ts", ["@@@ -1,1 -1,1 +1,2 @@@", "++both"]]);
});

test("no changes", () => {
  const d = parseDiff("# r · main\n\n\n\n?? a\n\n(No uncommitted changes against HEAD.)");
  assert.deepEqual([d.files.length, d.message, d.untracked], [0, "No uncommitted changes against HEAD.", ["a"]]);
});

test("git's quoted paths", () => {
  assert.equal(unquote('"caf\\303\\251 \\"x\\".ts"'), 'café "x".ts');
  assert.equal(parseDiff('diff --git "a/\\303\\245.ts" "b/\\303\\245.ts"\nBinary files differ\n').files[0]!.path, "å.ts");
});

test("pairs replaced lines and marks only what changed", () => {
  const lines = parseDiff(git("a", "@@ -1,2 +1,2 @@\n-a\n-b\n+c\n+d\n")).files[0]!.hunks[0]!.lines;
  assert.deepEqual([...pairLines(lines)], [[0, 2], [1, 3]]);
  const w = wordDiff("const total = 1;", "const total = 2;")!;
  assert.deepEqual([w.a, w.b], [[[14, 15]], [[14, 15]]]);
  assert.equal(wordDiff("alpha beta", "something else entirely"), null);
  const m = markTokens([{ text: "const " }, { text: "x=1" }], [[4, 8]]);
  assert.deepEqual(m.map((t) => [t.text, t.mark]), [["cons", false], ["t ", true], ["x=", true], ["1", false]]);
});

test("picks grammars and folds noise", () => {
  assert.deepEqual(["a/b.tsx", "Dockerfile", ".env.example", "x.unknown", "uv.lock", "LICENSE"].map(langOfPath), ["tsx", "docker", "ini", "", "toml", ""]);
  assert.deepEqual(["sh", "TS", "mermaid", "constructor", ""].map(langOf), ["shellscript", "typescript", "", "", ""]);
  assert.equal(startsFolded({ ...parseDiff(git("web/package-lock.json", "")).files[0]! }), true);
});
