"""Fan-out of server events to every connected browser and to the voice agent."""

from __future__ import annotations

import asyncio
import json
from typing import Any


class Hub:
    def __init__(self) -> None:
        self._subs: set[asyncio.Queue[str]] = set()

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=1000)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subs.discard(q)

    async def publish(self, type_: str, payload: Any) -> None:
        msg = json.dumps({"type": type_, "payload": payload})
        for q in list(self._subs):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                # A client that stopped reading loses events, not the server.
                self._subs.discard(q)

    @property
    def listeners(self) -> int:
        return len(self._subs)
