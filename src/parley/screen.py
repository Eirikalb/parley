"""The host's shared screen, as Claude sees it.

The browser captures and sends about a frame a second. Frames live in memory
only, and only the sessions the host picked can look. Claude looks when it
wants to, through a tool; nothing is pushed into a conversation unasked.
"""

from __future__ import annotations

import asyncio
import base64
import io
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

from .media import MAX_EDGE, MAX_IMAGE_BYTES, MediaError, _fit

MAX_FRAME_BYTES = 8 * 1024 * 1024
KEEP_FRAMES = 30
STALE_AFTER_S = 15
MAX_LOOK_BACK = 6
TOOL = "mcp__parley__view_screen"


def check_frame(data: bytes) -> bytes:
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            if img.format != "JPEG":
                raise MediaError("screen frames must be JPEG")
            if max(img.size) > MAX_EDGE or len(data) > MAX_IMAGE_BYTES:
                return _fit(img, lossless=False)[0]
    except MediaError:
        raise
    except Exception as e:  # noqa: BLE001 - Pillow raises many types on bad input
        raise MediaError("not a readable screen frame") from e
    return data


class ScreenShare:
    def __init__(self) -> None:
        self.share_id = ""
        self.by = ""
        self.sessions: set[str] = set()
        self.frames: deque[tuple[float, bytes]] = deque(maxlen=KEEP_FRAMES)
        self.seen = 0.0  # when the browser last reported in, even with nothing new to show

    def start(self, share_id: str, sessions: list[str], by: str) -> None:
        if share_id != self.share_id:
            self.stop()
            self.share_id = share_id
            self.seen = time.time()
        self.sessions, self.by = set(sessions), by

    def stop(self) -> None:
        self.share_id, self.by = "", ""
        self.sessions.clear()
        self.frames.clear()

    def add(self, share_id: str, data: bytes) -> None:
        if not share_id or share_id != self.share_id:
            raise MediaError("this screen share has ended")
        self.seen = time.time()
        if data and (not self.frames or self.frames[-1][1] != data):
            self.frames.append((self.seen, data))

    @property
    def stale(self) -> bool:
        return bool(self.share_id) and time.time() - self.seen > STALE_AFTER_S

    def shared_with(self, sid: str) -> bool:
        return bool(self.share_id) and not self.stale and sid in self.sessions

    def latest(self) -> bytes | None:
        return self.frames[-1][1] if self.frames and not self.stale else None

    def look(self, sid: str, seconds: float = 0) -> list[tuple[float, bytes]]:
        """(seconds ago, JPEG), oldest first. Empty when this session may not look or nothing has arrived."""
        if not self.shared_with(sid) or not self.frames:
            return []
        now = time.time()
        # The last frame is still what is on screen, however long ago it last changed.
        picked = [f for f in self.frames if now - f[0] <= seconds] or [self.frames[-1]]
        if seconds <= 0:
            picked = picked[-1:]
        if len(picked) > MAX_LOOK_BACK:
            step = (len(picked) - 1) / (MAX_LOOK_BACK - 1)
            picked = [picked[round(i * step)] for i in range(MAX_LOOK_BACK)]
        return [(now - t, data) for t, data in picked]

    def public(self) -> dict[str, Any]:
        return {"active": bool(self.share_id), "by": self.by, "sessions": sorted(self.sessions)}


def screen_server(share: ScreenShare, sid: str, on_look: Callable[[], Awaitable[None]]) -> Any:
    """An in-process MCP server giving one session a tool to look at the shared screen."""
    from claude_agent_sdk import ToolAnnotations, create_sdk_mcp_server, tool

    @tool(
        "view_screen",
        "See what is on the human's screen right now. Works while they share it with this session through "
        "Parley. Use it when they refer to their screen, or to check a visual result they have open.",
        {
            "type": "object",
            "properties": {
                "seconds": {
                    "type": "number",
                    "description": "0 (default) for the screen now. Up to 30 to see how it changed over the last seconds.",
                }
            },
        },
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    async def view_screen(args: dict[str, Any]) -> dict[str, Any]:
        try:
            seconds = min(30.0, max(0.0, float(args.get("seconds") or 0)))
        except (TypeError, ValueError):
            seconds = 0.0
        # A share that just started has no frame yet for a moment.
        for _ in range(20):
            frames = share.look(sid, seconds)
            if frames or not share.shared_with(sid):
                break
            await asyncio.sleep(0.1)
        if not frames:
            text = "The human is not sharing their screen with this session. Ask them to share it from Parley."
            return {"content": [{"type": "text", "text": text}], "is_error": True}
        await on_look()
        content: list[dict[str, Any]] = []
        for age, data in frames:
            if len(frames) > 1:
                content.append({"type": "text", "text": f"{age:.0f} seconds ago:"})
            content.append(
                {"type": "image", "data": base64.standard_b64encode(data).decode(), "mimeType": "image/jpeg"}
            )
        return {"content": content}

    return create_sdk_mcp_server("parley", tools=[view_screen])
