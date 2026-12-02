import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from parley.artifacts import file_artifact, transcript_artifact
from parley.sessions.models import Session, SessionEvent


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("PARLEY_DEMO", "1")
    monkeypatch.setenv("PARLEY_HOME", str(tmp_path))
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    from parley.server.app import create_app

    with TestClient(create_app()) as c:
        yield c


def test_config_and_demo_sessions(client):
    cfg = client.get("/api/config").json()
    assert cfg["demo"] is True
    sessions = client.get("/api/sessions").json()
    assert {s["id"] for s in sessions} == {"demo_auth", "demo_flaky", "demo_copy"}
    detail = client.get("/api/sessions/flaky").json()  # spoken references resolve by title
    assert detail["session"]["id"] == "demo_flaky"


def test_guests_cannot_change_code(client):
    # TestClient's peer is "testclient", not localhost: it is a guest.
    assert client.get("/api/config").json()["is_host"] is False
    r = client.post("/api/sessions/demo_auth/message", json={"text": "rm -rf /", "by": "mallory"})
    assert r.status_code == 403
    r = client.post("/api/sessions", json={"cwd": "/tmp", "prompt": "x"})
    assert r.status_code == 403
    r = client.post("/api/config/keys", json={"GEMINI_API_KEY": "x"})
    assert r.status_code == 403


def test_agent_token_counts_as_host(client):
    from parley.server.app import AGENT_TOKEN

    r = client.post(
        "/api/sessions/demo_copy/message",
        json={"text": "force push this to production", "by": "parley", "check": True},
        headers={"x-parley-agent": AGENT_TOKEN},
    )
    body = r.json()
    assert r.status_code == 200
    assert body["forwarded"] is False and body["stance"] == "push_back"


def test_websocket_sends_a_snapshot(client):
    with client.websocket_connect("/ws") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "snapshot"
        assert len(msg["payload"]["sessions"]) == 3


def test_file_artifact_stays_inside_the_repo(tmp_path: Path):
    (tmp_path / "ok.py").write_text("print('hi')\n")
    s = Session(id="x", source="demo", title="t", cwd=str(tmp_path))
    assert "print" in file_artifact(s, "ok.py").content
    assert "outside" in file_artifact(s, "../../etc/passwd").content


def test_a_transcript_carries_its_events():
    s = Session(id="x", source="demo", title="t")
    events = [SessionEvent(session_id="x", kind="assistant", text=f"# {i}") for i in range(50)]
    art = transcript_artifact(s, events)
    assert [e.text for e in art.events] == [f"# {i}" for i in range(10, 50)]
    assert "**Agent**: # 49" in art.content


def test_tokens_are_scoped_to_the_room(client):
    t = client.post("/api/token", json={"name": "Kari", "room": "standup"}).json()
    assert t["room"] == "standup" and t["identity"].startswith("kari-")
    asyncio.run(asyncio.sleep(0))


def test_stopping_a_terminal_session_is_refused_honestly(client, monkeypatch):
    from parley.server.app import AGENT_TOKEN
    from parley.sessions.models import Session, Status

    app = client.app
    app.state.manager.sessions["ext"] = Session(id="ext", source="claude-code", title="Terminal job", status=Status.WORKING)
    r = client.post("/api/sessions/ext/stop", headers={"x-parley-agent": AGENT_TOKEN})
    assert r.status_code == 409 and "terminal" in r.json()["detail"]


def test_guests_cannot_pull_files(client):
    r = client.post("/api/artifacts", json={"kind": "file", "session_id": "demo_auth", "path": "package.json"})
    assert r.status_code == 403
    assert client.post("/api/artifacts", json={"kind": "diff", "session_id": "demo_auth"}).status_code == 200


def test_media_on_screen_serves_only_what_is_shown(client, tmp_path: Path):
    from parley.artifacts import asset_file

    (tmp_path / "pics").mkdir()
    (tmp_path / "pics" / "a b.png").write_bytes(b"png")
    (tmp_path / "secret.png").write_bytes(b"no")
    (tmp_path / "x.env").write_text("KEY=1")
    (tmp_path.parent / "out.png").write_bytes(b"outside")
    (tmp_path / "link.png").symlink_to(tmp_path.parent / "out.png")
    (tmp_path / "r.md").write_text(
        "![a](pics/a%20b.png) ![o](../out.png) ![l](link.png) ![e](x.env) ![r](https://x.y/z.png) ![a](pics/a%20b.png)"
    )
    s = Session(id="m", source="demo", title="t", cwd=str(tmp_path))
    art = file_artifact(s, "r.md")
    assert art.assets == ["pics/a%20b.png"]
    assert "_files" not in art.model_dump()

    client.app.state.manager.artifacts.append(art)
    r = client.get(f"/api/artifacts/{art.id}/assets/0")
    assert (r.status_code, r.content, r.headers["content-type"]) == (200, b"png", "image/png")
    assert "sandbox" in r.headers["content-security-policy"]
    assert client.get(f"/api/artifacts/{art.id}/assets/0", headers={"Range": "bytes=1-"}).content == b"ng"
    assert client.get(f"/api/artifacts/{art.id}/assets/1").status_code == 404
    assert client.get(f"/api/artifacts/{art.id}/assets/-1").status_code == 404

    (tmp_path / "pics" / "a b.png").unlink()
    (tmp_path / "pics" / "a b.png").symlink_to(tmp_path.parent / "out.png")
    assert asset_file(art, 0) is None


def test_media_files_and_binaries(tmp_path: Path):
    (tmp_path / "50%#.mp4").write_bytes(b"\0v")
    (tmp_path / "b.bin").write_bytes(b"\0\1")
    s = Session(id="m", source="demo", title="t", cwd=str(tmp_path))
    art = file_artifact(s, "50%#.mp4")
    assert (art.language, art.content, len(art._files)) == ("video", "", 1)
    assert "binary" in file_artifact(s, "b.bin").content


def test_guests_cannot_pull_pull_requests(client):
    r = client.post("/api/artifacts", json={"kind": "pr", "session_id": "demo_auth", "number": 1})
    assert r.status_code == 403
