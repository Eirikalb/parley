export type MediaKind = "image" | "video" | "audio" | "pdf";

const KINDS: Record<string, MediaKind> = {
  png: "image", jpg: "image", jpeg: "image", gif: "image", webp: "image", avif: "image", svg: "image",
  mp4: "video", m4v: "video", webm: "video", mov: "video", mp3: "audio", m4a: "audio", wav: "audio", ogg: "audio", pdf: "pdf",
};

export function mediaKind(ref: string): MediaKind | null {
  const ext = /\.([a-z0-9]+)$/i.exec(ref.replace(/[?#].*$/, ""))?.[1]?.toLowerCase() ?? "";
  return Object.hasOwn(KINDS, ext) ? KINDS[ext]! : null;
}
