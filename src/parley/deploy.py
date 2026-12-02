"""Keep a running Parley on what has been merged.

`parley up --follow origin/main` checks the upstream branch every few seconds.
When something new lands there, it merges it into the checkout Parley runs from,
and `parley up` rebuilds and restarts in place. A merged pull request reaches
the app within a minute or so, without anyone touching a terminal.

The merge never forces anything: if the checkout has local changes the merge
would touch, or the merge conflicts, it is undone and Parley keeps running what
it has; the next new commit upstream tries again.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Update:
    before: str
    after: str
    subject: str  # the newest upstream commit's subject, for the log
    files: list[str] = field(default_factory=list)

    @property
    def web(self) -> bool:
        return any(f.startswith("web/") for f in self.files)

    @property
    def deps(self) -> bool:
        return any(f in ("pyproject.toml", "uv.lock") for f in self.files)


GENERATED = ("web/tsconfig.tsbuildinfo",)


class DeployError(Exception):
    pass


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise DeployError((r.stderr or r.stdout).strip()[:500] or f"git {' '.join(args)} failed")
    return r.stdout.strip()


def follow(repo: Path, upstream: str, skip: str = "") -> Update | None:
    """Merge `upstream` (e.g. "origin/main") into the checkout. None when there is nothing new.

    `skip` is an upstream commit that already failed to merge: it is not tried again until upstream moves.
    Raises DeployError when the merge can't be done cleanly; the checkout is left as it was.
    """
    remote, _, branch = upstream.partition("/")
    if branch and remote in _git(repo, "remote").split():
        _git(repo, "fetch", "--quiet", remote, branch)
    target = _git(repo, "rev-parse", upstream)
    if target == skip:
        return None
    before = _git(repo, "rev-parse", "HEAD")
    if subprocess.run(["git", "merge-base", "--is-ancestor", target, before], cwd=repo).returncode == 0:
        return None  # already running it
    subject = _git(repo, "log", "-1", "--format=%s", target)
    # Build output some branches still track: every local build changes it, so it would block every merge.
    for generated in GENERATED:
        subprocess.run(["git", "checkout", "--quiet", "--", generated], cwd=repo, capture_output=True)
    try:
        _git(repo, "merge", "--no-edit", "--quiet", upstream)
    except DeployError as e:
        subprocess.run(["git", "merge", "--abort"], cwd=repo, capture_output=True)
        raise DeployError(f"could not merge {upstream} ({target[:7]}): {e}") from e
    after = _git(repo, "rev-parse", "HEAD")
    files = _git(repo, "diff", "--name-only", before, after).splitlines()
    return Update(before=before, after=after, subject=subject, files=files)
