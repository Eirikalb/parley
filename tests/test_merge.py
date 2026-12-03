"""Shipping a fix from the phone: the host taps Merge on a pull request; the voice agent never can."""

import json

import pytest
from fastapi.testclient import TestClient

from parley import pulls
from parley.sessions.models import Artifact


@pytest.fixture()
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("PARLEY_DEMO", "1")
    monkeypatch.setenv("PARLEY_HOME", str(tmp_path / "home"))
    from parley.server.app import create_app

    return create_app()


@pytest.fixture()
def github(monkeypatch):
    """A stand-in for the host's `gh`: records what was run, answers like GitHub."""
    calls: list[tuple[str, ...]] = []
    state = {"view": {"state": "OPEN", "isDraft": False, "mergeable": "MERGEABLE", "baseRefName": "main"}}

    async def gh(cwd: str, *args: str) -> str:
        calls.append(args)
        if args[:2] == ("pr", "view") and "state,isDraft,mergeable,baseRefName" in args:
            return json.dumps(state["view"])
        if args[:2] == ("pr", "view"):
            return json.dumps({"number": 7, "title": "Fix the relay", "state": "MERGED"})
        if args[:2] == ("pr", "diff"):
            return ""
        if args[0] == "api":
            return "[]"
        return ""

    monkeypatch.setattr(pulls, "gh", gh)
    return calls, state


def setup(app, tmp_path) -> str:
    manager = app.state.manager
    manager.find("demo_copy").cwd = str(tmp_path)
    art = Artifact(
        kind="pr", title="#7", session_id="demo_copy", content="", language="diff", pr={"number": 7}
    )
    manager.artifacts.append(art)
    return art.id


def host(app):
    return TestClient(app, base_url="http://127.0.0.1:7600", client=("127.0.0.1", 50000))


def test_the_host_merges_with_a_merge_commit(app, github, tmp_path):
    calls, _ = github
    with host(app) as c:
        aid = setup(app, tmp_path)
        r = c.post(f"/api/artifacts/{aid}/merge", json={"by": "Alex"})
        assert r.status_code == 200, r.text
        assert r.json() == {"merged": True, "number": 7, "base": "main"}
    assert ("pr", "merge", "7", "--merge") in calls


def test_the_voice_agent_cannot_merge(app, github, tmp_path):
    from parley.server.app import AGENT_TOKEN

    calls, _ = github
    with host(app) as c:
        aid = setup(app, tmp_path)
        r = c.post(f"/api/artifacts/{aid}/merge", json={}, headers={"x-parley-agent": AGENT_TOKEN})
        assert r.status_code == 403
    assert not any(a[:2] == ("pr", "merge") for a in calls)


def test_guests_cannot_merge(app, github, tmp_path):
    with TestClient(app) as guest:  # TestClient's peer isn't local: a guest on the share link
        aid = setup(app, tmp_path)
        assert guest.post(f"/api/artifacts/{aid}/merge", json={}).status_code == 403


def test_a_draft_is_refused_with_the_reason(app, github, tmp_path):
    calls, state = github
    state["view"]["isDraft"] = True
    with host(app) as c:
        aid = setup(app, tmp_path)
        r = c.post(f"/api/artifacts/{aid}/merge", json={})
        assert r.status_code == 409 and "draft" in r.json()["detail"]
    assert not any(a[:2] == ("pr", "merge") for a in calls)
