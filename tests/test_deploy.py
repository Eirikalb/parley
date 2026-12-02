"""`parley up --follow`: what lands upstream is merged into the running checkout, never forced."""

import subprocess
from pathlib import Path

import pytest

from parley.deploy import DeployError, follow


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(cwd: Path, path: str, text: str, msg: str) -> None:
    f = cwd / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)
    git(cwd, "add", path)
    git(cwd, "commit", "-qm", msg)


@pytest.fixture()
def pair(tmp_path: Path):
    """An upstream repository and a running checkout cloned from it, on its own branch."""
    up = tmp_path / "up"
    up.mkdir()
    git(up, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@example.com"), ("user.name", "t")):
        git(up, "config", k, v)
    commit(up, "app.py", "v1\n", "first")
    live = tmp_path / "live"
    git(tmp_path, "clone", "-q", str(up), str(live))
    for k, v in (("user.email", "t@example.com"), ("user.name", "t")):
        git(live, "config", k, v)
    git(live, "switch", "-qc", "integrate")
    commit(live, "local.py", "mine\n", "local work")
    return up, live


def test_nothing_new_is_a_no_op(pair):
    _, live = pair
    assert follow(live, "origin/main") is None


def test_a_merged_change_is_pulled_in_with_what_it_touched(pair):
    up, live = pair
    commit(up, "web/src/App.tsx", "ui\n", "Add a button")
    u = follow(live, "origin/main")
    assert u and u.subject == "Add a button" and u.files == ["web/src/App.tsx"]
    assert u.web and not u.deps
    assert (live / "local.py").exists()  # the checkout's own work stays
    assert follow(live, "origin/main") is None


def test_dependency_changes_are_flagged(pair):
    up, live = pair
    commit(up, "uv.lock", "lock\n", "Bump deps")
    assert follow(live, "origin/main").deps


def test_a_conflict_leaves_the_checkout_as_it_was(pair):
    up, live = pair
    commit(up, "local.py", "theirs\n", "Conflicting change")
    head = git(live, "rev-parse", "HEAD")
    with pytest.raises(DeployError, match="could not merge"):
        follow(live, "origin/main")
    assert git(live, "rev-parse", "HEAD") == head
    assert git(live, "status", "--porcelain") == ""
    # The same upstream commit is not retried; a newer one is.
    assert follow(live, "origin/main", skip=git(live, "rev-parse", "origin/main")) is None


def test_uncommitted_work_the_merge_would_touch_blocks_it(pair):
    up, live = pair
    commit(up, "app.py", "v2\n", "Change app")
    (live / "app.py").write_text("editing\n")
    with pytest.raises(DeployError):
        follow(live, "origin/main")
    assert (live / "app.py").read_text() == "editing\n"


def test_tracked_build_output_does_not_block_a_merge(pair):
    up, live = pair
    commit(up, "web/tsconfig.tsbuildinfo", "a\n", "tracked build info")
    follow(live, "origin/main")
    (live / "web/tsconfig.tsbuildinfo").write_text("rebuilt locally\n")
    commit(up, "web/tsconfig.tsbuildinfo", "b\n", "Someone committed a rebuild")
    assert follow(live, "origin/main") is not None
