"""The Viktor adapter, against a fake Slack client (no token or network needed)."""

from parley.sessions.models import Status
from parley.sessions.viktor_slack import ViktorSlackSource

VIKTOR = "UVIKTOR"


class FakeSlack:
    def __init__(self):
        self.posted = []

    async def conversations_history(self, channel, limit):
        return {
            "messages": [
                {"ts": "1764600000.000100", "user": "UHUMAN", "text": "<@UVIKTOR> pull last week's signups into a sheet", "reply_count": 2},
                {"ts": "1764600100.000200", "user": "UHUMAN", "text": "lunch?", "reply_count": 0},
            ]
        }

    async def conversations_replies(self, channel, ts, limit):
        return {
            "messages": [
                {"ts": "1764600000.000100", "user": "UHUMAN", "text": "<@UVIKTOR> pull last week's signups into a sheet"},
                {"ts": "1764600060.000100", "user": VIKTOR, "text": "Done: 412 signups, sheet linked. Want a chart too?"},
            ]
        }

    async def chat_postMessage(self, channel, thread_ts, text):
        self.posted.append((channel, thread_ts, text))


async def test_threads_with_viktor_become_sessions():
    src = ViktorSlackSource.__new__(ViktorSlackSource)
    src.client, src.viktor, src.channel = FakeSlack(), VIKTOR, "C1"
    found = await src.discover()
    assert len(found) == 1  # the lunch message has no thread with Viktor
    s, events = found[0]
    assert s.source == "viktor" and s.id == "vk_1764600000000100"
    assert s.status == Status.IDLE  # Viktor spoke last
    assert s.last_assistant.startswith("Done: 412 signups")
    assert "<@" not in s.title and [e.kind for e in events] == ["user", "assistant"]


async def test_steering_replies_in_the_thread_and_mentions_viktor():
    src = ViktorSlackSource.__new__(ViktorSlackSource)
    src.client, src.viktor, src.channel = FakeSlack(), VIKTOR, "C1"
    await src.send("vk_1764600000000100", "yes, add a weekly chart", by="Kari")
    channel, thread_ts, text = src.client.posted[0]
    assert channel == "C1" and thread_ts == "1764600000.000100"
    assert text == "<@UVIKTOR> yes, add a weekly chart (from Kari)"
