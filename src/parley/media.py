"""Files people hand to a session, turned into what Claude Code can actually take in.

Claude accepts images (JPEG, PNG, GIF, WebP), PDFs and plain text inline. It
rejects video outright, so a video goes in as timestamped still frames. Every
attachment also goes in as a path: whatever doesn't fit inline (a notebook, an
archive, a huge log), Claude can open with its own tools.

Everything inlined is decoded here first. One corrupt image or encrypted PDF
in a conversation is resent on every later turn, and each of those turns fails.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import math
import re
import shutil
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .sessions.models import new_id

log = logging.getLogger("parley.media")

MAX_UPLOAD = 500 * 1024 * 1024
MAX_PER_MESSAGE = 20
KEEP_DAYS = 14

# An image may be 10 MB as base64 on the Claude API and 5 MB on Bedrock; this fits both. Above 20 images
# in a conversation neither side may exceed 3000 px, and Claude scales anything over 2576 px down anyway.
MAX_IMAGE_BYTES = 3_600_000
MAX_EDGE = 2576
FRAME_EDGE = 1280
MAX_FRAMES = 16
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 100
MAX_TEXT_BYTES = 100_000
MAX_INLINE = 20 * 1024 * 1024  # per message, leaving room in the request for the rest of the conversation

NATIVE_IMAGES = {"JPEG": "image/jpeg", "PNG": "image/png", "GIF": "image/gif", "WEBP": "image/webp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".mpg", ".mpeg", ".ogv", ".wmv", ".3gp"}
# Text as far as bytes go, but Claude's own reader shows these better than raw text would.
READ_BY_PATH = {".ipynb"}


class MediaError(ValueError):
    """The file can't be taken in; the message says why."""


@dataclass
class Attachment:
    id: str
    name: str
    path: Path
    size: int
    kind: str = "file"  # image | pdf | text | video | file
    note: str = ""  # what Claude gets, in words
    blocks: list[dict[str, Any]] = field(default_factory=list)
    preview: bytes = b""  # a JPEG
    created: float = field(default_factory=time.time)

    @property
    def inline_size(self) -> int:
        return sum(len(b.get("source", {}).get("data", "")) for b in self.blocks)

    def public(self) -> dict[str, Any]:
        """What everyone on the call may know: no path, no content."""
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "size": self.size,
            "note": self.note,
            "preview": bool(self.preview),
        }


def safe_name(name: str) -> str:
    name = re.split(r"[/\\]", name)[-1]
    name = re.sub(r"[^\w .()\-]", "_", name).strip(" .")
    stem, dot, ext = name.rpartition(".")
    return f"{stem[:100]}.{ext[:12]}" if dot and stem else (name[:100] or "file")


def _b64(data: bytes) -> str:
    return base64.standard_b64encode(data).decode()


def image_block(data: bytes, media_type: str) -> dict[str, Any]:
    return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": _b64(data)}}


def _jpeg(img: Any, edge: int, quality: int = 85) -> bytes:
    from PIL import Image

    img = img.copy()
    img.thumbnail((edge, edge))
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        flat = Image.new("RGB", img.size, "white")
        flat.paste(img, mask=img.getchannel("A"))
        img = flat
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=quality)
    return out.getvalue()


def _prepare_image(a: Attachment) -> bool:
    import pillow_heif
    from PIL import Image, ImageOps

    pillow_heif.register_heif_opener()
    try:
        with Image.open(a.path) as img:
            img.load()
            fmt, size, animated = img.format or "", img.size, getattr(img, "is_animated", False)
            upright = ImageOps.exif_transpose(img)
            turned = upright.size != size or img.getexif().get(0x0112, 1) != 1
            a.preview = _jpeg(upright, 480, 75)
            fits = max(size) <= MAX_EDGE and a.size <= MAX_IMAGE_BYTES
            if fmt in NATIVE_IMAGES and fits and not turned:
                data, media_type = a.path.read_bytes(), NATIVE_IMAGES[fmt]
            else:
                data, media_type = _fit(upright, lossless=fmt != "JPEG")
    except Exception as e:  # noqa: BLE001 - Pillow raises many types on bad input
        log.info("not an image Claude can take: %s (%s)", a.name, e)
        a.preview = b""
        return False
    a.kind = "image"
    a.blocks = [image_block(data, media_type)]
    a.note = f"{size[0]}×{size[1]} image" + (", first frame only" if animated else "")
    return True


def _fit(img: Any, lossless: bool) -> tuple[bytes, str]:
    if lossless:  # screenshots and diagrams: JPEG smears their text
        small = img.copy()
        small.thumbnail((MAX_EDGE, MAX_EDGE))
        if small.mode not in ("RGB", "RGBA"):
            small = small.convert("RGBA")
        out = io.BytesIO()
        small.save(out, "PNG", optimize=True)
        if out.tell() <= MAX_IMAGE_BYTES:
            return out.getvalue(), "image/png"
    for edge, quality in ((MAX_EDGE, 90), (MAX_EDGE, 75), (1568, 75), (1024, 70)):
        data = _jpeg(img, edge, quality)
        if len(data) <= MAX_IMAGE_BYTES:
            break
    return data, "image/jpeg"


def _prepare_pdf(a: Attachment) -> bool:
    from pypdf import PdfReader

    a.kind = "pdf"
    try:
        reader = PdfReader(a.path)
        if reader.is_encrypted:
            a.note = "password-protected PDF, sent as a file path"
            return True
        pages = len(reader.pages)
    except Exception as e:  # noqa: BLE001 - pypdf raises many types on bad input
        log.info("unreadable pdf %s: %s", a.name, e)
        a.note = "PDF that could not be parsed, sent as a file path"
        return True
    a.note = f"{pages}-page PDF"
    if pages and pages <= MAX_PDF_PAGES and a.size <= MAX_PDF_BYTES:
        data = _b64(a.path.read_bytes())
        source = {"type": "base64", "media_type": "application/pdf", "data": data}
        a.blocks = [{"type": "document", "source": source, "title": a.name}]
    else:
        a.note += ", too big to send whole; Claude reads it page by page"
    return True


def _clock(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def _end_time(container: Any, stream: Any) -> float:
    """Screen recordings made in a browser carry no duration, so read it off the last packet."""
    if container.duration:
        return container.duration / 1_000_000
    end = 0.0
    for p in container.demux(stream):
        if p.pts is not None:
            end = max(end, float((p.pts + (p.duration or 0)) * p.time_base))
    return end


def _still(frame: Any) -> Any:
    """Scaled while decoding: turning a full-size screen frame into a picture first is several times slower."""
    k = min(1.0, FRAME_EDGE / max(frame.width, frame.height))
    size = (max(1, round(frame.width * k)), max(1, round(frame.height * k)))
    return frame.reformat(width=size[0], height=size[1], format="rgb24", interpolation="AREA").to_image()


def video_frames(path: Path, max_frames: int = MAX_FRAMES) -> tuple[float, list[tuple[float, Any]]]:
    """Evenly spaced stills: about one a second for a short clip, `max_frames` across a long one."""
    import av

    with av.open(str(path)) as c:
        if not c.streams.video:
            raise MediaError("no picture in this file")
        end = _end_time(c, c.streams.video[0])
        seekable = bool(c.duration)
    n = max(2, min(max_frames, math.ceil(end) + 1))
    last = max(0.0, end - 0.1)
    targets = [last * i / (n - 1) for i in range(n)]
    out: list[tuple[float, Any]] = []
    with av.open(str(path)) as c:
        stream = c.streams.video[0]
        stream.thread_type = "AUTO"
        start = float((stream.start_time or 0) * stream.time_base)
        if seekable and end > 60:
            for t in targets:
                c.seek(int((t + start) / stream.time_base), stream=stream)
                best = None
                for f in c.decode(stream):
                    best = f
                    if (f.time or 0) - start >= t - 0.01:
                        break
                if best is not None:
                    out.append((max(0.0, (best.time or 0) - start), _still(best)))
        else:
            todo, f = list(targets), None
            for f in c.decode(stream):
                if todo and (f.time or 0) - start >= todo[0] - 0.01:
                    out.append((max(0.0, (f.time or 0) - start), _still(f)))
                    while todo and (f.time or 0) - start >= todo[0] - 0.01:
                        todo.pop(0)
            if f is not None and todo:
                out.append((max(0.0, (f.time or 0) - start), _still(f)))
    frames: list[tuple[float, Any]] = []
    for t, img in out:
        if not frames or t > frames[-1][0]:
            frames.append((t, img))
    if not frames:
        raise MediaError("no frames could be decoded")
    return end, frames


def _prepare_video(a: Attachment) -> bool:
    try:
        end, frames = video_frames(a.path)
    except Exception as e:  # noqa: BLE001 - PyAV raises many types on bad input
        log.info("could not decode %s: %s", a.name, e)
        return False
    a.kind = "video"
    a.note = f"{_clock(end)} video, sent as {len(frames)} still frames without sound"
    a.preview = _jpeg(frames[0][1], 480, 75)
    for t, img in frames:
        a.blocks.append({"type": "text", "text": _tag(f"frame at {_clock(t)}")})
        a.blocks.append(image_block(_jpeg(img, FRAME_EDGE, 80), "image/jpeg"))
    return True


def _prepare_text(a: Attachment) -> bool:
    with a.path.open("rb") as f:
        head = f.read(MAX_TEXT_BYTES + 1)
    if b"\0" in head:
        return False
    if a.size > MAX_TEXT_BYTES:
        try:
            head[:-4].decode()
        except UnicodeDecodeError as e:
            if e.start < len(head) - 8:
                return False
        a.kind, a.note = "text", "long text, sent as a file path"
        return True
    try:
        text = head.decode()
    except UnicodeDecodeError:
        return False
    a.kind, a.note = "text", "text"
    if text.strip():
        source = {"type": "text", "media_type": "text/plain", "data": text}
        a.blocks = [{"type": "document", "source": source, "title": a.name}]
    return True


def prepare(a: Attachment) -> Attachment:
    ext = a.path.suffix.lower()
    with a.path.open("rb") as f:
        magic = f.read(1024)
    if b"%PDF-" in magic:
        _prepare_pdf(a)
    elif ext in READ_BY_PATH:
        a.note = "sent as a file path; Claude opens it with its own reader"
    elif ext in VIDEO_EXT and _prepare_video(a):
        pass
    elif _prepare_text(a) or _prepare_image(a) or _prepare_video(a):
        pass
    if not a.note:
        a.kind, a.note = "file", "sent as a file path; Claude opens it with its own tools"
    return a


def _tag(text: str) -> str:
    # Tagged so it doesn't read as the human's words in a transcript (see clean_prompt).
    return f"<parley-attachment>{text}</parley-attachment>"


def content_for(text: str, attachments: list[Attachment], screen: str = "") -> str | list[dict[str, Any]]:
    """What to send as the user message: plain text, or blocks with the files ahead of the words."""
    if not attachments and not screen:
        return text
    blocks: list[dict[str, Any]] = []
    room = MAX_INLINE
    for a in attachments:
        fits = a.inline_size <= room
        where = f"{a.name}: {a.note}. The original is at {a.path}"
        blocks.append({"type": "text", "text": _tag(where if fits else f"{where}. Not inlined, open it there.")})
        if fits:
            room -= a.inline_size
            blocks.extend(a.blocks)
    if screen:
        blocks.append({"type": "text", "text": _tag(screen)})
    blocks.append({"type": "text", "text": text or "Have a look at what I attached."})
    return blocks


class MediaStore:
    def __init__(self, root: Path):
        self.root = root
        self.items: dict[str, Attachment] = {}

    def sweep(self) -> None:
        if not self.root.is_dir():
            return
        cutoff = time.time() - KEEP_DAYS * 86400
        for d in self.root.iterdir():
            if d.is_dir() and d.name.startswith("at_") and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)

    async def save(self, name: str, chunks: AsyncIterator[bytes]) -> Attachment:
        aid, name = new_id("at"), safe_name(name)
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)
        folder = self.root / aid
        folder.mkdir()
        path, size = folder / name, 0
        try:
            with path.open("wb") as f:
                async for chunk in chunks:
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise MediaError(f"{name} is over {MAX_UPLOAD // 1024 // 1024} MB")
                    f.write(chunk)
            if not size:
                raise MediaError(f"{name} is empty")
            a = await asyncio.to_thread(prepare, Attachment(id=aid, name=name, path=path, size=size))
        except BaseException:  # a cancelled upload leaves nothing behind either
            shutil.rmtree(folder, ignore_errors=True)
            raise
        self.items[aid] = a
        return a

    def get(self, ids: list[str]) -> list[Attachment]:
        if len(ids) > MAX_PER_MESSAGE:
            raise MediaError(f"at most {MAX_PER_MESSAGE} files in one message")
        missing = [i for i in ids if i not in self.items]
        if missing:
            raise MediaError("an attachment is no longer available; attach it again")
        return [self.items[i] for i in ids]
