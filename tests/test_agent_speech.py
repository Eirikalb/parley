from parley.agent.worker import agenda, speakable_reason


def test_commands_are_marked_never_read():
    assert speakable_reason("Bash: rm -rf build") == "running a shell command ⟦code: rm -rf build⟧"
    assert speakable_reason("needs approval: Bash: pnpm deploy").startswith("needs approval running a shell command ⟦code:")
    assert speakable_reason("thinking") == "thinking"


def test_agenda_counts_what_needs_the_human():
    sessions = [
        {"id": "a", "title": "Auth", "repo": "web", "status": "waiting", "status_reason": "", "attention": 1.0,
         "pending_approval": {"tool": "Bash", "summary": "Bash: rm -rf build"}},
        {"id": "b", "title": "Tests", "repo": "web", "status": "working", "status_reason": "Bash: pnpm test", "attention": 0},
        {"id": "c", "title": "Copy", "repo": "site", "status": "idle", "status_reason": "", "attention": 0},
    ]
    text = agenda(sessions)
    assert text.startswith("Needs the human: 1.")
    assert "Working: 1." in text and "Idle or done: 1." in text
    assert "rm -rf build" in text and "⟦code:" in text  # present for understanding, marked for speech


def test_recap_lines_are_for_humans():
    from parley.agent.worker import recap_line

    line = recap_line({"title": "Auth", "repo": "web", "status": "waiting", "pending_approval": {"tool": "Bash", "summary": "Bash: rm -rf build"}})
    assert line == "**Auth** (web): needs your approval to run `rm -rf build`"
    done = recap_line({"title": "Copy", "repo": "site", "status": "done", "verified": False, "last_assistant": "Rewrote it.\nMore."})
    assert done == "**Copy** (site): done, unverified. Rewrote it."
