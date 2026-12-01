"""Viktor (the AI coworker that lives in Slack) as a session source. Experimental.

Viktor has no public API, but it works in Slack threads, so a thread is a
session: Parley reads the thread, and steering posts a reply that @-mentions
Viktor. Configure with SLACK_BOT_TOKEN, VIKTOR_USER_ID and PARLEY_SLACK_CHANNEL.
The token needs channels:history, chat:write and users:read.
"""

from __future__ import annotations

import asyncio
import logging
import re

from .models import Session, SessionEvent, Status

log = logging.getLogger("parley.viktor")


def _plain(text: str) -> str:
    return re.sub(r"<@[A-Z0-9]+>", "", text or "").strip()


class ViktorSlackSource:
    def __init__(self, token: str, viktor_user_id: str, channel: str):
        from slack_sdk.web.async_client import AsyncWebClient

        self.client = AsyncWebClient(token=token)
        self.viktor = viktor_user_id
        self.channel = channel

    async def discover(self, limit: int = 15) -> list[tuple[Session, list[SessionEvent]]]:
        out: list[tuple[Session, list[SessionEvent]]] = []
        try:
            history = await self.client.conversations_history(channel=self.channel, limit=50)
        except Exception as e:  # noqa: BLE001 - a misconfigured token must not take Parley down
            log.warning("viktor discovery failed: %s", e)
            return out
        for msg in history.get("messages", []):
            if not msg.get("reply_count") and msg.get("user") != self.viktor:
                continue
            ts = msg["ts"]
            try:
                replies = await self.client.conversations_replies(channel=self.channel, ts=ts, limit=60)
            except Exception:  # noqa: BLE001
                continue
            msgs = replies.get("messages", [])
            if not any(
                m.get("user") == self.viktor or m.get("bot_profile", {}).get("name", "").lower() == "viktor"
                for m in msgs
            ):
                continue
            sid = f"vk_{ts.replace('.', '')}"
            events = []
            last_viktor, last_human = "", ""
            for m in msgs:
                is_viktor = (
                    m.get("user") == self.viktor
                    or m.get("bot_profile", {}).get("name", "").lower() == "viktor"
                )
                text = _plain(m.get("text", ""))
                if not text:
                    continue
                events.append(
                    SessionEvent(
                        session_id=sid,
                        kind="assistant" if is_viktor else "user",
                        text=text,
                        ts=int(float(m["ts"]) * 1000),
                    )
                )
                if is_viktor:
                    last_viktor = text
                else:
                    last_human = text
            last = msgs[-1] if msgs else msg
            viktor_spoke_last = last.get("user") == self.viktor
            status = Status.IDLE if viktor_spoke_last else Status.WORKING
            out.append(
                (
                    Session(
                        id=sid,
                        source="viktor",
                        title=_plain(msg.get("text", ""))[:70] or "Viktor thread",
                        repo="Slack",
                        status=status,
                        status_reason="Viktor replied" if viktor_spoke_last else "waiting for Viktor",
                        last_activity=int(float(last["ts"]) * 1000),
                        last_assistant=last_viktor[:4000],
                        last_user=last_human[:2000],
                    ),
                    events[-40:],
                )
            )
            if len(out) >= limit:
                break
            await asyncio.sleep(0)
        return out

    async def send(self, session_id: str, text: str, by: str) -> None:
        ts = session_id.removeprefix("vk_")
        thread_ts = f"{ts[:-6]}.{ts[-6:]}"
        author = f" (from {by})" if by and by != "parley" else ""
        await self.client.chat_postMessage(
            channel=self.channel, thread_ts=thread_ts, text=f"<@{self.viktor}> {text}{author}"
        )
