import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from parley import workspaces as W
from parley.agent.worker import repo_cwd


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
        cwd=cwd, check=True, capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip


def commit(cwd, name):
    (Path(cwd) / name).write_text(name)
    git(cwd, "add", name)
    git(cwd, "commit", "-m", name)
    return git(cwd, "rev-parse", "HEAD")


@pytest.fixture()
def repo(tmp_path):
    """A clone named acme, its origin, and a second clone standing in for a colleague."""
    tmp_path = tmp_path.resolve()
    git(tmp_path, "init", "-b", "main", "seed")
    commit(tmp_path / "seed", "a")
    git(tmp_path / "seed", "checkout", "-b", "feat/rich-viewer")
    commit(tmp_path / "seed", "viewer")
    git(tmp_path / "seed", "checkout", "main")
    git(tmp_path, "clone", "--bare", "seed", "origin.git")
    git(tmp_path, "clone", "origin.git", "acme")
    git(tmp_path, "clone", "origin.git", "colleague")
    return tmp_path / "acme"


async def test_creates_a_branch_from_the_one_named_and_leaves_the_checkout_alone(repo):
    (repo / "a").write_text("uncommitted")
    ws = await W.create_workspace(str(repo), "feat/rich-viewer", prompt="Fix the login redirect")
    assert (ws.repo, ws.branch, ws.base) == ("acme", "parley/fix-the-login-redirect", "origin/feat/rich-viewer")
    assert Path(ws.path) == repo / ".claude/worktrees/fix-the-login-redirect"
    assert (Path(ws.path) / "viewer").exists() and (Path(ws.path) / "a").read_text() == "a"
    assert git(ws.path, "branch", "--show-current") == ws.branch
    assert git(repo, "branch", "--show-current") == "main"
    assert git(repo, "status", "--porcelain") == "M a"  # strip()ped; the worktree isn't listed
    assert subprocess.run(["git", "rev-parse", "@{u}"], cwd=ws.path, capture_output=True).returncode  # no upstream


async def test_a_stale_local_branch_gets_origins_latest(repo):
    new = commit(repo.parent / "colleague", "b")
    git(repo.parent / "colleague", "push", "origin", "main")
    ws = await W.create_workspace(str(repo))  # default branch
    assert ws.commit == new and ws.base == "origin/main"
    assert git(repo, "rev-parse", "main") != new


async def test_unpushed_commits_are_kept_and_divergence_is_said(repo):
    mine = commit(repo, "mine")
    ws = await W.create_workspace(str(repo), "main")
    assert (ws.commit, ws.base, ws.note) == (mine, "main", "")
    commit(repo.parent / "colleague", "b")
    git(repo.parent / "colleague", "push", "origin", "main")
    ws = await W.create_workspace(str(repo), "main")
    assert ws.commit == mine and "diverged" in ws.note
    assert (await W.create_workspace(str(repo), "origin/main")).base == "origin/main"


async def test_a_branch_pushed_since_the_last_fetch_is_found(repo):
    git(repo.parent / "colleague", "checkout", "-b", "brand-new")
    new = commit(repo.parent / "colleague", "n")
    git(repo.parent / "colleague", "push", "origin", "brand-new")
    assert (await W.create_workspace(str(repo), "brand new")).commit == new


async def test_offline_still_works_and_says_so(repo):
    git(repo, "remote", "set-url", "origin", str(repo.parent / "gone.git"))
    assert "Could not refresh" in (await W.create_workspace(str(repo), "main")).note


async def test_a_workspace_made_from_a_workspace_is_not_nested(repo):
    one = await W.create_workspace(str(repo), name="one")
    two = await W.create_workspace(one.path, "parley/one", name="fix/two")
    assert Path(two.path) == repo / ".claude/worktrees/fix-two" and two.branch == "fix/two"


async def test_names_never_collide(repo):
    paths = [(await W.create_workspace(str(repo), name="Same thing")).path for _ in range(3)]
    assert [Path(p).name for p in paths] == ["same-thing", "same-thing-2", "same-thing-3"]


async def test_unknown_branch_and_non_repo_leave_nothing_behind(repo, tmp_path):
    with pytest.raises(W.WorkspaceError, match="feat/rich-viewer"):
        await W.create_workspace(str(repo), "rich viewr")
    (tmp_path / "plain").mkdir()
    with pytest.raises(W.WorkspaceError, match="not a git"):
        await W.create_workspace(str(tmp_path / "plain"))
    assert not (repo / ".claude").exists()


async def test_a_failed_checkout_is_undone(repo):
    hook = repo / ".git/hooks/post-checkout"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(W.WorkspaceError):
        await W.create_workspace(str(repo), name="doomed")
    assert not (repo / ".claude/worktrees/doomed").exists()
    assert "doomed" not in git(repo, "branch", "--list") + git(repo, "worktree", "list")


@pytest.mark.parametrize(
    "said,expected",
    [
        ("feat/x-y", "feat/x-y"),
        ("origin/main", "main"),
        ("feat x y", "feat/x-y"),
        ("X Y", "feat/x-y"),
        ("dup", None),
        ("--force", None),
        ("", None),
    ],
)
def test_spoken_branch_names(said, expected):
    assert W.match_branch(said, ["main", "feat/x-y", "a/dup", "b/dup"]) == expected


def test_a_repo_is_known_through_its_worktrees():
    tree = {"repo": "one", "cwd": "/c/acme/.claude/worktrees/one"}
    assert repo_cwd([tree], "Acme") == "/c/acme"
    assert repo_cwd([tree], "one") == tree["cwd"]
    assert repo_cwd([tree, {"repo": "acme", "cwd": "/other/acme"}], "acme") == "/other/acme"
    assert repo_cwd([tree], "nope") is None


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("PARLEY_DEMO", "1")
    monkeypatch.setenv("PARLEY_HOME", str(tmp_path / "home"))
    from parley.server.app import create_app

    with TestClient(create_app()) as c:
        yield c


def test_api_is_host_only(client, repo):
    assert client.get("/api/branches", params={"cwd": str(repo)}).status_code == 403
    assert client.post("/api/workspaces", json={"cwd": str(repo)}).status_code == 403
    assert not (repo / ".claude").exists()


def test_api_creates_and_starts(client, repo, monkeypatch):
    from parley.server.app import AGENT_TOKEN

    started = []

    async def start(run, prompt, content=None):
        started.append((run.cwd, prompt, content))

    monkeypatch.setattr(client.app.state.manager, "_start_run", start)
    host = {"x-parley-agent": AGENT_TOKEN}
    b = client.get("/api/branches", params={"cwd": str(repo)}, headers=host).json()
    assert b["default"] == "main" and set(b["branches"]) == {"main", "feat/rich-viewer"}
    r = client.post("/api/workspaces", json={"cwd": str(repo), "prompt": " "}, headers=host).json()
    assert r["session"] is None and Path(r["workspace"]["path"]).is_dir()
    r = client.post(
        "/api/workspaces", json={"cwd": str(repo), "base": "rich viewer", "prompt": "go"}, headers=host
    ).json()
    assert r["session"]["cwd"] == r["workspace"]["path"] and r["session"]["branch"] == "parley/go"
    assert [x[:2] for x in started] == [(r["workspace"]["path"], "go")]
    up = client.post("/api/media", content=b"hello", headers={**host, "x-parley-name": "a.txt"}).json()
    r = client.post(
        "/api/workspaces", json={"cwd": str(repo), "prompt": "look", "attachments": [up["id"]]}, headers=host
    )
    assert r.status_code == 200 and "a.txt" in str(started[-1][2])
    r = client.post("/api/workspaces", json={"cwd": str(repo), "base": "zzz"}, headers=host)
    assert r.status_code == 400 and "zzz" in r.json()["detail"]
