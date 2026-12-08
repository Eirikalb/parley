"""Two modes: the desk (many sessions, brief) and deep (one session, everything else held)."""

import asyncio
from collections import deque

from parley.agent.news import Budget, Moment, NewsDesk, news_instructions
from parley.agent.prompt import instructions
from parley.agent.worker import Convo, ParleyAgent
from parley.config import Settings
from parley.jev.client import JevClient
from parley.sessions.demo import seed_sessions
from parley.sessions.manager import SessionManager
from parley.sessions.models import Session, SessionEvent, Status
from parley.sessions.thread import actions, deep_context, requests
from parley.simulate import run

LULL = Moment(user_speaking=False, agent_busy=False, seconds_since_user_spoke=30)


def news(sid, category="finished", urgency=0.5):
    return {"key": f"{sid}:1:{category}", "session_id": sid, "session": sid, "category": category,
            "urgency": urgency, "summary": f"{sid} {category}"}


# ------------------------------------------------------------------ the desk in deep mode
def test_deep_mode_holds_everything_unrelated_even_urgent_news():
    d = NewsDesk(Budget())
    d.focus = "auth"
    d.offer(news("billing", "approval", urgency=1.0))
    d.offer(news("copy", "finished"))
    assert d.candidates(LULL) == []
    assert {n.session_id for n in d.held()} == {"billing", "copy"}


def test_deep_mode_lets_news_about_the_session_under_discussion_in():
    d = NewsDesk(Budget())
    d.focus = "auth"
    d.offer(news("billing", "approval", urgency=1.0))
    d.offer(news("auth", "blocked", urgency=0.9))
    items = d.candidates(LULL)
    assert [n.session_id for n in items] == ["auth"]
    text = news_instructions(items, focus_title="Auth cookies")
    assert "the session you are discussing" in text and "Auth cookies" in text


def test_stepping_back_releases_what_was_held():
    d = NewsDesk(Budget())
    d.focus = "auth"
    d.offer(news("billing", "approval", urgency=1.0))
    assert d.candidates(LULL) == []
    d.focus = None
    assert [n.session_id for n in d.candidates(LULL)] == ["billing"]


# ------------------------------------------------------------------ the tools
class FakeAPI:
    def __init__(self):
        self.paths = []
        self.sessions = []

    async def get(self, path):
        self.paths.append(path)
        if path == "/api/sessions":
            return self.sessions
        sid = "s_auth" if "auth" in path else "s_bill"
        return {"session": {"id": sid, "title": "Auth cookies" if sid == "s_auth" else "Billing"}, "text": f"THREAD of {sid}"}


def agent():
    published = []
    a = ParleyAgent(FakeAPI(), Convo(), "direct", desk=NewsDesk(Budget()))

    async def on_mode():
        published.append((a.convo.mode, a.convo.focus_title))

    a.on_mode = on_mode
    return a, published


def test_going_deep_hands_over_the_thread_and_says_so():
    a, published = agent()
    out = asyncio.run(a.go_deep(None, "auth"))
    assert "THREAD of s_auth" in out and "going deep on Auth cookies" in out
    assert a.convo.mode == "deep" and a.desk.focus == "s_auth"
    assert published == [("deep", "Auth cookies")]


def test_switching_sessions_while_deep_says_so():
    a, _ = agent()
    asyncio.run(a.go_deep(None, "auth"))
    out = asyncio.run(a.go_deep(None, "billing"))
    assert "switching to Billing" in out and a.desk.focus == "s_bill"


def test_stepping_back_returns_to_the_desk_with_what_came_in():
    a, published = agent()
    asyncio.run(a.go_deep(None, "auth"))
    a.desk.offer(news("s_bill", "approval", urgency=1.0))
    out = asyncio.run(a.step_back(None))
    assert a.convo.mode == "desk" and a.desk.focus is None
    assert "Back at the desk" in out and "s_bill approval" in out
    assert a.desk.held() == []  # it was handed over, so it isn't said again
    assert published[-1] == ("desk", "")
    assert "Nothing came in and nothing needs them" in asyncio.run(a.step_back(None))


def test_stepping_back_also_brings_up_what_still_needs_them():
    a, _ = agent()
    a.api.sessions = [{"id": "s_auth", "title": "Auth", "status": "waiting", "status_reason": "", "attention": 1.0,
                       "pending_approval": {"tool": "Bash", "summary": "Bash: rm -rf build"}}]
    asyncio.run(a.go_deep(None, "billing"))
    out = asyncio.run(a.step_back(None))
    assert "Still needs them from before" in out and "NEEDS APPROVAL" in out


def test_dig_reads_the_session_in_deep_mode_without_naming_it():
    a, _ = agent()
    assert "Which session?" in asyncio.run(a.dig(None, "diff"))
    asyncio.run(a.go_deep(None, "auth"))
    out = asyncio.run(a.dig(None, "file", "src/a b.ts"))
    assert "⟦code: THREAD" in out
    assert a.api.paths[-1] == "/api/sessions/s_auth/context?part=file&path=src%2Fa+b.ts"


def test_the_persona_names_both_modes_and_the_switch():
    text = instructions("direct")
    assert "Desk mode" in text and "Deep mode" in text
    assert "go_deep" in text and "step_back" in text and "quiet_mode" not in text
    assert "Be brief, be brilliant, be gone" in text


# ------------------------------------------------------------------ the thread
def ev(kind, text, by=""):
    return SessionEvent(session_id="s", kind=kind, text=text, by=by)


def test_the_thread_says_what_it_was_asked_did_and_said():
    s = Session(id="s", source="claude-code", title="Login bug", repo="web", branch="fix/login",
                status=Status.IDLE, last_user="Also cover the signup page")
    events = [
        ev("user", "Fix the login redirect", by="Eirik"),
        ev("tool", "Read: src/auth.ts"),
        ev("assistant", "The redirect drops the next parameter."),
        ev("user", "Also cover the signup page", by="parley"),
        ev("tool", "Edit: /code/web/src/auth.ts"),
        ev("tool", "Edit: /code/web/src/signup.ts"),
        ev("tool", "Bash: pnpm test auth"),
        ev("error", "2 tests failed"),
        ev("assistant", "Two signup tests fail; should I update them?"),
    ]
    assert [t for _, t in requests(s, events)] == ["Fix the login redirect", "Also cover the signup page"]
    did = actions(events[4:])
    assert did[0] == "edited 2 files: ⟦code: auth.ts, signup.ts⟧"
    assert did[1].startswith("ran 1 command, the last ⟦code: pnpm test auth")
    text = deep_context(s, events, diff="diff --git a/src/auth.ts\n+next=param")
    for part in ("What it was asked", "1. (Eirik) Fix the login redirect", "What it has done since the last request",
                 "Two signup tests fail", "⟦code: diff --git"):
        assert part in text, part


def test_a_huge_diff_is_cut_with_a_pointer_to_dig():
    s = Session(id="s", source="claude-code", title="Big", status=Status.IDLE)
    text = deep_context(s, [], diff="+x\n" * 20_000)
    assert len(text) < 13_000 and "dig with what=diff" in text


def test_the_server_gives_the_thread_and_closer_looks():
    async def go():
        m = SessionManager(Settings(demo=True), type("H", (), {"publish": staticmethod(lambda *a: asyncio.sleep(0))})(), JevClient(""))
        for s in seed_sessions():
            m.sessions[s.id], m.events[s.id] = s, deque(maxlen=50)
        m.events["demo_auth"].append(SessionEvent(session_id="demo_auth", kind="assistant", text="Cookies are set."))
        thread = await m.context("demo_auth")
        assert "Move session tokens" in thread and "Cookies are set." in thread and "⟦code:" in thread
        assert "Cookies are set." in await m.context("demo_auth", "transcript")
        try:
            await m.context("demo_auth", "nonsense")
        except ValueError:
            pass
        else:
            raise AssertionError("a bad part is refused")

    asyncio.run(go())


# ------------------------------------------------------------------ a busy call with a deep discussion
def test_nothing_unrelated_breaks_into_the_deep_discussion():
    r = asyncio.run(run("desk", seed=7))
    assert [s for s in r.spoken if s.during_discussion and not s.related] == []


# ------------------------------------------------------------------ leaks found in the 2026-12-08 call
def test_listing_sessions_while_deep_gives_names_to_route_by_not_news_to_brief():
    # In the call, list_sessions while deep returned "Needs the human: 4" with every waiting report, and Parley
    # went on to brief the Firebase report in the middle of the sync-to-async discussion.
    a, _ = agent()
    a.api.sessions = [
        {"id": "s_auth", "title": "Auth cookies", "status": "working", "status_reason": ""},
        {"id": "s_fb", "title": "Firebase to Go", "repo": "prototype", "status": "waiting", "attention": 1.0,
         "status_reason": "returned a result", "last_user": "Research the migration"},
    ]
    at_desk = asyncio.run(a.list_sessions(None))
    assert "Needs the human: 1" in at_desk
    asyncio.run(a.go_deep(None, "auth"))
    out = asyncio.run(a.list_sessions(None))
    assert "Firebase to Go (prototype) | id s_fb" in out and "routing only" in out
    assert "Needs the human" not in out and "returned a result" not in out and "Research the migration" not in out
    assert "Auth cookies (" not in out  # the session under discussion isn't listed as an other


def test_going_deep_tells_the_model_to_drop_what_it_heard_at_the_desk():
    a, _ = agent()
    out = asyncio.run(a.go_deep(None, "auth"))
    assert "say nothing about any other session" in out and "earlier in this call" in out
    assert "what you heard or briefed at the desk before going deep" in instructions("direct")
