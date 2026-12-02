import { memo, useEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { copyText } from "../../lib/clipboard";
import { highlight } from "../../lib/highlight";
import { langOf } from "../../lib/lang";
import { drawMermaid } from "../../lib/mermaid";
import { openLightbox } from "./Lightbox";
import { md } from "../../lib/markdown";
import type { Artifact } from "../../types";

/** Rendered Markdown with highlighted, copyable code blocks. `toc` adds an outline when there is enough to navigate. */
export const Markdown = memo(function Markdown({ text, flavor = "chat", className = "", toc, artifact }: { artifact?: Pick<Artifact, "id" | "assets">; text: string; flavor?: "chat" | "doc"; className?: string; toc?: boolean }) {
  const root = useRef<HTMLDivElement>(null);
  const html = useMemo(() => ({ __html: md(text, flavor, (ref) => {
    const i = artifact?.assets?.indexOf(ref) ?? -1;
    return i < 0 ? null : `/api/artifacts/${artifact!.id}/assets/${i}`;
  }) }), [text, flavor, artifact?.id, artifact?.assets]);
  const dark = useDark();
  const [heads, setHeads] = useState<{ slug: string; text: string; level: number }[]>([]);

  useEffect(() => {
    let off = false;
    const el = root.current!;
    el.querySelectorAll<HTMLElement>("pre > code").forEach((code) => {
      const pre = code.parentElement!;
      const label = /language-(\S+)/.exec(code.className)?.[1] ?? "";
      const src = (code.textContent ?? "").replace(/\n$/, "");
      if (!pre.parentElement?.classList.contains("codeblock")) decorate(pre, label, src);
      if (label === "mermaid") {
        drawMermaid(src, dark)
          .then((svg) => svg && !off && showDiagram(pre, svg))
          .catch(() => {});
        return;
      }
      highlight(src, langOf(label), () => off)
        .then((lines) => {
          if (!lines || off) return;
          const frag = document.createDocumentFragment();
          lines.forEach((row, i) => {
            if (i) frag.append("\n");
            row.forEach((t) => {
              if (!t.color && !t.italic) return frag.append(t.text);
              const s = document.createElement("span");
              s.textContent = t.text;
              if (t.color) s.style.color = t.color;
              if (t.italic) s.style.fontStyle = "italic";
              frag.append(s);
            });
          });
          code.replaceChildren(frag);
        })
        .catch(() => {});
    });
    el.querySelectorAll<HTMLAnchorElement>("a.remote").forEach(askFirst);
    if (toc)
      setHeads(
        [...el.querySelectorAll<HTMLElement>("h1,h2,h3")].map((h) => ({ slug: h.dataset.slug ?? "", text: h.textContent ?? "", level: +h.tagName[1]! })),
      );
    return () => {
      off = true;
    };
  }, [html, toc, dark]);

  const go = (slug: string) =>
    [...root.current!.querySelectorAll<HTMLElement>("[data-slug]")].find((h) => h.dataset.slug === slug)?.scrollIntoView({ block: "start", behavior: "smooth" });

  // "#section" links move within this document, not the page's address.
  const onClick = (e: MouseEvent) => {
    const t = e.target as Element;
    if (t instanceof HTMLImageElement && t.matches(".media, .mermaid-img") && !t.closest("a")) return openLightbox(t.src, t.alt);
    const href = (e.target as Element).closest("a")?.getAttribute("href");
    if (!href?.startsWith("#")) return;
    e.preventDefault();
    let to = href.slice(1);
    try {
      to = decodeURIComponent(to);
    } catch {
      /* use it as written */
    }
    go(to);
  };

  const body = <div ref={root} className={`md ${className}`} dangerouslySetInnerHTML={html} onClick={onClick} />;
  if (!toc) return body;
  const top = Math.min(...heads.map((h) => h.level));
  return (
    <div className="doc-layout">
      {body}
      {heads.length >= 3 && (
        <nav className="toc" aria-label="Contents">
          {heads.map((h) => (
            <button key={h.slug} style={{ paddingLeft: 10 + (h.level - top) * 12 }} onClick={() => go(h.slug)}>
              {h.text}
            </button>
          ))}
        </nav>
      )}
    </div>
  );
});

function showDiagram(pre: HTMLElement, svg: string) {
  const box = pre.parentElement!;
  box.querySelector(".mermaid-img")?.remove();
  const img = document.createElement("img");
  img.className = "mermaid-img";
  img.alt = "diagram";
  img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  img.onerror = () => {
    img.remove();
    pre.hidden = false;
  };
  pre.hidden = true;
  box.append(img);
  const head = box.querySelector(".codeblock-head")!;
  if (head.querySelector(".flip")) return;
  const flip = document.createElement("button");
  flip.type = "button";
  flip.className = "flip";
  flip.textContent = "Source";
  flip.onclick = () => {
    const pic = box.querySelector<HTMLElement>(".mermaid-img");
    if (!pic) return;
    pre.hidden = !pre.hidden;
    pic.hidden = !pre.hidden;
    flip.textContent = pre.hidden ? "Source" : "Diagram";
  };
  head.lastElementChild!.before(flip);
}

/** Remote media loads only when this person asks for it. Their click loads it for them alone. */
function askFirst(a: HTMLAnchorElement) {
  const src = a.href;
  const kind = a.dataset.kind ?? "image";
  const alt = a.dataset.alt ?? "";
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "remote-load";
  btn.title = src;
  btn.textContent = `Load ${kind}${alt ? ` “${alt}”` : ""} from ${new URL(src).host}`;
  btn.onclick = (e) => {
    e.preventDefault();
    e.stopPropagation();
    const el = document.createElement(kind === "video" ? "video" : kind === "audio" ? "audio" : "img");
    el.className = "media";
    if (el instanceof HTMLImageElement) {
      el.alt = alt;
      el.referrerPolicy = "no-referrer";
    } else el.controls = true;
    el.onerror = () => {
      // Could not be shown here (private, or not really that kind of file): leave a way to open it.
      const link = document.createElement("a");
      link.href = src;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = `Couldn't load it here. Open ${alt || kind}`;
      el.replaceWith(link);
    };
    el.src = src;
    btn.replaceWith(el);
  };
  a.replaceWith(btn);
}

function useDark() {
  const q = "(prefers-color-scheme: dark)";
  const [dark, set] = useState(() => matchMedia(q).matches);
  useEffect(() => {
    const m = matchMedia(q);
    const on = () => set(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return dark;
}

function decorate(pre: HTMLElement, label: string, src: string) {
  const box = document.createElement("div");
  box.className = "codeblock";
  const head = document.createElement("div");
  head.className = "codeblock-head";
  const name = document.createElement("span");
  name.textContent = label;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.textContent = "Copy";
  btn.onclick = async () => {
    btn.textContent = (await copyText(src)) ? "Copied" : "Couldn't copy";
    setTimeout(() => (btn.textContent = "Copy"), 1500);
  };
  head.append(name, btn);
  pre.replaceWith(box);
  box.append(head, pre);
}
