"""A workspace: a git worktree on its own new branch, cut from a branch the human names.

It lives in `<repository>/.claude/worktrees/<name>`, where Claude Code puts its own. Nothing here changes
an existing checkout or branch: not which branch it has out, not its uncommitted changes.
"""

from __future__ import annotations

import asyncio
import difflib
import os
import re
from pathlib import Path

from pydantic import BaseModel

WORKTREES = ".claude/worktrees"
FETCH_TIMEOUT_S = 30
CHECKOUT_TIMEOUT_S = 180
_LOCK = asyncio.Lock()  # one at a time, so two requests can't pick the same name


class WorkspaceError(ValueError):
    pass


class Workspace(BaseModel):
    path: str
    branch: str  # the new branch
    base: str  # what it was cut from: "main" or "origin/main"
    commit: str
    repo: str
    note: str = ""  # something the human should know, e.g. the base could not be refreshed


async def _git(cwd: str | Path, *args: str, timeout: float = 20) -> str:
    # Parley may itself be running under a git hook; those variables would point git elsewhere.
    env = {
        k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
    }
    env["GIT_TERMINAL_PROMPT"] = "0"  # nobody is at a terminal to answer
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    try:
        proc = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=cwd,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as e:
        raise WorkspaceError(f"could not run git: {e}") from e
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except BaseException as e:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        if isinstance(e, TimeoutError):
            raise WorkspaceError(f"git {args[0]} took too long") from e
        raise
    if proc.returncode:
        lines = err.decode("utf-8", "replace").strip().splitlines()
        raise WorkspaceError(lines[-1][:300] if lines else f"git {args[0]} failed")
    return out.decode("utf-8", "replace").strip()


async def _try(cwd: str | Path, *args: str) -> str | None:
    try:
        return await _git(cwd, *args)
    except WorkspaceError:
        return None


async def _root(cwd: str) -> tuple[Path, Path]:
    """(main checkout, shared git directory) for any directory in a repository, worktrees included."""
    if not os.path.isdir(cwd):
        raise WorkspaceError(f"{cwd} is not a directory")
    common = await _try(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    top = await _try(cwd, "rev-parse", "--show-toplevel")
    if not common or not top:
        raise WorkspaceError(f"{cwd} is not a git checkout")
    shared = Path(common)
    # A submodule's or bare repository's git directory doesn't sit inside its checkout.
    return (shared.parent if shared.name == ".git" else Path(top)), shared


async def _refs(root: Path) -> tuple[list[str], list[str]]:
    """(local, origin) branch names, most recently committed first."""
    out = await _git(
        root, "for-each-ref", "--sort=-committerdate", "--format=%(refname)", "refs/heads", "refs/remotes/origin"
    )
    local, remote = [], []
    for ref in out.splitlines():
        if ref.startswith("refs/heads/"):
            local.append(ref.removeprefix("refs/heads/"))
        elif ref != "refs/remotes/origin/HEAD":
            remote.append(ref.removeprefix("refs/remotes/origin/"))
    return local, remote


async def _default(root: Path, names: list[str]) -> str:
    head = await _try(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    candidates = [head.removeprefix("origin/")] if head else []
    candidates += ["main", "master", await _try(root, "symbolic-ref", "--short", "HEAD") or ""]
    return next((c for c in candidates if c in names), "")


async def list_branches(cwd: str) -> dict:
    root, _ = await _root(os.path.expanduser(cwd))
    local, remote = await _refs(root)
    names = list(dict.fromkeys(local + remote))
    return {"branches": names[:200], "default": await _default(root, names)}


def _key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def match_branch(wanted: str, names: list[str]) -> str | None:
    """Exact, or the only branch it can mean: spoken names lose their punctuation and prefixes."""
    wanted = wanted.strip()
    for exact in (wanted, wanted.removeprefix("origin/")):
        if exact in names:
            return exact
    key = _key(wanted.removeprefix("origin/"))
    if not key:
        return None
    for how in (_key, lambda n: _key(n.rsplit("/", 1)[-1])):
        hits = [n for n in names if how(n) == key]
        if len(hits) == 1:
            return hits[0]
        if hits:
            return None
    return None


async def _base(root: Path, wanted: str) -> tuple[str, str, str]:
    """(ref name to show, commit, note) to start from, refreshed from origin when it is there."""
    local, remote = await _refs(root)
    names = list(dict.fromkeys(local + remote))
    has_origin = await _try(root, "remote", "get-url", "origin") is not None
    name = match_branch(wanted, names) if wanted.strip() else await _default(root, names)
    note = ""
    try:
        if name in remote:
            spec = f"+refs/heads/{name}:refs/remotes/origin/{name}"
            await _git(root, "fetch", "--no-tags", "origin", spec, timeout=FETCH_TIMEOUT_S)
        elif not name and has_origin:
            await _git(root, "fetch", "--no-tags", "origin", timeout=FETCH_TIMEOUT_S)
            local, remote = await _refs(root)
            names = list(dict.fromkeys(local + remote))
            name = match_branch(wanted, names) if wanted.strip() else await _default(root, names)
    except WorkspaceError as e:
        note = f"Could not refresh from origin, so it may be behind ({e})."
    if not name:
        if not wanted.strip():
            raise WorkspaceError("that repository has no default branch; say which branch to start from")
        by_key = {_key(n): n for n in names}
        close = difflib.get_close_matches(_key(wanted), list(by_key), n=4, cutoff=0.4)
        hint = ", ".join(by_key[c] for c in close) or ", ".join(names[:5])
        raise WorkspaceError(
            f"no single branch matches '{wanted}'" + (f". Closest: {hint}" if hint else "")
        )
    ours = f"refs/heads/{name}" if name in local else None
    theirs = f"refs/remotes/origin/{name}" if name in remote else None
    if wanted.strip() == f"origin/{name}" and theirs:
        ours = None  # asked for by its full name
    if ours and theirs:
        ahead, behind = (
            await _git(root, "rev-list", "--left-right", "--count", f"{ours}...{theirs}")
        ).split()
        if ahead == "0":
            ours = None  # the local branch is merely behind (or equal)
        elif behind != "0":
            note = f"{note} Local {name} and origin have diverged; started from the local one.".strip()
    ref = ours or theirs
    commit = await _git(root, "rev-parse", "--verify", f"{ref}^{{commit}}")
    return (name if ours else f"origin/{name}"), commit, note


def branch_for(name: str, prompt: str, base: str) -> str:
    """The new branch's name. `feat/x` is kept as given; a bare name goes under `parley/`."""
    text = name.strip() or " ".join(prompt.split()[:6]) or f"from {base}"
    if not name.strip():
        text = text.replace("/", " ")
    parts = [re.sub(r"[^a-z0-9]+", "-", p.lower()).strip("-")[:48].strip("-") for p in text.split("/")]
    parts = [p for p in parts if p] or ["workspace"]
    return "/".join(parts if len(parts) > 1 else ["parley", *parts])


async def create_workspace(cwd: str, base: str = "", name: str = "", prompt: str = "") -> Workspace:
    async with _LOCK:
        root, shared = await _root(os.path.expanduser(cwd))
        ref, commit, note = await _base(root, base)
        local, _ = await _refs(root)
        wanted = branch_for(name, prompt, ref)
        parent = root / WORKTREES
        await _keep_out_of_status(root, shared)
        parent.mkdir(parents=True, exist_ok=True)
        for n in range(1, 100):
            branch = wanted if n == 1 else f"{wanted}-{n}"
            path = parent / branch.removeprefix("parley/").replace("/", "-")
            if branch in local:
                continue
            try:
                path.mkdir()  # claims the name; git accepts an empty directory
                break
            except FileExistsError:
                continue
        else:
            raise WorkspaceError(f"too many workspaces are named {wanted}")
        made_branch = False
        try:
            await _git(root, "branch", "--no-track", branch, commit)
            made_branch = True
            await _git(root, "worktree", "add", str(path), branch, timeout=CHECKOUT_TIMEOUT_S)
        except BaseException:
            # Both names were claimed above, so this only undoes our own work.
            if made_branch:
                await _try(root, "worktree", "remove", "--force", str(path))
            if path.is_dir() and not any(path.iterdir()):
                path.rmdir()
            if made_branch and not path.exists():
                await _try(root, "update-ref", "-d", f"refs/heads/{branch}", commit)
            raise
        return Workspace(path=str(path), branch=branch, base=ref, commit=commit, repo=root.name, note=note)


async def _keep_out_of_status(root: Path, shared: Path) -> None:
    """Ignore workspaces in this clone only, so `git add -A` in the checkout can't pick one up."""
    if await _try(root, "check-ignore", "-q", f"{WORKTREES}/x") is not None:
        return
    exclude = shared / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    text = exclude.read_text() if exclude.exists() else ""
    sep = "" if not text or text.endswith("\n") else "\n"
    exclude.write_text(f"{text}{sep}{WORKTREES}/\n")
