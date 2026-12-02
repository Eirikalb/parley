import createDOMPurify from "dompurify";
import { Marked } from "marked";
import { mediaKind } from "./media";

/**
 * Agents, repositories and Slack write this Markdown, so it is untrusted. Beyond blocking scripts:
 * - links open a new tab. Following one in this tab would hang up the call.
 * - remote images and videos wait for a click. Loading one tells its server (and whatever is in its URL) that you looked.
 * - no inline styles, classes or form controls, so text can't imitate Parley's own Approve button.
 */
const purify = createDOMPurify(window);
const CLASS = /^(language-[\w+#.-]+|table-wrap|task|box|box-on|callout|callout-(note|tip|important|warning|caution)|callout-title|img-link|deadlink|remote|media)$/;

purify.addHook("afterSanitizeAttributes", (el) => {
  if (el.hasAttribute("class")) {
    const keep = [...el.classList].filter((c) => CLASS.test(c));
    if (keep.length) el.setAttribute("class", keep.join(" "));
    else el.removeAttribute("class");
  }
  if (el.tagName === "A" && el.hasAttribute("href") && !el.getAttribute("href")!.startsWith("#")) {
    el.setAttribute("target", "_blank");
    el.setAttribute("rel", "noopener noreferrer");
  }
  if (/^(IMG|VIDEO|AUDIO)$/.test(el.tagName) && !/^(data:image\/|\/api\/artifacts\/ar_\w+\/assets\/\d+$)/i.test(el.getAttribute("src") ?? "")) el.remove();
});

const chat = new Marked({ gfm: true, breaks: true });
const doc = new Marked({ gfm: true, breaks: false });

const slug = (s: string) => s.trim().toLowerCase().replace(/[^\p{L}\p{N}\s_-]/gu, "").replace(/\s/g, "-");

function player(d: Document, src: string, kind: string, alt: string, from: Element): Element {
  const el = d.createElement(kind === "video" ? "video" : kind === "audio" ? "audio" : "img");
  el.setAttribute("src", src);
  el.className = "media";
  if (kind === "image") el.setAttribute("alt", alt);
  else {
    el.setAttribute("controls", "");
    el.setAttribute("preload", "metadata");
  }
  for (const k of ["width", "height"]) {
    const v = from.getAttribute(k);
    if (v && /^\d+%?$/.test(v)) el.setAttribute(k, v);
  }
  return el;
}

/** A placeholder Markdown.tsx turns into a "load" button. Without scripts it is a plain link. */
function remote(d: Document, src: string, kind: string, alt: string): Element {
  const a = d.createElement("a");
  a.className = "remote";
  a.setAttribute("href", src);
  a.setAttribute("data-kind", kind);
  a.setAttribute("data-alt", alt);
  a.textContent = `${kind}: ${alt || src.split("/").pop() || src}`;
  return a;
}

/** Parsed into an inert document: nothing loads or runs while we reshape it. */
function reshape(html: string, asset: (ref: string) => string | null): string {
  const d = new DOMParser().parseFromString(html, "text/html");

  const seen = new Map<string, number>();
  d.querySelectorAll("h1,h2,h3,h4,h5,h6").forEach((h) => {
    const base = slug(h.textContent ?? "");
    const n = seen.get(base) ?? 0;
    seen.set(base, n + 1);
    h.setAttribute("data-slug", n ? `${base}-${n}` : base);
  });

  d.querySelectorAll("picture").forEach((p) => {
    const img = p.querySelector("img");
    if (img) p.replaceWith(img);
  });
  d.querySelectorAll("img,video,audio").forEach((el) => {
    const src = (el.getAttribute("src") ?? el.querySelector("source")?.getAttribute("src") ?? "").trim();
    if (el.tagName === "IMG" && /^data:image\//i.test(src)) return;
    const local = asset(src);
    const alt = el.getAttribute("alt") ?? "";
    if (local) el.replaceWith(player(d, local, mediaKind(src) ?? "image", alt, el));
    else if (/^https?:\/\//i.test(src)) el.replaceWith(remote(d, src, el.tagName === "IMG" ? "image" : el.tagName === "VIDEO" ? "video" : "audio", alt));
    else {
      const gone = d.createElement("span");
      gone.className = "img-link";
      gone.title = src;
      gone.textContent = `not found: ${alt || src || "media"}`;
      el.replaceWith(gone);
    }
  });
  // GitHub shows a video when its address stands alone in a paragraph.
  d.querySelectorAll("p > a:only-child").forEach((a) => {
    const href = a.getAttribute("href") ?? "";
    if (a.parentElement!.textContent?.trim() !== href) return;
    const kind = /^https:\/\/github\.com\/user-attachments\/assets\//.test(href) ? "video" : mediaKind(href);
    if (kind === "video" || kind === "audio") a.replaceWith(remote(d, href, kind, ""));
  });

  // "./docs/x.md" would resolve against Parley's own address. Show where it points instead.
  d.querySelectorAll("a[href]").forEach((a) => {
    const href = a.getAttribute("href")!;
    if (/^(https?:|mailto:|#)/i.test(href)) return;
    const el = d.createElement("span");
    el.className = "deadlink";
    el.title = href;
    el.append(...a.childNodes);
    a.replaceWith(el);
  });

  d.querySelectorAll('input[type="checkbox"]').forEach((i) => {
    const on = i.hasAttribute("checked");
    const el = d.createElement("span");
    el.className = on ? "box box-on" : "box";
    el.setAttribute("role", "img");
    el.setAttribute("aria-label", on ? "done" : "not done");
    i.closest("li")?.classList.add("task");
    i.replaceWith(el);
  });

  d.querySelectorAll("table").forEach((t) => {
    const w = d.createElement("div");
    w.className = "table-wrap";
    t.replaceWith(w);
    w.append(t);
  });

  // GitHub callouts: > [!WARNING]
  d.querySelectorAll("blockquote > p:first-child").forEach((p) => {
    const first = p.firstChild;
    const m = first?.nodeType === Node.TEXT_NODE && /^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\][ \t]*(\n|$)/.exec(first.textContent ?? "");
    if (!m) return;
    const kind = m[1]!.toLowerCase();
    first!.textContent = first!.textContent!.slice(m[0].length);
    if (p.firstElementChild?.tagName === "BR" && !first!.textContent) p.firstElementChild.remove();
    const title = d.createElement("div");
    title.className = "callout-title";
    title.textContent = kind[0]!.toUpperCase() + kind.slice(1);
    p.parentElement!.className = `callout callout-${kind}`;
    p.before(title);
    if (!p.textContent?.trim() && !p.children.length) p.remove();
  });

  return d.body.innerHTML;
}

/** `doc` is for files, where a single newline is only a wrapped line. In messages it is a line break. */
export function md(text: string, flavor: "chat" | "doc" = "chat", asset: (ref: string) => string | null = () => null): string {
  let src = text || "";
  if (flavor === "doc") {
    const front = /^---\r?\n([\s\S]*?)\r?\n---\r?\n/.exec(src);
    if (front && !front[1]!.includes("```")) src = "```yaml\n" + front[1] + "\n```\n\n" + src.slice(front[0].length);
  }
  const html = (flavor === "doc" ? doc : chat).parse(src, { async: false }) as string;
  // Sanitizing comes last, so nothing reshape() does can reopen a hole.
  return purify.sanitize(reshape(html, asset), {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ["style", "form", "input", "button", "textarea", "select", "option", "dialog", "source", "track", "picture"],
    FORBID_ATTR: ["autoplay", "loop", "style", "srcset", "background", "poster", "id", "name", "popover", "popovertarget"],
  });
}
