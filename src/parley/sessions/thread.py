"""A session's thread, read back from its events: what it was asked, what it did, what it said.

Deep mode hands the voice model the whole thread (`deep_context`), so it can reason about the real work rather
than a status line. Everything that is code, a path or a command is wrapped in ⟦code: …⟧, which the persona
describes in words and never reads aloud.
"""

from __future__ import annotations

from collections import Counter

from .models import Session, SessionEvent

DEEP_LIMIT = 12_000  # characters handed to the voice model when it goes deep
_EDIT = ("Edit", "MultiEdit", "Write", "NotebookEdit")


def code(text: str) -> str:
    return f"⟦code: {text}⟧" if text else ""


def _one_line(text: str, n: int) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def requests(s: Session, events: list[SessionEvent], n: int = 5) -> list[tuple[str, str]]:
    """(who, text) for the last `n` things the session was asked, oldest first. Who is a name, "parley", or ""."""
    out: list[tuple[str, str]] = []
    for e in events:
        if e.kind == "user" and e.text.strip() and (not out or out[-1][1] != e.text):
            out.append((e.by, e.text))
    if not out and s.last_user:
        out.append(("", s.last_user))
    return out[-n:]


def since_last_request(events: list[SessionEvent]) -> list[SessionEvent]:
    for i in range(len(events) - 1, -1, -1):
        if events[i].kind == "user":
            return events[i + 1 :]
    return events


def actions(events: list[SessionEvent]) -> list[str]:
    """What it did, condensed: edits by file, commands with the last one, failures, other tools by count."""
    edited: list[str] = []
    commands: list[str] = []
    other: Counter[str] = Counter()
    failures: list[str] = []
    for e in events:
        if e.kind == "tool":
            tool, _, arg = e.text.partition(": ")
            if tool in _EDIT and arg:
                name = arg.rsplit("/", 1)[-1]
                if name not in edited:
                    edited.append(name)
            elif tool == "Bash":
                commands.append(arg)
            else:
                other[tool] += 1
        elif e.kind == "error":
            failures.append(_one_line(e.text, 160))
    out = []
    if edited:
        shown = ", ".join(edited[:6]) + (f" and {len(edited) - 6} more" if len(edited) > 6 else "")
        out.append(f"edited {len(edited)} file{'s' * (len(edited) > 1)}: {code(shown)}")
    if commands:
        out.append(
            f"ran {len(commands)} command{'s' * (len(commands) > 1)}, the last {code(_one_line(commands[-1], 140))}"
        )
    if other:
        out.append("also " + ", ".join(f"{t} ×{n}" for t, n in other.most_common(4)))
    for f in failures[-2:]:
        out.append(f"hit an error: {code(f)}")
    return out


def messages(events: list[SessionEvent], n: int = 8, each: int = 900) -> list[str]:
    said = [e.text for e in events if e.kind == "assistant" and e.text.strip()]
    return [_one_line(t, each) for t in said[-n:]]


def notes(events: list[SessionEvent], n: int = 4) -> list[str]:
    """Parley's own notes on the session: approvals, deliveries, resumes."""
    return [_one_line(e.text, 200) for e in events if e.kind == "note"][-n:]


def deep_context(s: Session, events: list[SessionEvent], diff: str = "") -> str:
    """Everything the voice model needs to think about one session with the human."""
    head = [f"Session: {s.title}" + (f" in {s.repo}" if s.repo else "") + (f", branch {code(s.branch)}" if s.branch else "")]
    state = f"Now: {s.status.value}" + (f" ({_one_line(s.status_reason, 160)})" if s.status_reason else "")
    if s.pending_approval:
        state += f". Waiting for approval to run {code(s.pending_approval.summary)}"
    if s.verified is True:
        state += ". Its last 'done' is backed by evidence in the transcript"
    elif s.verified is False:
        state += ". It says it's done but shows no evidence it checked"
    if s.delivered:
        state += f". Delivered: {s.delivered.title}"
    head.append(state)

    asked = requests(s, events)
    parts = ["\n".join(head)]
    if asked:
        lines = [
            f"{i}. " + (f"({who}) " if who and who != "parley" else "") + _one_line(t, 700)
            for i, (who, t) in enumerate(asked, 1)
        ]
        parts.append("What it was asked, oldest first:\n" + "\n".join(lines))
    did = actions(since_last_request(events))
    if did:
        parts.append("What it has done since the last request:\n" + "\n".join(f"- {a}" for a in did))
    said = messages(events)
    if said:
        parts.append("What it said, latest last:\n" + "\n".join(f"- {m}" for m in said))
    if n := notes(events):
        parts.append("Parley's notes:\n" + "\n".join(f"- {x}" for x in n))
    text = "\n\n".join(parts)
    if diff.strip():
        room = max(1500, DEEP_LIMIT - len(text) - 200)
        d = diff if len(diff) <= room else diff[:room] + "\n… (more on request: dig with what=diff)"
        text += f"\n\nIts uncommitted changes (for your understanding; describe, never read out):\n{code(d)}"
    return text[: DEEP_LIMIT + 400]
