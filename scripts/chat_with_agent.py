"""Talk to the running voice agent over text, end to end, without a microphone.

Joins the room as a participant, sends typed messages on the lk.chat topic (the
agent treats them like speech), and prints what the agent says back from its
transcription stream. Useful for smoke tests and CI on a machine with no audio.

    uv run python scripts/chat_with_agent.py "what needs me?" "show me the diff for the auth session"
"""

from __future__ import annotations

import asyncio
import sys
import time

import httpx
from livekit import rtc

SERVER = "http://127.0.0.1:7600"


async def main(messages: list[str], wait_s: float = 25.0) -> int:
    cfg = httpx.get(f"{SERVER}/api/config").json()
    tok = httpx.post(f"{SERVER}/api/token", json={"name": "smoke-test", "room": f"smoke-{int(time.time())}"}).json()
    room = rtc.Room()
    agent_text: list[str] = []
    done = asyncio.Event()

    async def on_text(reader: rtc.TextStreamReader, identity: str) -> None:
        text = await reader.read_all()
        attrs = reader.info.attributes or {}
        if attrs.get("lk.transcription_final") in (None, "true") and text.strip():
            if identity.startswith("agent"):
                agent_text.append(text.strip())
                print(f"\n  parley> {text.strip()}")
                done.set()

    room.register_text_stream_handler("lk.transcription", lambda r, i: asyncio.ensure_future(on_text(r, i)))
    await room.connect(cfg["livekit_url"], tok["token"])
    print(f"joined {tok['room']}; waiting for the agent…")
    for _ in range(100):
        if any(p.identity.startswith("agent") for p in room.remote_participants.values()):
            break
        await asyncio.sleep(0.2)
    else:
        print("agent never joined")
        return 1
    # Let the greeting play out first.
    try:
        await asyncio.wait_for(done.wait(), timeout=wait_s)
    except TimeoutError:
        print("no greeting within", wait_s, "s")
    for m in messages:
        done.clear()
        before = len(agent_text)
        print(f"\n  you> {m}")
        await room.local_participant.send_text(m, topic="lk.chat")
        deadline = time.time() + wait_s
        while time.time() < deadline and len(agent_text) == before:
            await asyncio.sleep(0.3)
        await asyncio.sleep(4)  # let a multi-part answer finish
    await room.disconnect()
    return 0 if agent_text else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:] or ["What needs me right now?"])))
