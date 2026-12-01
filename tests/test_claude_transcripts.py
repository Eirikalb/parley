import json
import time
from pathlib import Path

from parley.sessions import claude_code as cc
from parley.sessions.models import Status


def line(**d) -> str:
    return json.dumps(d)


def assistant(*blocks, ts="2026-12-01T10:00:00Z"):
    return line(type="assistant", cwd="/code/acme", gitBranch="main", timestamp=ts, message={"role": "assistant", "content": list(blocks)})


def user(*blocks, ts="2026-12-01T10:00:00Z"):
    return line(type="user", cwd="/code/acme", gitBranch="main", timestamp=ts, message={"role": "user", "content": list(blocks)})


def test_parse_lines_tracks_last_message_tool_and_titles():
    lines = [
        user({"type": "text", "text": "<system_instruction>harness stuff</system_instruction> Fix the login bug"}),
        line(type="ai-title", aiTitle="Login bug"),
        assistant({"type": "text", "text": "Looking at it."}, {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "pnpm test auth"}}),
        user({"type": "tool_result", "tool_use_id": "t1", "content": "ok"}),
        assistant({"type": "text", "text": "Fixed. 12 tests passed."}),
        line(type="custom-title", customTitle="My login fix"),
        line(type="cost-state", totalCostUSD=0.42),
        line(type="something-new", whatever=True),
        "not json at all",
    ]
    info = cc.parse_lines("s1", lines)
    assert info.title == "My login fix"  # a custom title beats the AI title
    assert info.first_prompt == "Fix the login bug"  # harness wrappers stripped
    assert info.last_assistant == "Fixed. 12 tests passed."
    assert info.last_tool == "Bash: pnpm test auth"
    assert info.pending_tool == ""
    assert info.cost_usd == 0.42
    assert info.cwd == "/code/acme" and info.branch == "main"
    assert [e.kind for e in info.events] == ["user", "assistant", "tool", "assistant"]


def test_pending_tool_without_result_is_reported():
    info = cc.parse_lines("s1", [assistant({"type": "tool_use", "id": "t9", "name": "Bash", "input": {"command": "rm -rf build"}})])
    assert info.pending_tool == "Bash: rm -rf build"


def test_status_rules_only_use_facts():
    now = time.time()
    waiting = cc.parse_lines("s", [assistant({"type": "tool_use", "id": "t", "name": "Bash", "input": {"command": "x"}})])
    assert cc.status_from(waiting, now - 2, now)[0] == Status.WORKING
    assert cc.status_from(waiting, now - 120, now)[0] == Status.WAITING

    thinking = cc.parse_lines("s", [user({"type": "text", "text": "go"})])
    assert cc.status_from(thinking, now - 30, now)[0] == Status.WORKING
    assert cc.status_from(thinking, now - 600, now)[0] == Status.STALLED

    finished = cc.parse_lines("s", [assistant({"type": "text", "text": "All done."})])
    assert cc.status_from(finished, now - 60, now)[0] == Status.IDLE


def test_discover_reads_head_and_tail_and_skips(tmp_path: Path):
    proj = tmp_path / "-code-acme"
    proj.mkdir()
    big = [user({"type": "text", "text": "Refactor the billing module"})]
    big += [assistant({"type": "text", "text": "x" * 2000}) for _ in range(200)]  # > HEAD_BYTES
    big += [assistant({"type": "text", "text": "Billing refactor complete."})]
    (proj / "aaa.jsonl").write_text("\n".join(big))
    (proj / "bbb.jsonl").write_text(user({"type": "text", "text": "Other task"}) + "\n" + assistant({"type": "text", "text": "ok"}))
    (proj / "empty.jsonl").write_text("")

    found = cc.discover(tmp_path, limit=10)
    by_id = {s.id: s for s, _ in found}
    assert set(by_id) == {"aaa", "bbb"}
    assert by_id["aaa"].title.startswith("Refactor the billing module")
    assert by_id["aaa"].last_assistant == "Billing refactor complete."
    assert by_id["aaa"].repo == "acme"

    assert {s.id for s, _ in cc.discover(tmp_path, limit=10, skip={"aaa"})} == {"bbb"}


def test_clean_prompt_strips_wrappers():
    assert cc.clean_prompt("<a>hidden</a> <b>also</b>  Do   the thing") == "Do the thing"
