/** Mermaid is large, so it is fetched the first time a diagram appears. The result is only ever shown inside <img>. */

let n = 0;
let queue: Promise<unknown> = Promise.resolve(); // Mermaid keeps global state; one diagram at a time

/** While Mermaid measures a diagram it is briefly in the page, so nothing in it may reach the network. */
export function drawable(src: string): string | null {
  const clean = src.replace(/^\s*---\n[\s\S]*?\n---\n/, "").replace(/%%\{[\s\S]*?\}%%/g, "");
  if (clean.length > 30_000 || clean.includes("%%{")) return null;
  return /url\s*\(|@import|image-set|\bimg["']?\s*:|\bicon["']?\s*:|<\s*(?!br\s*\/?>)[a-z!/]|\\|&#?\w+;/i.test(clean) ? null : clean;
}

export function drawMermaid(src: string, dark: boolean): Promise<string | null> {
  const clean = drawable(src);
  if (!clean) return Promise.resolve(null);
  const job = queue.then(async () => {
    const { default: mermaid } = await import("mermaid");
    mermaid.initialize({ startOnLoad: false, securityLevel: "strict", htmlLabels: false, flowchart: { htmlLabels: false }, theme: dark ? "dark" : "neutral", suppressErrorRendering: true });
    const { svg } = await mermaid.render(`parley-mermaid-${++n}`, clean);
    // Without a pixel size, an <img> of it would be drawn at the default 300×150.
    const box = /viewBox="[-\d.]+ [-\d.]+ ([\d.]+) ([\d.]+)"/.exec(svg);
    return box ? svg.replace(/<svg([^>]*?) width="[^"]*"/, `<svg$1 width="${box[1]}" height="${box[2]}"`) : svg;
  });
  queue = job.catch(() => {});
  return job.catch(() => null);
}
