"""Parley remembers what it told the human and what they decided, per session and across calls."""

import asyncio
from collections import deque

from fastapi.testclient import TestClient

from parley.agent.news import Budget, NewsDesk
from parley.agent.prompt import instructions
from parley.agent.worker import Convo, ParleyAgent, agenda
from parley.config import Settings
from parley.jev.client import JevClient
from parley.memory import PER_SESSION, Memory
from parley.sessions.manager import SessionManager
from parley.sessions.models import Approval, Session, Status


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def test_what_was_told_and_decided_survives_a_restart(tmp_path):
    c = Clock()
    m = Memory(tmp_path / "memory.json", c)
    m.told("auth", "Auth needs approval to rebuild.", key="auth:1:ab:approval:x")
    c.t += 600
    m.decided("auth", "leave it till tomorrow", by="Eirik")
    again = Memory(tmp_path / "memory.json", c)
    assert again.told_keys() == ["auth:1:ab:approval:x"]
    line = again.line("auth")
    assert "You already told them: Auth needs approval to rebuild. (10 min ago)" in line
    assert "They decided: leave it till tomorrow (Eirik, just now)" in line


def test_memory_stays_small_and_does_not_stack_repeats():
    m = Memory(None, Clock())
    for i in range(PER_SESSION + 5):
        m.told("s", f"news {i}")
    m.told("s", f"news {PER_SESSION + 4}")
    told = m.of("s")["told"]
    assert len(told) == PER_SESSION and told[-1]["text"] == f"news {PER_SESSION + 4}"
    assert Memory(None).line("nobody") == ""


def test_actions_on_a_session_are_recorded_as_decisions():
    async def go():
        sent = []

        class Hub:
            async def publish(self, kind, data):
                sent.append(kind)

        class Demo:
            async def resolve(self, sid, aid, allow):
                return True

            async def interrupt(self, sid):
                pass

            async def send(self, sid, text, by):
                pass

        m = SessionManager(Settings(demo=True), Hub(), JevClient(""))
        m.demo = Demo()
        ap = Approval(tool="Bash", summary="Bash: rm -rf build")
        s = Session(id="d1", source="demo", title="Auth", status=Status.WAITING, pending_approval=ap)
        m.sessions[s.id], m.events[s.id] = s, deque(maxlen=10)
        await m.resolve_approval("d1", ap.id, True, "Eirik")
        await m.send("d1", "now rebuild", "Eirik")
        await m.stop_session("d1")
        decided = [e["text"] for e in m.memory.of("d1")["decided"]]
        assert decided == ["approved Bash: rm -rf build", "sent it: now rebuild", "stopped it"]
        assert "They decided:" in m.brief(s) and "stopped it" in m.brief(s)

    asyncio.run(go())


def test_the_api_records_and_serves_memory(monkeypatch, tmp_path):
    monkeypatch.setenv("PARLEY_DEMO", "1")
    monkeypatch.setenv("PARLEY_HOME", str(tmp_path))
    from parley.server.app import AGENT_TOKEN, create_app

    host = {"x-parley-agent": AGENT_TOKEN}
    with TestClient(create_app()) as client:
        sid = client.get("/api/sessions").json()[0]["id"]
        assert client.post(f"/api/sessions/{sid}/memory", json={"kind": "told", "text": "x"}).status_code == 403
        r = client.post(f"/api/sessions/{sid}/memory", json={"kind": "decided", "text": "go with option two", "by": "Eirik"}, headers=host)
        assert r.status_code == 200
        client.post(f"/api/sessions/{sid}/memory", json={"kind": "told", "text": "it asked which option", "key": "k1"}, headers=host)
        mem = client.get("/api/memory", headers=host).json()
        assert mem["told_keys"] == ["k1"] and "go with option two" in mem["lines"][sid]
        assert "They decided: go with option two" in client.get(f"/api/sessions/{sid}").json()["brief"]


def test_the_agenda_says_what_they_already_heard_and_decided():
    sessions = [{"id": "a", "title": "Auth", "repo": "web", "status": "waiting", "status_reason": "", "attention": 1.0}]
    text = agenda(sessions, {"a": "You already told them: it needs a rebuild (5 min ago)\nThey decided: wait (just now)"})
    assert "| You already told them: it needs a rebuild (5 min ago) | They decided: wait (just now)" in text


class FakeAPI:
    def __init__(self):
        self.posts = []

    async def get(self, path):
        return {"session": {"id": "s_auth", "title": "Auth", "status": "waiting", "repo": "web"},
                "events": [], "brief": "Thread: Auth\nNow: waiting for approval to run ⟦code: x⟧ (since 2 min ago)"}

    async def post(self, path, body, timeout=20):
        self.posts.append((path, body))
        return {"ok": True, "session_id": "s_auth"}


def test_the_agent_records_what_it_told_and_what_was_decided():
    a = ParleyAgent(FakeAPI(), Convo(), "direct", desk=NewsDesk(Budget()))
    a.desk.offer({"key": "k", "session_id": "s_auth", "category": "approval", "urgency": 1, "summary": "Auth needs you"})
    asyncio.run(a.session_details(None, "auth"))
    told = [b for p, b in a.api.posts if b["kind"] == "told"]
    assert {"kind": "told", "text": "Auth needs you", "key": "k"} in told
    assert {"kind": "told", "text": "its state: waiting for approval to run ⟦code: x⟧"} in told
    out = asyncio.run(a.remember(None, "auth", "leave it till tomorrow"))
    assert out.startswith("Recorded")
    assert a.api.posts[-1] == ("/api/sessions/auth/memory", {"kind": "decided", "text": "leave it till tomorrow", "by": "you"})


def test_the_persona_uses_the_memory():
    text = instructions("direct")
    assert "Don't repeat what they've heard" in text and "call remember" in text
