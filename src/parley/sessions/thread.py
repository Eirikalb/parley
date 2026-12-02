"""A session's thread, read back from its events: what it was asked, what it did, what it said.

Deep mode hands the voice model the whole thread (`deep_context`), so it can reason about the real work rather
than a status line. At the desk, every decision comes with a short `brief` of the same thread: what it was
asked, what it tried, what it needs now and what is at stake. Everything that is code, a path or a command is wrapped in ⟦code: …⟧, which the persona
describes in words and never reads aloud.
"""

from __future__ import annotations

import re
from collections import Counter

from .models import Session, SessionEvent, now_ms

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


# ------------------------------------------------------------------ the desk's briefing
_OPTION = re.compile(r"^\s*(?:\d+[.)]|[-*•]|\(?[a-cA-C][.)]|option\s+\w+:?)\s+(.{3,})$", re.I)
_RISKY = re.compile(
    r"\b(rm -rf|delete|drop table|force[- ]push|push --force|reset --hard|deploy|prod(uction)?|wipe|truncate|migrat\w*)\b",
    re.I,
)


def options(text: str, n: int = 3) -> list[str]:
    """The choices an agent laid out at the end of its message, if it listed them."""
    found = [m.group(1).strip() for line in (text or "").splitlines()[-25:] if (m := _OPTION.match(line))]
    return [_one_line(o, 110) for o in found[:n]]


def _ago(ts_ms: int | None) -> str:
    if not ts_ms:
        return ""
    m = max(0, round((now_ms() - ts_ms) / 60000))
    return "just now" if m < 1 else f"{m} min ago" if m < 90 else f"{round(m / 60)} h ago"


def brief(s: Session, events: list[SessionEvent], memory: str = "") -> str:
    """The least the human needs to decide on a session right away: what it was asked, what it tried, what it
    needs now, and what is at stake. A few short lines for the voice model, not to be read out as is."""
    asked = requests(s, events, n=10)
    lines = [f"Thread: {s.spoken_label()}"]
    if asked:
        who, latest = asked[-1]
        when = next((e.ts for e in reversed(events) if e.kind == "user"), None)
        by = f"by {who}, " if who and who != "parley" else ""
        lines.append(f"Asked ({by}{_ago(when) or 'earlier'}): {_one_line(latest, 220)}")
        if len(asked) > 1 and asked[0][1] != latest:
            lines.append(f"Original goal: {_one_line(asked[0][1], 140)}")
    if did := actions(since_last_request(events)):
        lines.append("Tried: " + "; ".join(did[:3]))
    now, stake = _now_and_stake(s)
    waited = _ago(s.last_activity)
    lines.append(f"Now: {now}" + (f" (since {waited})" if waited and s.status.value != "working" else ""))
    if stake:
        lines.append(f"At stake: {stake}")
    if memory:
        lines.append(memory)
    return "\n".join(lines)


def _now_and_stake(s: Session) -> tuple[str, str]:
    last = s.last_assistant.strip()
    tail = _one_line(last[-400:], 300)
    if s.pending_approval:
        cmd = s.pending_approval.summary.partition(": ")[2] or s.pending_approval.summary
        risk = "it deletes, rewrites or deploys something; " if _RISKY.search(cmd) else ""
        return (
            f"waiting for approval to run {code(cmd)}",
            f"{risk}it is paused until you answer.",
        )
    if s.status.value == "waiting":
        return f"stuck on {code(s.status_reason.removeprefix('waiting on '))}, maybe a prompt in its terminal", (
            "it may be paused until someone answers in its terminal."
        )
    if s.status.value in ("error", "stalled"):
        return f"blocked: {_one_line(s.status_reason or tail, 200)}", "it can't go on by itself."
    if s.delivered:
        what = {"pr": "a pull request", "file": "a file", "changes": "its changes", "message": "its last reply"}
        return (
            f"delivered {what.get(s.delivered.kind, 'something')}: {s.delivered.title}",
            "merge, change or drop it." if s.delivered.kind == "pr" else "review it.",
        )
    opts = options(last)
    if last.rstrip().endswith("?") or opts:
        stake = ("it offered: " + " / ".join(opts) + ".") if opts else "it waits for your answer."
        return f"asks: {_one_line(last[-300:], 300)}", stake
    if s.status.value in ("idle", "done"):
        proof = {True: "verified by the transcript", False: "no evidence it checked", None: ""}[s.verified]
        return f"says it's done: {tail}" + (f" ({proof})" if proof else ""), (
            "whether to trust it as is." if s.verified is False else ""
        )
    return f"{s.status.value}: {_one_line(s.status_reason, 160)}", ""
