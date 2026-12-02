import assert from "node:assert/strict";
import { test } from "node:test";
import { duration, foldLabel, turns } from "../src/lib/turns.ts";
import type { SessionEvent } from "../src/types.ts";

let n = 0;
const ev = (kind: SessionEvent["kind"], text = "", data: Record<string, unknown> = {}): SessionEvent => ({ id: `e${++n}`, session_id: "s", kind, text, by: "", ts: n * 1000, data });
const texts = (l: SessionEvent[]) => l.map((e) => e.text);

test("a finished turn folds to its answer; a live one keeps the latest message and its calls", () => {
  const l = [ev("user", "q"), ev("assistant", "a"), ev("tool", "t1"), ev("assistant", "b"), ev("tool", "t2")];
  const live = turns(l, true)[0]!;
  assert.deepEqual([texts(live.folded), texts(live.shown)], [["a", "t1"], ["b", "t2"]]);
  const done = turns(l, false)[0]!;
  assert.deepEqual([texts(done.folded), texts(done.shown), done.tools, done.messages], [["a", "t1", "t2"], ["b"], 2, 1]);
});

test("errors, approvals and notes never fold", () => {
  const t = turns([ev("user"), ev("tool", "t"), ev("error", "e"), ev("approval", "ap"), ev("note", "n"), ev("assistant", "z")], false)[0]!;
  assert.deepEqual(texts(t.shown), ["e", "ap", "n", "z"]);
});

test("without any message, calls stay visible", () => {
  for (const live of [true, false]) assert.deepEqual(texts(turns([ev("user"), ev("tool", "t")], live)[0]!.shown), ["t"]);
});

test("a result replaces the message it repeats, and harness text is not a turn", () => {
  const l = turns([ev("user", "q"), ev("assistant", "same"), ev("user", "skill", { meta: true }), ev("result", "same")], false);
  assert.equal(l.length, 1);
  assert.deepEqual(l[0]!.shown.map((e) => e.kind), ["result"]);
});

test("an error already on its row is not repeated", () => {
  const t = turns([ev("user"), ev("tool", "t", { tool_id: "x", state: "error" }), ev("tool_result", "boom", { tool_id: "x" })], true)[0]!;
  assert.deepEqual(texts(t.shown), ["t"]);
});

test("only edits that worked count, added up by file", () => {
  const e = (state: string) => ev("tool", "Edit", { file: "/a", adds: 2, dels: 1, state });
  assert.deepEqual(turns([ev("user"), e("ok"), e("ok"), e("error")], false)[0]!.files, [{ path: "/a", adds: 4, dels: 2 }]);
});

test("labels", () => {
  assert.equal(foldLabel(1, 2), "1 tool call, 2 messages");
  assert.deepEqual([duration(900), duration(62_000), duration(3_720_000)], ["1s", "1m 2s", "1h 2m"]);
});
