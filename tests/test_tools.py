import asyncio
import json
from types import SimpleNamespace

import pytest

from parley.config import Settings
from parley.sessions.claude_code import parse_lines
from parley.sessions.manager import SessionManager
from parley.sessions.models import Session
from parley.sessions.tools import MAX_DETAIL, tool_detail


def use(tid, name, inp, ts="2026-12-01T10:00:00Z"):
    return json.dumps({"type": "assistant", "timestamp": ts, "message": {"content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}})


def result(tid, content, error=False, ts="2026-12-01T10:00:02Z"):
    b = {"type": "tool_result", "tool_use_id": tid, "content": content, "is_error": error}
    return json.dumps({"type": "user", "timestamp": ts, "message": {"content": [b]}})


def test_a_call_carries_its_outcome_but_not_its_output():
    info = parse_lines(
        "s",
        [
            use("t1", "Edit", {"file_path": "/r/a.ts", "old_string": "a\nb", "new_string": "a\nc\nd"}),
            result("t1", "SECRET"),
            use("t2", "Bash", {"command": "x", "description": "Run x"}),
            result("t2", "SECRET", error=True),
            use("t3", "Bash", {"command": "y"}),
        ],
    )
    a, b, c = info.events
    assert (a.id, a.data["state"], a.data["ms"], a.data["adds"], a.data["dels"]) == ("ev_t1", "ok", 2000, 2, 1)
    assert (b.data["state"], b.data["label"], c.data["state"]) == ("error", "Run x", "running")
    assert "SECRET" not in json.dumps([e.model_dump() for e in info.events])


def test_detail_reads_input_output_and_subagent_steps(tmp_path):
    proj = tmp_path / "p"
    sub = proj / "s" / "subagents"
    sub.mkdir(parents=True)
    (proj / "s.jsonl").write_text(use("t1", "Agent", {"prompt": "go"}) + "\n" + result("t1", [{"type": "text", "text": "z" * 50_000}]))
    (sub / "agent-1.meta.json").write_text('{"toolUseId": "t1"}')
    (sub / "agent-1.jsonl").write_text(use("c1", "Bash", {"command": "ls"}) + "\n" + result("c1", "ok"))
    d = tool_detail(tmp_path, "s", "t1")
    assert d["input"] == {"prompt": "go"} and len(d["output"]) < MAX_DETAIL + 100
    assert [(x["text"], x["state"]) for x in d["steps"]] == [("Bash: ls", "ok")]
    assert tool_detail(tmp_path, "s", "nope") is None and tool_detail(tmp_path, "none", "t1") is None


def test_a_finished_call_replaces_its_row_and_repeats_are_kept(tmp_path):
    sent = []

    class Hub:
        async def publish(self, kind, payload):
            sent.append((kind, payload))

    m = SessionManager(Settings(), Hub(), SimpleNamespace())
    lines = [use("t1", "Bash", {"command": "x"}), use("t2", "Bash", {"command": "x"})]

    async def go():
        for n in (1, 2):
            await m._ingest(Session(id="s", source="claude-code", title="t"), parse_lines("s", lines[:n]).events)
        await m._ingest(Session(id="s", source="claude-code", title="t"), parse_lines("s", [*lines, result("t1", "")]).events)

    asyncio.run(go())
    assert [(e.id, e.data["state"]) for e in m.events["s"]] == [("ev_t1", "ok"), ("ev_t2", "running")]
    assert [p["id"] for k, p in sent if k == "session.event"] == ["ev_t2", "ev_t1"]


@pytest.mark.parametrize("token", [True, False])
def test_only_the_host_reads_tool_output(monkeypatch, tmp_path, token):
    from fastapi.testclient import TestClient

    from parley.server import app as server

    monkeypatch.setenv("PARLEY_DEMO", "1")
    monkeypatch.setenv("PARLEY_HOME", str(tmp_path))
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "s1.jsonl").write_text(use("t1", "Bash", {"command": "x"}) + "\n" + result("t1", "out"))
    with TestClient(server.create_app()) as c:
        c.app.state.manager.settings.claude_projects_dir = tmp_path
        c.app.state.manager.sessions["s1"] = Session(id="s1", source="claude-code", title="t")
        r = c.get("/api/sessions/s1/tools/t1", headers={"x-parley-agent": server.AGENT_TOKEN} if token else {})
    assert r.status_code == (200 if token else 403)
    if token:
        assert r.json()["output"] == "out"
