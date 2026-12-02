import asyncio
import json

from parley import pulls
from parley.sessions.models import Session

VIEW = {
    "number": 7,
    "title": "T",
    "state": "OPEN",
    "isDraft": True,
    "author": None,
    "mergeable": "CONFLICTING",
    "statusCheckRollup": [
        {"__typename": "CheckRun", "name": "a", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"__typename": "CheckRun", "name": "b", "status": "IN_PROGRESS", "conclusion": ""},
        {"__typename": "CheckRun", "name": "c", "status": "COMPLETED", "conclusion": "TIMED_OUT"},
        {"__typename": "StatusContext", "context": "d", "state": "SUCCESS"},
        {"__typename": "StatusContext", "context": "e", "state": "PENDING"},
        {"__typename": "CheckRun", "name": "f", "status": "COMPLETED", "conclusion": "SKIPPED"},
    ],
    "comments": [{"author": {"login": "z"}, "body": "later", "createdAt": "2026-02-02"}],
    "reviews": [
        {"author": {"login": "y"}, "body": "", "state": "APPROVED", "submittedAt": "2026-02-01"},
        {"author": {"login": "y"}, "body": "", "state": "COMMENTED", "submittedAt": "2026-02-01"},
    ],
}
COMMENTS = [
    {"id": 2, "in_reply_to_id": 1, "user": {"login": "b"}, "body": "reply", "path": "x.py"},
    {"id": 1, "user": {"login": "a"}, "body": "first", "path": "x.py", "line": 3, "side": "LEFT"},
    {"id": 3, "user": {"login": "a"}, "body": "old", "path": "x.py", "line": None},
]


def test_shape():
    pr = pulls.shape(VIEW, COMMENTS)
    assert [c["state"] for c in pr["checks"]] == ["pass", "pending", "fail", "pass", "pending", "skip"]
    assert (pr["state"], pr["author"], pr["conflicts"]) == ("DRAFT", "ghost", True)
    assert [(c["by"], c["state"]) for c in pr["conversation"]] == [("y", "APPROVED"), ("z", "")]
    assert [(t["line"], t["side"], len(t["comments"])) for t in pr["threads"]] == [(3, "LEFT", 2), (None, "RIGHT", 1)]


def test_a_pr_survives_its_diff_failing(monkeypatch, tmp_path):
    async def fake(cwd, *args):
        if args[:2] == ("pr", "view"):
            assert args[2] == "7"
            return json.dumps(VIEW)
        if args[:2] == ("pr", "diff"):
            raise pulls.GhError("too large")
        return json.dumps([COMMENTS[:1], COMMENTS[1:]])

    monkeypatch.setattr(pulls, "gh", fake)
    art = asyncio.run(pulls.pr_artifact(Session(id="s", source="demo", title="t", cwd=str(tmp_path)), 7))
    assert art.pr and "too large" in art.pr["note"] and len(art.pr["threads"]) == 2


def test_no_pr_is_said_plainly(monkeypatch, tmp_path):
    async def fake(cwd, *args):
        raise pulls.GhError("no pull requests found for branch \"x\"")

    monkeypatch.setattr(pulls, "gh", fake)
    art = asyncio.run(pulls.pr_artifact(Session(id="s", source="demo", title="t", cwd=str(tmp_path))))
    assert art.pr is None and art.content == '(no pull requests found for branch "x")'
