"""At the desk, every decision comes with enough of the session's thread to decide on the spot, and stays brief."""

import asyncio
from collections import deque

from parley.agent.news import NewsDesk, news_instructions
from parley.agent.worker import agenda
from parley.config import Settings
from parley.jev.client import JevClient
from parley.sessions.manager import SessionManager
from parley.sessions.models import Approval, Delivery, Session, SessionEvent, Status
from parley.sessions.thread import brief, options


def ev(kind, text, by=""):
    return SessionEvent(session_id="s", kind=kind, text=text, by=by)


EVENTS = [
    ev("user", "Fix the flaky checkout e2e test", by="Eirik"),
    ev("tool", "Bash: pnpm test:e2e checkout --repeat 20"),
    ev("error", "3 of 20 runs failed: Pay button click landed on nothing"),
    ev("tool", "Edit: /code/web/tests/checkout.spec.ts"),
    ev("assistant", "The click lands before the Stripe iframe loads."),
]


def session(**kw):
    base = dict(id="s", source="claude-code", title="Checkout flake", repo="web", status=Status.IDLE,
                last_user="Fix the flaky checkout e2e test")
    return Session(**{**base, **kw})


def test_a_question_brief_has_what_it_was_asked_tried_and_the_options():
    s = session(last_assistant=(
        "The click lands before the Stripe iframe loads. Two ways to fix it:\n"
        "1. Wait for the frame's ready event before clicking\n"
        "2. Stub Stripe in e2e entirely\n"
        "Which do you prefer?"
    ))
    b = brief(s, EVENTS)
    assert "Asked (by Eirik, just now): Fix the flaky checkout e2e test" in b
    assert "Tried: edited 1 file: ⟦code: checkout.spec.ts⟧; ran 1 command" in b
    assert "hit an error: ⟦code: 3 of 20 runs failed" in b
    assert "At stake: it offered: Wait for the frame's ready event before clicking / Stub Stripe in e2e entirely." in b
    assert len(b) < 900


def test_options_are_read_from_lists_at_the_end_of_a_message():
    assert options("Pick one:\n- keep the old API\n- remove it\nok?") == ["keep the old API", "remove it"]
    assert options("a) retry\nb) give up") == ["retry", "give up"]
    assert options("No list here. Should I go on?") == []


def test_an_approval_brief_says_what_will_run_and_flags_risk():
    s = session(status=Status.WAITING, pending_approval=Approval(tool="Bash", summary="Bash: rm -rf build && pnpm build"))
    b = brief(s, EVENTS)
    assert "Now: waiting for approval to run ⟦code: rm -rf build && pnpm build⟧" in b
    assert "it deletes, rewrites or deploys something; it is paused until you answer." in b


def test_an_unverified_done_says_so():
    s = session(last_assistant="Fixed it, should be stable now.", verified=False)
    b = brief(s, EVENTS)
    assert "says it's done: Fixed it, should be stable now. (no evidence it checked)" in b
    assert "At stake: whether to trust it as is." in b


def test_a_deliverable_asks_merge_change_or_drop():
    s = session(delivered=Delivery(kind="pr", title="Stub Stripe in checkout e2e"))
    assert "At stake: merge, change or drop it." in brief(s, EVENTS)


def test_a_later_request_keeps_the_original_goal_in_view():
    events = [*EVENTS, ev("user", "Also run it on Firefox", by="parley")]
    b = brief(session(last_user="Also run it on Firefox"), events)
    assert "Asked (just now): Also run it on Firefox" in b and "Original goal: Fix the flaky checkout e2e test" in b
    assert "Tried:" not in b  # nothing done since the new request yet


def test_every_announcement_carries_the_thread_and_the_desk_uses_it():
    async def go():
        sent = []

        class Hub:
            async def publish(self, kind, data):
                sent.append((kind, data))

        m = SessionManager(Settings(demo=False), Hub(), JevClient(""))
        s = session(status=Status.WAITING, pending_approval=Approval(tool="Bash", summary="Bash: pnpm deploy"))
        m.sessions[s.id], m.events[s.id] = s, deque(EVENTS, maxlen=50)
        await m._on_transition(s, Status.WORKING)
        a = next(d for k, d in sent if k == "announcement")
        assert a["category"] == "approval" and "Asked (by Eirik" in a["thread"]
        d = NewsDesk()
        d.offer(a)
        text = news_instructions(d.held())
        assert "what it was asked, what it tried, what it needs now and what is at stake" in text
        assert "Asked (by Eirik" in text

    asyncio.run(go())


def test_the_agenda_says_what_each_waiting_session_was_asked():
    text = agenda([{"id": "a", "title": "Auth", "repo": "web", "status": "waiting", "status_reason": "",
                    "attention": 1.0, "last_user": "Move the token into a cookie"}])
    assert "asked: Move the token into a cookie" in text
