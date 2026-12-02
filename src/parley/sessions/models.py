"""The shape every source (Claude Code, Viktor, demo) reports in."""

from __future__ import annotations

import time
import uuid
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


class Status(StrEnum):
    WORKING = "working"  # producing output right now
    WAITING = "waiting"  # blocked on a human: an approval or a question
    IDLE = "idle"  # finished its turn; nothing pending
    DONE = "done"  # a run started from Parley returned a result
    ERROR = "error"
    STALLED = "stalled"  # a prompt went in and nothing came back for a while


class Approval(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ap"))
    tool: str
    summary: str
    input: dict[str, Any] = Field(default_factory=dict)
    created_at: int = Field(default_factory=now_ms)


class Delivery(BaseModel):
    """What a request handed back: a pull request, a file, or (when the session gave nothing) its changes."""

    kind: Literal["pr", "file", "changes", "message"]
    title: str
    summary: str = ""
    artifact_id: str = ""
    by_parley: bool = False  # Parley showed it because the session didn't deliver in time
    at: int = Field(default_factory=now_ms)


class Session(BaseModel):
    id: str
    source: Literal["claude-code", "viktor", "demo"]
    title: str
    cwd: str = ""
    repo: str = ""
    branch: str = ""
    status: Status = Status.IDLE
    status_reason: str = ""
    # None = no claim to check. True/False = Jev (or the fallback) read the evidence.
    verified: bool | None = None
    last_activity: int = Field(default_factory=now_ms)
    last_assistant: str = ""
    last_user: str = ""
    last_tool: str = ""
    managed: bool = False  # Parley holds a live SDK client for it
    controllable: bool = True
    pending_approval: Approval | None = None
    cost_usd: float | None = None
    turns: int = 0
    attention: float = 0.0  # 0..1, how much this wants a human now (from triage)
    deliver_by: int | None = None  # when the current request's deliverable is due (ms); None = nothing asked
    delivered: Delivery | None = None  # what the current request handed back

    def spoken_label(self) -> str:
        return f"{self.title} ({self.repo})" if self.repo and self.repo not in self.title else self.title


EventKind = Literal[
    "user", "assistant", "tool", "tool_result", "status", "approval", "result", "error", "note"
]


class SessionEvent(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ev"))
    session_id: str
    kind: EventKind
    text: str = ""
    by: str = ""  # who sent a user message: a participant name or "parley"
    ts: int = Field(default_factory=now_ms)
    data: dict[str, Any] = Field(default_factory=dict)


class Decision(BaseModel):
    """One typed judgment and the policy outcome it led to. Shown in the UI as-is."""

    id: str = Field(default_factory=lambda: new_id("dc"))
    kind: Literal["triage", "interrupt", "instruction", "endpoint"]
    session_id: str | None = None
    question: str
    answers: dict[str, Any] = Field(default_factory=dict)
    outcome: str
    source: Literal["jev", "heuristic"] = "heuristic"
    latency_ms: int = 0
    ts: int = Field(default_factory=now_ms)


class Artifact(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ar"))
    kind: Literal["diff", "message", "transcript", "file", "plan", "recap", "pr"]
    title: str
    session_id: str | None = None
    content: str
    language: str = "markdown"
    events: list[SessionEvent] = Field(default_factory=list)  # what a transcript is made of
    pr: dict[str, Any] | None = None  # the pull request, when kind is "pr"
    assets: list[str] = Field(default_factory=list)  # media it shows, as written; fetched by position
    _files: list[Path] = PrivateAttr(default_factory=list)  # where each asset is on disk; never sent
    shown_by: str = "parley"
    ts: int = Field(default_factory=now_ms)


class Recap(BaseModel):
    id: str = Field(default_factory=lambda: new_id("rc"))
    room: str
    text: str
    ts: int = Field(default_factory=now_ms)
