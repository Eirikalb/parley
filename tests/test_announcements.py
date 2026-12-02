"""What the server calls news: once per request, and only once a terminal session's quiet is real."""

import asyncio
from collections import deque

from parley.config import Settings
from parley.jev.client import JevClient
from parley.sessions import claude_code as cc
from parley.sessions.manager import SETTLE_S, SessionManager
from parley.sessions.models import Delivery, Session, Status
from parley.simulate import run


class FakeHub:
    def __init__(self):
        self.sent = []

    async def publish(self, kind, data):
        self.sent.append((kind, data))

    def news(self):
        return [d for k, d in self.sent if k == "announcement"]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def manager():
    hub, clock = FakeHub(), Clock()
    m = SessionManager(Settings(demo=False), hub, JevClient(""))  # no key: heuristic triage
    m.clock, m._baselined = clock, True
    return m, hub, clock


def terminal(status, last_user="Fix the login bug", last_assistant="Fixed it. 12 tests passed.", turns=1):
    return Session(
        id="t1",
        source="claude-code",
        title="Login bug",
        repo="web",
        status=status,
        last_user=last_user,
        last_assistant=last_assistant,
        turns=turns,
    )


async def seen(m, s):
    await m._ingest(s, [])


def test_a_quiet_transcript_is_news_only_once_the_quiet_holds():
    async def go():
        m, hub, clock = manager()
        await seen(m, terminal(Status.WORKING))
        await seen(m, terminal(Status.IDLE))
        clock.t += 5
        await seen(m, terminal(Status.WORKING, last_assistant="Now the redirect."))  # it was only thinking
        await m.tick()
        assert hub.news() == []
        await seen(m, terminal(Status.IDLE, last_assistant="Done. 12 tests passed."))
        clock.t += SETTLE_S[Status.IDLE]
        await m.tick()
        assert [a["category"] for a in hub.news()] == ["finished"]

    asyncio.run(go())


def test_a_turn_ending_is_announced_once_per_request():
    async def go():
        m, hub, clock = manager()
        for i in range(3):  # settles, wakes, settles again: same request
            await seen(m, terminal(Status.WORKING, last_assistant=f"step {i}"))
            await seen(m, terminal(Status.IDLE, last_assistant=f"Done {i}. 12 tests passed."))
            clock.t += 60
            await m.tick()
        assert len(hub.news()) == 1
        await seen(m, terminal(Status.WORKING, last_user="Now the signup page", turns=2))
        await seen(m, terminal(Status.IDLE, last_user="Now the signup page", turns=2))
        clock.t += 60
        await m.tick()
        assert len(hub.news()) == 2
        keys = [a["key"] for a in hub.news()]
        assert len(set(keys)) == 2 and all(k.startswith("t1:") for k in keys)

    asyncio.run(go())


def test_a_deliverable_and_the_turn_ending_are_one_piece_of_news():
    async def go():
        m, hub, _ = manager()
        s = Session(id="m1", source="claude-code", title="Rate limit", repo="api", managed=True, status=Status.WORKING)
        m.sessions[s.id], m.events[s.id] = s, deque(maxlen=10)
        m._new_request(s.id)
        await m._delivered(s, Delivery(kind="pr", title="Add rate limiting", summary="adds a limiter"))
        await m._update(s.id, {"status": Status.DONE, "last_assistant": "Opened the PR. 12 tests passed."})
        assert [a["category"] for a in hub.news()] == ["delivered"]

    asyncio.run(go())


def test_a_new_question_in_the_same_request_is_news():
    async def go():
        m, hub, clock = manager()
        await seen(m, terminal(Status.WORKING))
        await seen(m, terminal(Status.IDLE, last_assistant="Should I keep the old endpoint?"))
        clock.t += 60
        await m.tick()
        await seen(m, terminal(Status.WORKING, last_assistant="ok"))
        await seen(m, terminal(Status.IDLE, last_assistant="Should I also delete the old tests?"))
        clock.t += 60
        await m.tick()
        assert [a["category"] for a in hub.news()] == ["question", "question"]

    asyncio.run(go())


# ------------------------------------------------------------------ reading a transcript
def info(**kw):
    i = cc.TranscriptInfo(session_id="s")
    for k, v in kw.items():
        setattr(i, k, v)
    return i


def test_text_said_before_a_tool_call_is_not_the_end_of_the_turn():
    now = 10_000.0
    mid = info(last_kind="assistant", last_assistant="Now I'll fix the test.", last_stop="tool_use")
    assert cc.status_from(mid, now - 40, now)[0] == Status.WORKING
    end = info(last_kind="assistant", last_assistant="Done.", last_stop="end_turn")
    assert cc.status_from(end, now - 40, now)[0] == Status.IDLE
    old = info(last_kind="assistant", last_assistant="Done.")  # no stop_reason recorded: as before
    assert cc.status_from(old, now - 40, now)[0] == Status.IDLE


def test_stop_reason_and_permission_mode_are_read_from_the_transcript():
    import json

    lines = [
        json.dumps({"type": "user", "permissionMode": "bypassPermissions", "message": {"role": "user", "content": "go"}}),
        json.dumps({"type": "assistant", "message": {"role": "assistant", "stop_reason": "tool_use",
                                                     "content": [{"type": "text", "text": "Running the tests."}]}}),
    ]
    i = cc.parse_lines("s", lines)
    assert i.last_stop == "tool_use" and i.permission_mode == "bypassPermissions"


def test_a_long_command_is_only_a_possible_prompt_where_prompts_can_happen():
    now = 10_000.0
    for mode, after_2_min, after_10_min in (
        ("default", Status.WAITING, Status.WAITING),
        ("bypassPermissions", Status.WORKING, Status.WORKING),
        ("auto", Status.WORKING, Status.WAITING),
    ):
        i = info(pending_tool="Bash: pnpm test", last_kind="assistant", permission_mode=mode)
        assert cc.status_from(i, now - 120, now)[0] == after_2_min, mode
        assert cc.status_from(i, now - 600, now)[0] == after_10_min, mode
    reading = info(pending_tool="Read: src/app.ts", last_kind="assistant", permission_mode="default")
    assert cc.status_from(reading, now - 120, now)[0] == Status.WORKING
    editing = info(pending_tool="Edit: src/app.ts", last_kind="assistant", permission_mode="acceptEdits")
    assert cc.status_from(editing, now - 120, now)[0] == Status.WORKING


# ------------------------------------------------------------------ a busy call, end to end
def test_a_busy_call_interrupts_far_less_and_never_repeats():
    before = asyncio.run(run("legacy", seed=7, before=True))
    after = asyncio.run(run("desk", seed=7))
    assert before.interruptions >= 30  # what main does with this call
    assert after.interruptions <= before.interruptions / 3
    told = [(s.session_id, s.request, "outcome" if s.category in ("finished", "delivered") else s.summary)
            for s in after.spoken]
    assert len(told) == len(set(told)), "no piece of news is said twice"
    assert sum(after.published.values()) <= 2 * after.real_news
