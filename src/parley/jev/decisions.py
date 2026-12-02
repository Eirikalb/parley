"""The judgments Parley asks Jev, and the policy that reads them.

Jev answers narrow questions with probabilities. Policy lives here, in code,
with thresholds you can read and change without new inference:

* triage       when a session changes state: what happened, does it need a human,
               how urgent, and if it says it is done, does the evidence back that up?
* interrupt    should the voice agent break into the conversation now, or wait?
* instruction  before Parley forwards something you said to a coding agent:
               proceed, ask a clarifying question first, or push back?
* endpoint     has the speaker finished their thought, or are they mid-sentence?

Every function returns a Decision (shown in the UI with its probabilities) and
works without a Jev key, falling back to explicit heuristics marked as such.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..sessions.models import Decision, Session, SessionEvent, Status
from .client import JevClient, choice, noul, score

# ------------------------------------------------------------------ thresholds
NEEDS_HUMAN_AT = 0.6
VERIFIED_AT = 0.7
UNVERIFIED_BELOW = 0.35
INTERRUPT_AT = 0.55
FINISHED_THOUGHT_AT = 0.5

CATEGORIES = {
    "finished": "The agent says it completed what it was asked to do.",
    "question": "The agent is asking the human a question or for a decision before it can continue.",
    "blocked": "The agent hit an error, a failing command or a missing permission and cannot continue on its own.",
    "approval": "The agent is waiting for the human to approve a specific tool call or command.",
    "progress": "A routine progress update; nothing is needed from the human.",
}


@dataclass
class Triage:
    decision: Decision
    category: str
    needs_human: float
    urgency: float  # 0..1
    verified: bool | None
    announce: bool


def _tail_text(events: list[SessionEvent], n: int = 6) -> list[dict]:
    out = []
    for e in events[-n:]:
        if e.kind in ("assistant", "tool", "result", "error", "approval", "user"):
            out.append({"kind": e.kind, "text": e.text[:900]})
    return out


def triage_state(s: Session, events: list[SessionEvent]) -> dict:
    return {
        "session": {
            "title": s.title,
            "repository": s.repo,
            "status_from_the_transcript": s.status.value,
            "status_detail": s.status_reason,
            "what_the_human_last_asked": s.last_user[:1200],
            "pending_approval": s.pending_approval.summary if s.pending_approval else None,
        },
        "agent_last_message": s.last_assistant[-2500:],
        "recent_activity": _tail_text(events),
    }


TRIAGE_QUESTIONS = {
    "category": {
        "type": "choice",
        "instructions": "A coding agent just changed state. Which describes what is happening in `agent_last_message` and `session.pending_approval`?",
        "criteria": CATEGORIES,
    },
    "needs_human": {
        "type": "noul",
        "instructions": "Does the coding agent need a human to answer, decide or approve something before it can make further progress?",
        "criteria": {
            "true": "It asks a question, offers options, reports a blocker, or waits on an approval.",
            "false": "It reports progress or results and can carry on, or has nothing left to do.",
        },
    },
    "urgency": {
        "type": "score",
        "instructions": "How soon should the human hear about this?",
        "criteria": [
            "It can wait until the human asks for a recap.",
            "Worth mentioning at the next natural pause in the conversation.",
            "Work is blocked until the human responds, so they should hear about it right away.",
        ],
    },
    "done_supported": {
        "type": "noul",
        "instructions": (
            "Suppose the agent claims the task in `session.what_the_human_last_asked` is complete. "
            "Do `agent_last_message` and `recent_activity` contain concrete evidence for that claim, such as tests "
            "that ran and passed, a command that succeeded, a build, or files actually written?"
        ),
        "criteria": {
            "true": "There is specific evidence that the work was done and checked.",
            "false": "The completion is only asserted, or the evidence is missing, partial or failing.",
        },
    },
}

_Q = re.compile(
    r"\?\s*$|\b(should i|do you want|would you like|which (one|option)|let me know|confirm)\b", re.I
)
_ERR = re.compile(
    r"\b(error|failed|failing|traceback|exception|cannot|can't|unable|permission denied|not found)\b", re.I
)
_EVIDENCE = re.compile(
    r"\b(\d+ (tests? )?passed|all tests pass|tests pass|build (succeeded|passed)|exit code 0|✓|✅|green)\b",
    re.I,
)


_NOT_AN_ERROR = re.compile(
    r"\b0 (failed|failures?|errors?)\b|\bno (errors?|failures?)\b|\bwithout errors?\b", re.I
)


def heuristic_triage(s: Session, events: list[SessionEvent]) -> tuple[str, float, float, float]:
    text = _NOT_AN_ERROR.sub("", s.last_assistant[-1500:])
    if s.pending_approval:
        return "approval", 0.95, 1.0, 0.0
    if s.status == Status.ERROR or (s.status in (Status.IDLE, Status.DONE) and _ERR.search(text[-400:])):
        return "blocked", 0.85, 0.9, 0.0
    if s.status == Status.STALLED:
        return "blocked", 0.7, 0.6, 0.0
    if s.status == Status.WAITING:  # a tool call that has hung for a minute: most likely a permission prompt
        return "approval", 0.85, 0.9, 0.0
    if _Q.search(text[-300:]):
        return "question", 0.8, 0.6, 0.0
    evidence = 0.8 if _EVIDENCE.search(text + " ".join(e.text for e in events[-6:])) else 0.2
    return "finished", 0.25, 0.4, evidence


async def triage(jev: JevClient, s: Session, events: list[SessionEvent]) -> Triage:
    state = triage_state(s, events)
    answers, latency = await jev.ask(state, TRIAGE_QUESTIONS)
    if answers:
        category, probs = choice(answers, "category")
        category = category or "progress"
        needs_human = noul(answers, "needs_human")
        urgency = score(answers, "urgency") / 2.0
        done_supported = noul(answers, "done_supported")
        source = "jev"
        shown = {
            "category": probs,
            "needs_human": round(needs_human, 3),
            "urgency": round(urgency, 3),
            "done_supported": round(done_supported, 3),
        }
    else:
        category, needs_human, urgency, done_supported = heuristic_triage(s, events)
        source = "heuristic"
        shown = {
            "category": {category: 1.0},
            "needs_human": needs_human,
            "urgency": urgency,
            "done_supported": done_supported,
        }

    if s.pending_approval:  # an approval is a fact, not a judgment
        category, needs_human, urgency = "approval", max(needs_human, 0.95), 1.0

    verified: bool | None = None
    if category == "finished":
        verified = (
            True if done_supported >= VERIFIED_AT else False if done_supported < UNVERIFIED_BELOW else None
        )
    announce = needs_human >= NEEDS_HUMAN_AT or category in ("finished", "blocked", "approval", "question")
    outcome = _triage_outcome(category, needs_human, verified, announce)
    d = Decision(
        kind="triage",
        session_id=s.id,
        question=f"What just happened in “{s.title}”, and does it need you?",
        answers=shown,
        outcome=outcome,
        source=source,
        latency_ms=latency,
    )
    return Triage(d, category, needs_human, urgency, verified, announce)


def _triage_outcome(category: str, needs_human: float, verified: bool | None, announce: bool) -> str:
    what = {
        "finished": "says it is done",
        "question": "is asking you something",
        "blocked": "is blocked",
        "approval": "needs an approval",
        "progress": "made progress",
    }.get(category, category)
    proof = (
        {True: ", and the evidence backs it up", False: ", but shows no evidence it checked", None: ""}[
            verified
        ]
        if category == "finished"
        else ""
    )
    tail = "Tell the human." if announce else "Stay quiet; it's in the recap."
    return f"It {what}{proof}. {tail}"


# ------------------------------------------------------------------ interrupt


@dataclass
class ConversationSnapshot:
    user_speaking: bool
    agent_speaking: bool
    seconds_since_user_spoke: float
    last_user_utterance: str
    topic: str  # what the conversation is currently about, in a few words


INTERRUPT_QUESTIONS = {
    "interrupt_now": {
        "type": "noul",
        "instructions": (
            "A voice assistant is in a conversation with a programmer and has `announcement` to deliver about a "
            "background coding agent. Is it worth breaking into the current conversation to say it now, rather than "
            "waiting until the current topic wraps up?"
        ),
        "criteria": {
            "true": "The announcement blocks work, or it is directly about what the programmer is discussing now.",
            "false": "It is routine, or the programmer is mid-thought on something else and it can wait a minute.",
        },
    },
    "thought_finished": {
        "type": "noul",
        "instructions": "Has the programmer finished the thought in `conversation.last_thing_the_human_said`, so that speaking now would not cut them off?",
        "criteria": {
            "true": "The sentence closes, a question was asked, or they wrapped up.",
            "false": "They stopped mid-sentence, mid-list, or are clearly about to continue.",
        },
    },
}


async def should_interrupt(
    jev: JevClient, convo: ConversationSnapshot, announcement: str, urgency: float, session_id: str | None
) -> tuple[bool, Decision]:
    if convo.user_speaking:
        # Never talk over someone. This is a rule, not a judgment.
        return False, Decision(
            kind="interrupt",
            session_id=session_id,
            question="Say it now?",
            answers={"user_speaking": True},
            outcome="Wait: the human is talking.",
        )
    state = {
        "announcement": announcement,
        "announcement_urgency": round(urgency, 2),
        "conversation": {
            "current_topic": convo.topic,
            "last_thing_the_human_said": convo.last_user_utterance[-600:],
            "seconds_since_the_human_last_spoke": round(convo.seconds_since_user_spoke, 1),
        },
    }
    answers, latency = await jev.ask(state, INTERRUPT_QUESTIONS)
    if answers:
        p, finished = noul(answers, "interrupt_now"), noul(answers, "thought_finished")
        source = "jev"
    else:
        p = 0.9 if urgency >= 0.8 else (0.6 if convo.seconds_since_user_spoke > 4 else 0.3)
        finished = 0.8 if convo.seconds_since_user_spoke > 1.5 else 0.3
        source = "heuristic"
    quiet_long_enough = convo.seconds_since_user_spoke > 6 and not convo.agent_speaking
    # Work blocked on the human goes out at the first real pause, whatever the topic.
    blocking = urgency >= 0.9
    go = finished >= FINISHED_THOUGHT_AT and (p >= INTERRUPT_AT or quiet_long_enough or blocking)
    d = Decision(
        kind="interrupt",
        session_id=session_id,
        question=f"Break in now with: “{announcement[:160]}”?",
        answers={"interrupt_now": round(p, 3), "thought_finished": round(finished, 3)},
        outcome="Say it now." if go else "Hold it for the next pause.",
        source=source,
        latency_ms=latency,
    )
    return go, d


# ------------------------------------------------------------------ instruction


INSTRUCTION_QUESTIONS = {
    "stance": {
        "type": "choice",
        "instructions": (
            "A programmer said `instruction` to a coding agent working on `session`. Before forwarding it, what should "
            "an experienced engineering lead do?"
        ),
        "criteria": {
            "proceed": "The instruction is clear enough to act on given the session, including when it picks one of the options the agent itself proposed.",
            "clarify": "It is ambiguous in a way that would change what gets built, and the session has not already laid out the options; ask one short question first.",
            "push_back": "It conflicts with the session's evidence, undoes recent work, or is risky or destructive; state the concern and ask for confirmation.",
        },
    },
    "destructive": {
        "type": "noul",
        "instructions": "Would carrying out `instruction` delete data, discard uncommitted work, rewrite history, deploy, or touch production?",
    },
    "conflicts_with_evidence": {
        "type": "noul",
        "instructions": "Does `instruction` contradict something the coding agent reported in `session.agent_last_message` (for example, asking to ship when tests are failing)?",
    },
}

_DESTRUCTIVE = re.compile(
    r"\b(rm -rf|delete|drop table|force[- ]push|reset --hard|deploy|prod(uction)?|wipe|truncate)\b", re.I
)


async def assess_instruction(jev: JevClient, s: Session, instruction: str) -> tuple[str, Decision]:
    state = {
        "instruction": instruction,
        "session": {
            "title": s.title,
            "repository": s.repo,
            "status": s.status.value,
            "what_the_human_last_asked": s.last_user[:800],
            "agent_last_message": s.last_assistant[-1500:],
        },
    }
    answers, latency = await jev.ask(state, INSTRUCTION_QUESTIONS)
    if answers:
        stance, probs = choice(answers, "stance")
        destructive, conflicts = noul(answers, "destructive"), noul(answers, "conflicts_with_evidence")
        source = "jev"
        shown = {
            "stance": probs,
            "destructive": round(destructive, 3),
            "conflicts_with_evidence": round(conflicts, 3),
        }
    else:
        destructive = 0.9 if _DESTRUCTIVE.search(instruction) else 0.05
        conflicts = (
            0.7
            if (
                _ERR.search(s.last_assistant[-400:])
                and re.search(r"\b(ship|merge|deploy|release)\b", instruction, re.I)
            )
            else 0.1
        )
        stance = (
            "push_back"
            if destructive > 0.5 or conflicts > 0.5
            else ("clarify" if len(instruction.split()) < 3 else "proceed")
        )
        source = "heuristic"
        shown = {"stance": {stance: 1.0}, "destructive": destructive, "conflicts_with_evidence": conflicts}
    # Hard rule on top of the judgment: anything destructive gets read back first.
    if destructive >= 0.6:
        stance = "push_back"
    stance = stance or "proceed"
    outcome = {
        "proceed": "Forward it.",
        "clarify": "Ask one short question before forwarding.",
        "push_back": "Say what worries you and ask for confirmation before forwarding.",
    }[stance]
    return stance, Decision(
        kind="instruction",
        session_id=s.id,
        question=f"Forward “{instruction[:90]}” to {s.title}?",
        answers=shown,
        outcome=outcome,
        source=source,
        latency_ms=latency,
    )


# ------------------------------------------------------------------ endpoint


async def thought_finished(jev: JevClient, utterance: str) -> tuple[float, Decision]:
    q = {
        "finished": {
            "type": "noul",
            "instructions": "Has the speaker in `utterance` finished their thought, so that replying now would not cut them off mid-sentence?",
            "criteria": {
                "true": "The sentence closes, a question was asked, or they wrapped up.",
                "false": "They stopped mid-sentence, mid-list or mid-clause, or are clearly about to continue.",
            },
        }
    }
    answers, latency = await jev.ask({"utterance": utterance[-800:]}, q)
    if answers:
        p, source = noul(answers, "finished"), "jev"
    else:
        trailing = re.search(
            r"\b(and|or|but|so|because|then|the|a|to|with|like|um|uh)\s*$", utterance.strip(), re.I
        )
        p, source = (0.2 if trailing else 0.75), "heuristic"
    return p, Decision(
        kind="endpoint",
        question="Finished the thought?",
        answers={"finished": round(p, 3)},
        outcome="Floor is open." if p >= FINISHED_THOUGHT_AT else "Keep listening.",
        source=source,
        latency_ms=latency,
    )
