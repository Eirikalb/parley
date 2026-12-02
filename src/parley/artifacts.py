"""Things the voice agent can put on screen. Voice is for deciding; the screen is for checking.

Nothing here is read aloud. The agent says "the diff is on your screen" and the
artifact lands in every participant's stage.
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from urllib.parse import unquote

from .sessions.models import Artifact, Session, SessionEvent

MAX_DIFF = 120_000
MAX_FILE = 80_000
MAX_ASSETS = 60
MAX_MEDIA = 200_000_000

# What a browser can show without running anything. SVG is served under a policy that disables it as a page.
MEDIA = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".pdf": "application/pdf",
}
_MD_IMAGE = re.compile(r"!\[[^\]]*\]\(\s*(?:<([^>\n]+)>|([^)\s]+))")
_HTML_SRC = re.compile(r"""<(?:img|video|audio|source)\b[^>]*?\bsrc\s*=\s*["']([^"']+)["']""", re.I)


def _media_file(root: Path, base: Path, ref: str) -> Path | None:
    """The media file `ref` points at, if it is one and really is inside the repository (symlinks included)."""
    try:
        clean = unquote(re.split(r"[?#]", ref, maxsplit=1)[0])
        target = ((root / clean.lstrip("/")) if clean.startswith("/") else (base / clean)).resolve()
        ok = (
            root in target.parents
            and target.suffix.lower() in MEDIA
            and target.is_file()
            and target.stat().st_size <= MAX_MEDIA
        )
    except (OSError, ValueError):
        return None
    return target if ok else None


def attach_media(art: Artifact, root: Path, base: Path) -> Artifact:
    """Make the images and videos a Markdown artifact mentions fetchable, and nothing else in the repository."""
    refs = [a or b for a, b in _MD_IMAGE.findall(art.content)] + _HTML_SRC.findall(art.content)
    for ref in dict.fromkeys(refs):
        if len(art.assets) >= MAX_ASSETS:
            break
        if re.match(r"[a-z][a-z0-9+.-]*:|//", ref, re.I):
            continue
        if found := _media_file(root, base, ref):
            art.assets.append(ref)
            art._files.append(found)
    return art


def asset_file(art: Artifact, index: int) -> tuple[Path, str] | None:
    """Checked again when served: the file may have been replaced by a link since it was shown."""
    if not 0 <= index < len(art._files):
        return None
    p = art._files[index]
    if not p.is_file() or p.resolve() != p:
        return None
    return p, MEDIA[p.suffix.lower()]


async def _git(cwd: str, *args: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        "git", "-C", cwd, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
    return out.decode("utf-8", "replace")


async def diff_artifact(s: Session) -> Artifact:
    cwd = os.path.expanduser(s.cwd)
    if not s.cwd or not Path(cwd).exists():
        return Artifact(
            kind="diff",
            title=f"Changes in {s.repo or s.title}",
            session_id=s.id,
            content="(No working directory to diff for this session.)",
            language="text",
        )
    status = await _git(cwd, "status", "--short")
    stat = await _git(cwd, "diff", "HEAD", "--stat")
    patch = await _git(cwd, "diff", "HEAD")
    if len(patch) > MAX_DIFF:
        patch = patch[:MAX_DIFF] + "\n… (diff truncated)"
    body = patch or "(No uncommitted changes against HEAD.)"
    header = f"# {s.repo} · {s.branch or 'detached'}\n\n" if s.repo else ""
    content = f"{header}{stat.strip()}\n\n{status.strip()}\n\n{body}" if stat or status else body
    return Artifact(
        kind="diff",
        title=f"Changes in {s.repo or s.title}",
        session_id=s.id,
        content=content,
        language="diff",
    )


def message_artifact(s: Session) -> Artifact:
    art = Artifact(
        kind="message",
        title=f"{s.title}: last message",
        session_id=s.id,
        content=s.last_assistant or "(No message yet.)",
    )
    if s.cwd:
        root = Path(os.path.expanduser(s.cwd)).resolve()
        attach_media(art, root, root)
    return art


def transcript_artifact(s: Session, events: list[SessionEvent]) -> Artifact:
    recent = events[-40:]
    lines = []
    for e in recent:
        who = {
            "user": f"**{e.by or 'You'}**",
            "assistant": "**Agent**",
            "tool": "`tool`",
            "result": "**Result**",
            "error": "**Error**",
            "approval": "**Approval**",
            "note": "_note_",
        }.get(e.kind, e.kind)
        lines.append(f"{who}: {e.text}")
    return Artifact(
        kind="transcript",
        title=f"{s.title}: recent activity",
        session_id=s.id,
        content="\n\n".join(lines) or "(Nothing yet.)",
        events=recent,
    )


def file_artifact(s: Session, rel_path: str) -> Artifact:
    root = Path(os.path.expanduser(s.cwd)).resolve()
    target = (root / rel_path).resolve()
    if root not in target.parents and target != root:
        return Artifact(
            kind="file",
            title=rel_path,
            session_id=s.id,
            content="(That path is outside the session's repository.)",
            language="text",
        )
    if not target.is_file():
        return Artifact(
            kind="file",
            title=rel_path,
            session_id=s.id,
            content=f"(No such file: {rel_path})",
            language="text",
        )
    suffix = target.suffix.lower()
    if suffix in MEDIA and suffix != ".svg":
        found = _media_file(root, root, "/" + target.relative_to(root).as_posix().replace("%", "%25").replace("?", "%3F").replace("#", "%23"))
        if not found:
            return Artifact(
                kind="file", title=rel_path, session_id=s.id, content="(That file is too large to show.)", language="text"
            )
        art = Artifact(
            kind="file",
            title=rel_path,
            session_id=s.id,
            content="",
            language=MEDIA[suffix].split("/")[0] if suffix != ".pdf" else "pdf",
            assets=[target.name],
        )
        art._files.append(found)
        return art
    with target.open("rb") as f:
        if b"\0" in f.read(8000):
            return Artifact(
                kind="file", title=rel_path, session_id=s.id, content="(That is a binary file.)", language="text"
            )
    text = target.read_text("utf-8", "replace")
    if len(text) > MAX_FILE:
        text = text[:MAX_FILE] + "\n… (truncated)"
    art = Artifact(
        kind="file",
        title=rel_path,
        session_id=s.id,
        content=text,
        language=target.suffix.lstrip(".") or "text",
    )
    return attach_media(art, root, target.parent) if suffix in (".md", ".mdx", ".markdown") else art
