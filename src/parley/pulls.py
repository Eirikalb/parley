"""A pull request as an artifact, read through the host's own `gh`.

The one write is `merge_pr`, and only a person triggers it: the Merge button,
host-only, never the voice agent. With `parley up --follow`, a merge to the
followed branch is how a fix goes live.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from .artifacts import MAX_DIFF
from .sessions.models import Artifact, Session

FIELDS = (
    "number,title,body,state,isDraft,author,baseRefName,headRefName,url,createdAt,"
    "additions,deletions,changedFiles,mergeable,reviewDecision,statusCheckRollup,reviews,comments,commits"
)
MAX_TEXT = 60_000  # GitHub's own limit on a body is 65,536


class GhError(Exception):
    pass


async def gh(cwd: str, *args: str) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(
            "gh",
            *args,
            cwd=cwd,
            env={**os.environ, "GH_PROMPT_DISABLED": "1", "NO_COLOR": "1", "GH_PAGER": "cat"},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as e:
        raise GhError("GitHub's `gh` command is not installed on the host.") from e
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=25)
    except TimeoutError as e:
        proc.kill()
        await proc.wait()
        raise GhError("GitHub took too long to answer.") from e
    if proc.returncode:
        lines = err.decode("utf-8", "replace").strip().splitlines()
        raise GhError(lines[0][:200] if lines else "gh failed")
    return out.decode("utf-8", "replace")


def _login(who: Any) -> str:
    return (who or {}).get("login") or "ghost"


def check_state(c: dict[str, Any]) -> str:
    """GitHub has two kinds of check; both become pass, fail, skip or pending."""
    if c.get("__typename") != "StatusContext" and c.get("status") != "COMPLETED":
        return "pending"
    raw = str(c.get("conclusion") or c.get("state") or "").upper()
    if raw == "SUCCESS":
        return "pass"
    if raw in ("SKIPPED", "NEUTRAL"):
        return "skip"
    return "pending" if raw in ("", "PENDING", "EXPECTED") else "fail"


def shape(view: dict[str, Any], comments: list[dict[str, Any]], note: str = "") -> dict[str, Any]:
    talk = [
        {"by": _login(c.get("author")), "body": (c.get("body") or "")[:MAX_TEXT], "at": c.get("createdAt") or "", "state": ""}
        for c in view.get("comments") or []
    ] + [
        {
            "by": _login(r.get("author")),
            "body": (r.get("body") or "")[:MAX_TEXT],
            "at": r.get("submittedAt") or "",
            "state": r.get("state") or "",
        }
        for r in view.get("reviews") or []
        if r.get("body") or r.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")
    ]
    threads: dict[int, dict[str, Any]] = {}
    for c in sorted(comments, key=lambda c: c.get("id") or 0):
        item = {
            "by": _login(c.get("user")),
            "body": (c.get("body") or "")[:MAX_TEXT],
            "at": c.get("created_at") or "",
        }
        parent = threads.get(c.get("in_reply_to_id") or 0)
        if parent:
            parent["comments"].append(item)
            continue
        threads[c.get("id") or 0] = {
            "path": c.get("path") or "",
            "line": c.get("line"),  # None once the code it was about has changed
            "side": c.get("side") or "RIGHT",
            "comments": [item],
        }
    return {
        "number": view["number"],
        "title": view.get("title") or "",
        "body": (view.get("body") or "")[:MAX_TEXT],
        "state": "DRAFT" if view.get("isDraft") and view.get("state") == "OPEN" else view.get("state") or "",
        "author": _login(view.get("author")),
        "base": view.get("baseRefName") or "",
        "head": view.get("headRefName") or "",
        "url": view.get("url") or "",
        "created_at": view.get("createdAt") or "",
        "additions": view.get("additions") or 0,
        "deletions": view.get("deletions") or 0,
        "changed_files": view.get("changedFiles") or 0,
        "conflicts": view.get("mergeable") == "CONFLICTING",
        "review": view.get("reviewDecision") or "",
        "checks": [
            {
                "name": c.get("name") or c.get("context") or "check",
                "state": check_state(c),
                "url": c.get("detailsUrl") or c.get("targetUrl") or "",
            }
            for c in view.get("statusCheckRollup") or []
        ],
        "commits": [
            {"oid": (c.get("oid") or "")[:7], "title": c.get("messageHeadline") or ""} for c in view.get("commits") or []
        ],
        "conversation": sorted(talk, key=lambda t: t["at"]),
        "threads": list(threads.values()),
        "note": note,
    }


async def merge_pr(s: Session, number: int) -> str:
    """Merge with a merge commit, as this repository's history does. Returns the base branch."""
    cwd = os.path.expanduser(s.cwd)
    if not s.cwd or not Path(cwd).is_dir():
        raise GhError("This session has no working directory to merge from.")
    view = json.loads(await gh(cwd, "pr", "view", str(number), "--json", "state,isDraft,mergeable,baseRefName"))
    base = view.get("baseRefName") or "its base"
    if view.get("state") != "OPEN":
        raise GhError(f"Pull request #{number} is {str(view.get('state') or 'not open').lower()}, so there's nothing to merge.")
    if view.get("isDraft"):
        raise GhError(f"Pull request #{number} is a draft. Mark it ready for review first.")
    if view.get("mergeable") == "CONFLICTING":
        raise GhError(f"Pull request #{number} conflicts with {base}. Ask the session to merge {base} in first.")
    await gh(cwd, "pr", "merge", str(number), "--merge")
    return base


async def pr_artifact(s: Session, number: int | None = None) -> Artifact:
    def sorry(why: str) -> Artifact:
        return Artifact(
            kind="pr",
            title=f"Pull request in {s.repo or s.title}",
            session_id=s.id,
            content=f"({' '.join(why.split())})",
            language="text",
        )

    cwd = os.path.expanduser(s.cwd)
    if not s.cwd or not Path(cwd).is_dir():
        return sorry("This session has no working directory to find a pull request from.")
    pick = [str(number)] if number else []
    try:
        view = json.loads(await gh(cwd, "pr", "view", *pick, "--json", FIELDS))
    except GhError as e:
        return sorry(str(e))
    n = str(view["number"])

    async def threads() -> list[dict[str, Any]]:
        pages = await gh(cwd, "api", "--paginate", "--slurp", f"repos/{{owner}}/{{repo}}/pulls/{n}/comments?per_page=100")
        return [c for page in json.loads(pages) for c in page]

    diff, comments = await asyncio.gather(gh(cwd, "pr", "diff", n), threads(), return_exceptions=True)
    notes = []
    if isinstance(diff, BaseException):  # GitHub refuses very large diffs; the rest is still worth showing
        notes.append(f"The files could not be loaded: {diff}")
        diff = ""
    if isinstance(comments, BaseException):
        notes.append(f"Review comments could not be loaded: {comments}")
        comments = []
    if len(diff) > MAX_DIFF * 3:
        diff = diff[: MAX_DIFF * 3] + "\n… (diff truncated)"
    return Artifact(
        kind="pr",
        title=f"#{n} {view.get('title') or ''}",
        session_id=s.id,
        content=diff,
        language="diff",
        pr=shape(view, comments, " ".join(notes)),
    )
