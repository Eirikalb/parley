"""Every request ends in a pull request or a file to review, on screen, within the deadline."""

import asyncio
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from parley import delivery
from parley.config import Settings
from parley.sessions import manager as manager_mod
from parley.sessions.manager import SessionManager
from parley.sessions.models import Artifact, Session, Status


class FakeHub:
    def __init__(self):
        self.sent = []

    async def publish(self, kind, data):
        self.sent.append((kind, data))

    def of(self, kind):
        return [d for k, d in self.sent if k == kind]


class FakeRun:
    def __init__(self, busy=True):
        self.busy = busy
        self.sent = []

    async def send(self, text, by=""):
        self.sent.append((text, by))


def repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for k, v in (("user.email", "t@example.com"), ("user.name", "t")):
        subprocess.run(["git", "config", k, v], cwd=tmp_path, check=True)
    (tmp_path / "app.py").write_text("print('hi')\n")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)
    return tmp_path


def make(tmp_path: Path, nudge_s=0.05, deadline_s=0.1):
    settings = Settings(demo=False)
    settings.deliver_nudge_s, settings.deliver_deadline_s = nudge_s, deadline_s
    hub = FakeHub()
    m = SessionManager(settings, hub, SimpleNamespace())
    s = Session(id="cc_1", source="claude-code", title="Rate limit", cwd=str(tmp_path), repo="app", managed=True)
    m.sessions[s.id] = s
    m.events[s.id] = __import__("collections").deque(maxlen=50)

    async def no_triage(*_):
        pass

    m._on_transition = no_triage  # triage needs Jev; not what these tests are about
    return m, hub, s


def test_every_session_gets_the_contract_and_the_tool(tmp_path):
    m, _, _ = make(tmp_path)
    kit = m._delivery_kit("cc_1")
    assert [t.name for t in kit["tools"]] == ["deliver"]
    assert "pull request" in kit["brief"] and "deliver" in kit["brief"]
    assert delivery.DELIVER_TOOL == "mcp__parley__deliver"


def test_a_delivered_file_goes_on_screen_and_stops_the_clock(tmp_path):
    async def go():
        m, hub, s = make(repo(tmp_path), nudge_s=5, deadline_s=10)
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "plan.md").write_text("# Plan\n")
        await m._arm(s.id)
        assert s.deliver_by and s.delivered is None
        reply = await m.deliver(s.id, {"kind": "file", "path": "docs/plan.md", "summary": "The plan."})
        assert "on the human's screen" in reply
        assert s.delivered.kind == "file" and not s.delivered.by_parley
        assert hub.of("artifact.show")[-1]["title"] == "docs/plan.md"
        assert any(a["category"] == "delivered" for a in hub.of("announcement"))
        assert s.id not in m._clocks

    asyncio.run(go())


def test_a_missing_file_is_refused_without_showing_anything(tmp_path):
    async def go():
        m, hub, s = make(repo(tmp_path), nudge_s=5, deadline_s=10)
        await m._arm(s.id)
        for bad in ("nope.md", "../../etc/passwd", ""):
            with pytest.raises(ValueError):
                await m.deliver(s.id, {"kind": "file", "path": bad, "summary": "x"})
        with pytest.raises(ValueError):
            await m.deliver(s.id, {"kind": "pr", "summary": "x"})
        assert hub.of("artifact.show") == [] and s.delivered is None
        m._clocks[s.id].cancel()

    asyncio.run(go())


def test_a_delivered_pull_request_goes_on_screen(tmp_path, monkeypatch):
    async def fake_pr(s, number=None):
        return Artifact(kind="pr", title=f"#{number} Add rate limiting", session_id=s.id, content="diff", pr={"number": number})

    monkeypatch.setattr(manager_mod, "pr_artifact", fake_pr)

    async def go():
        m, hub, s = make(tmp_path, nudge_s=5, deadline_s=10)
        await m._arm(s.id)
        await m.deliver(s.id, {"kind": "pr", "number": 12, "summary": "Login is rate limited."})
        assert s.delivered.kind == "pr" and s.delivered.title == "#12 Add rate limiting"
        assert hub.of("artifact.show")[-1]["kind"] == "pr"

    asyncio.run(go())


def test_a_pull_request_parley_cannot_load_is_refused(tmp_path, monkeypatch):
    async def broken(s, number=None):
        return Artifact(kind="pr", title="Pull request", session_id=s.id, content="(no pull requests found)", language="text")

    monkeypatch.setattr(manager_mod, "pr_artifact", broken)

    async def go():
        m, hub, s = make(tmp_path, nudge_s=5, deadline_s=10)
        await m._arm(s.id)
        with pytest.raises(ValueError, match="could not load"):
            await m.deliver(s.id, {"kind": "pr", "number": 99, "summary": "x"})
        assert hub.of("artifact.show") == []
        m._clocks[s.id].cancel()

    asyncio.run(go())


def test_a_turn_that_ends_without_delivering_shows_its_changes(tmp_path):
    async def go():
        m, hub, s = make(repo(tmp_path), nudge_s=5, deadline_s=10)
        await m._arm(s.id)
        (tmp_path / "app.py").write_text("print('rate limited')\n")
        await m._update(s.id, {"status": Status.WORKING})
        await m._update(s.id, {"status": Status.DONE})
        assert s.delivered.kind == "changes" and s.delivered.by_parley
        assert hub.of("artifact.show")[-1]["kind"] == "diff"
        assert s.id not in m._clocks

    asyncio.run(go())


def test_with_no_changes_its_last_reply_is_shown_instead(tmp_path):
    async def go():
        m, hub, s = make(repo(tmp_path), nudge_s=5, deadline_s=10)
        s.last_assistant = "Here is the analysis you asked for."
        await m._arm(s.id)
        await m._update(s.id, {"status": Status.WORKING})
        await m._update(s.id, {"status": Status.DONE})
        assert s.delivered.kind == "message"

    asyncio.run(go())


def test_the_clock_nudges_then_shows_what_exists(tmp_path):
    async def go():
        m, hub, s = make(repo(tmp_path), nudge_s=0.02, deadline_s=0.05)
        run = FakeRun(busy=True)
        m.runs[s.id] = run
        (tmp_path / "app.py").write_text("print('half done')\n")
        await m._arm(s.id)
        await asyncio.sleep(0.03)
        assert run.sent and "Wrap up now" in run.sent[0][0] and run.sent[0][1] == "parley"
        for _ in range(500):  # showing the changes runs git, which takes a moment
            if s.delivered:
                break
            await asyncio.sleep(0.01)
        assert s.delivered and s.delivered.by_parley and "ran out of time" in s.delivered.summary
        assert hub.of("artifact.show")[-1]["kind"] == "diff"

    asyncio.run(go())


def test_a_new_request_restarts_the_clock(tmp_path):
    async def go():
        m, _, s = make(tmp_path, nudge_s=5, deadline_s=10)
        await m._arm(s.id)
        first = m._clocks[s.id]
        s.delivered = None
        await m._arm(s.id)
        await asyncio.sleep(0)
        assert first.cancelled() and m._clocks[s.id] is not first
        m._clocks[s.id].cancel()

    asyncio.run(go())


def test_the_brief_scales_with_the_deadline():
    assert "within 5 minutes" in delivery.brief(300)
    assert "within 10 minutes" in delivery.brief(600)
    assert "about 1 minute left" in delivery.nudge(300, 240)
