import assert from "node:assert/strict";
import { test } from "node:test";
import { mediaKind } from "../src/lib/media.ts";
import { drawable } from "../src/lib/mermaid.ts";

test("media kinds", () => {
  assert.deepEqual(["a.PNG", "a.mp4?raw=1", "a.ogg#t", "a.pdf", "a.ts", "png", "a.constructor"].map(mediaKind), ["image", "video", "audio", "pdf", null, null, null]);
});

test("diagrams that could reach the network are not drawn", () => {
  assert.equal(drawable("graph LR; A[one<br/>two]-->B"), "graph LR; A[one<br/>two]-->B");
  for (const bad of ["style A fill:url(https://x)", "style A fill:u\\72l(x)", 'A@{ img: "https://x" }', "A[<img src=x>]", "%%{init: {'a':1}"]) assert.equal(drawable("graph LR\n" + bad), null, bad);
  assert.equal(drawable("%%{init: {'themeCSS': 'x'}}%%\ngraph LR; A-->B")!.trim(), "graph LR; A-->B");
});
