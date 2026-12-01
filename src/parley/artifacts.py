"""Things the voice agent can put on screen. Voice is for deciding; the screen is for checking.

Nothing here is read aloud. The agent says "the diff is on your screen" and the
artifact lands in every participant's stage.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from .sessions.models import Artifact, Session, SessionEvent

MAX_DIFF = 120_000
MAX_FILE = 80_000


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
    return Artifact(
        kind="message",
        title=f"{s.title}: last message",
        session_id=s.id,
        content=s.last_assistant or "(No message yet.)",
    )


def transcript_artifact(s: Session, events: list[SessionEvent]) -> Artifact:
    lines = []
    for e in events[-40:]:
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
    text = target.read_text("utf-8", "replace")
    if len(text) > MAX_FILE:
        text = text[:MAX_FILE] + "\n… (truncated)"
    return Artifact(
        kind="file",
        title=rel_path,
        session_id=s.id,
        content=text,
        language=target.suffix.lstrip(".") or "text",
    )
