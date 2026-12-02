"""A scripted busy call, to count how often Parley would break in.

Run it with `uv run python -m parley.simulate --compare` to see the same call
before and after the interruption budget. `--before` replays main as it was:
the transcript reader ignored `stop_reason`, quiet transcripts were triaged at
once, the server announced every settled transition, and the announcer used the
45-second override.

What is real and what is scripted:

* Real: the session manager (transitions, triage, announcements, dedupe), the
  status Parley reads off a Claude Code transcript (`status_from`), and the
  interruption policy under test. Jev is off, so triage and "should I
  interrupt?" use their heuristic fallbacks. With Jev on, the counts differ in
  detail but not in shape: the flapping and the 45-second override happen
  before or around Jev.
* Scripted: four Claude Code sessions in terminals doing ordinary work (text,
  thinking, tool calls, long test runs, the odd question, one permission
  prompt), two sessions Parley drives that deliver pull requests, and a human
  talking with Parley, including a technical discussion about one session in
  the middle of the call.

The clock is simulated, so a twenty-minute call runs in about a second.
"""

from __future__ import annotations

import argparse
import asyncio
import random
from collections import Counter
from dataclasses import dataclass, field
from types import SimpleNamespace

from .config import Settings
from .jev import decisions
from .jev.client import JevClient
from .jev.decisions import ConversationSnapshot, should_interrupt
from .sessions import claude_code
from .sessions.claude_code import TranscriptInfo, status_from
from .agent.news import Budget, Moment, NewsDesk
from .sessions import manager as manager_mod
from .sessions.manager import SessionManager
from .sessions.models import Delivery, Session, SessionEvent, Status

CALL_S = 20 * 60
DISCUSSION = (5 * 60, 12 * 60)  # a technical discussion (deep mode) about the first terminal session
POLL_S = 2.0
TICK_S = 0.5
SPEAK_S = 7.0  # how long Parley talks when it passes on news


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


# ------------------------------------------------------------------ the sessions
@dataclass
class TerminalSession:
    """A Claude Code session in a terminal, seen only through its transcript."""

    sid: str
    title: str
    rng: random.Random
    reads_stop_reason: bool = True  # False replays the old reader, which ignored stop_reason and permissionMode
    mode: str = "default"
    info: TranscriptInfo = field(init=False)
    mtime: float = 0.0
    script: list[tuple[float, str, str]] = field(default_factory=list)  # (at, kind, text)
    events: list[SessionEvent] = field(default_factory=list)
    news: int = 0  # turns that really ended, plus permission prompts: what a human would want to hear

    def __post_init__(self) -> None:
        self.info = TranscriptInfo(session_id=self.sid, title=self.title, cwd=f"/code/{self.sid}")
        if self.reads_stop_reason:
            self.info.permission_mode = self.mode

    def plan(self, start: float, end: float, permission_prompt_at: float | None = None) -> None:
        """Turn after turn of ordinary work until `end`."""
        t, turn, r = start, 0, self.rng
        while t < end:
            turn += 1
            self.script.append((t, "prompt", f"request {turn} for {self.title}"))
            for step in range(r.randint(6, 14)):
                if r.random() < 0.6:
                    t += r.uniform(1, 4)
                    self.script.append((t, "text~", f"{self.title} turn {turn} step {step}: now I'll check the next part."))
                # Thinking, or writing a large tool input, writes nothing to the transcript until it is done.
                t += r.uniform(10, 40) if r.random() < 0.3 else r.uniform(1, 6)
                tool = "Bash: pnpm test" if r.random() < 0.3 else "Edit: src/app.ts"
                self.script.append((t, "tool", f"{tool} #{turn}.{step}"))
                if permission_prompt_at and t >= permission_prompt_at:
                    self.news += 1
                    t += 200  # nobody is at the terminal to answer the prompt
                    permission_prompt_at = None
                elif tool.startswith("Bash"):  # test runs and builds: often slow
                    x = r.random()
                    t += r.uniform(1, 5) if x < 0.4 else r.uniform(10, 40) if x < 0.75 else r.uniform(40, 150)
                else:
                    t += r.uniform(0.5, 3)
                self.script.append((t, "result", ""))
            t += r.uniform(2, 8)
            ending = "Should I also update the docs?" if r.random() < 0.3 else "All 42 tests passed."
            self.script.append((t, "text", f"{self.title} turn {turn}: done with the change. {ending}"))
            self.news += t < end
            t += r.uniform(90, 360)  # the human gets to it later
        self.script.sort()

    def advance(self, now: float) -> bool:
        changed = False
        while self.script and self.script[0][0] <= now:
            at, kind, text = self.script.pop(0)
            i = self.info
            if kind == "prompt":
                i.last_user, i.last_kind, i.turns = text, "user", i.turns + 1
                self.events.append(SessionEvent(session_id=self.sid, kind="user", text=text))
            elif kind in ("text", "text~"):
                # "text~" is said mid-turn: Claude Code records stop_reason "tool_use" on it.
                i.last_assistant, i.last_kind = text, "assistant"
                if self.reads_stop_reason:
                    i.last_stop = "tool_use" if kind == "text~" else "end_turn"
                self.events.append(SessionEvent(session_id=self.sid, kind="assistant", text=text))
            elif kind == "tool":
                i.pending_tool, i.last_tool, i.last_kind = text, text, "assistant"
                i.last_stop = "tool_use" if self.reads_stop_reason else ""
                self.events.append(SessionEvent(session_id=self.sid, kind="tool", text=text))
            elif kind == "result":
                i.pending_tool, i.last_kind = "", "tool_result"
            self.mtime, changed = at, True
        return changed

    def session(self, now: float) -> Session:
        s = claude_code.to_session(self.info, self.mtime)
        s.status, s.status_reason = status_from(self.info, self.mtime, now)
        return s


@dataclass
class DrivenSession:
    """A session Parley started: it delivers a pull request, then ends its turn."""

    sid: str
    title: str
    rng: random.Random
    script: list[tuple[float, str]] = field(default_factory=list)
    news: int = 0

    def plan(self, start: float, end: float) -> None:
        t, r = start, self.rng
        while t < end:
            self.script.append((t, "start"))
            t += r.uniform(150, 280)
            self.script.append((t, "deliver"))
            self.news += t < end
            t += r.uniform(3, 15)
            self.script.append((t, "done"))
            t += r.uniform(120, 300)

    async def advance(self, now: float, m: SessionManager) -> None:
        while self.script and self.script[0][0] <= now:
            _, what = self.script.pop(0)
            s = m.sessions[self.sid]
            if what == "start":
                s.delivered, s.deliver_by, s.turns = None, int(now * 1000) + 300_000, s.turns + 1
                await m._update(self.sid, {"status": Status.WORKING, "last_user": f"request {s.turns}", "verified": None})
            elif what == "deliver":
                await m._delivered(s, Delivery(kind="pr", title=f"PR for {self.title}", summary="adds the retry"))
            else:
                await m._update(self.sid, {"status": Status.DONE, "last_assistant": "Opened the pull request. 12 tests passed."})


# ------------------------------------------------------------------ the human
def conversation(rng: random.Random) -> list[tuple[float, float, str]]:
    """(start, end, who) turns for the whole call. Pauses between turns are mostly short."""
    out, t = [], 0.0
    while t < CALL_S:
        u = rng.uniform(4, 15)
        out.append((t, t + u, "user"))
        t += u + rng.uniform(0.6, 2.5)
        a = rng.uniform(3, 12)
        out.append((t, t + a, "agent"))
        t += a
        # Someone reading the screen, thinking, or typing: an open pause.
        t += rng.uniform(10, 25) if rng.random() < 0.15 else rng.uniform(1, 6)
    return out


@dataclass
class Talk:
    turns: list[tuple[float, float, str]]
    start: float
    agent_until: float = 0.0  # Parley speaking news it chose to pass on

    def at(self, now: float) -> tuple[bool, bool, float]:
        rel = now - self.start
        user = any(a <= rel < b for a, b, w in self.turns if w == "user")
        agent = now < self.agent_until or any(a <= rel < b for a, b, w in self.turns if w == "agent")
        last_user_end = max((b for a, b, w in self.turns if w == "user" and a <= rel), default=0.0)
        return user, agent, 0.0 if user else rel - min(last_user_end, rel)

    def discussing(self, now: float) -> bool:
        return DISCUSSION[0] <= now - self.start < DISCUSSION[1]


# ------------------------------------------------------------------ interruption policies
@dataclass
class Spoken:
    at: float
    session_id: str
    category: str
    request: str
    summary: str
    during_discussion: bool
    related: bool


class LegacyAnnouncer:
    """The announcer's listen/deliver loop as it was before the interruption budget, minus LiveKit."""

    def __init__(self, jev: JevClient, clock: Clock):
        self.jev, self.clock = jev, clock
        self.queue: list[dict] = []
        self.said: set[str] = set()
        self.next_try = 0.0

    def offer(self, a: dict) -> None:
        key = f"{a['session_id']}:{a['category']}:{a['summary'][:60]}"
        if key not in self.said:
            a["key"], a["queued_at"] = key, self.clock()
            self.queue.append(a)

    async def pick(self, snap: ConversationSnapshot, quiet: bool, focus: str | None) -> list[dict]:
        now = self.clock()
        if not self.queue or snap.agent_speaking or now < self.next_try:
            return []
        self.queue.sort(key=lambda a: -a["urgency"])
        a = self.queue[0]
        if quiet and a["category"] not in ("approval", "blocked"):
            return []
        go, _ = await should_interrupt(self.jev, snap, a["summary"], a["urgency"], a["session_id"])
        waited = now - a["queued_at"]
        if not go and not (waited > 45 and not snap.user_speaking and snap.seconds_since_user_spoke > 3):
            self.next_try = now + 1.5
            return []
        self.queue.pop(0)
        self.said.add(a["key"])
        return [a]


class DeskAnnouncer:
    """The news desk and Jev's "say it now?", as the worker runs them."""

    def __init__(self, jev: JevClient, clock: Clock, budget: Budget | None = None):
        self.jev, self.clock = jev, clock
        self.desk = NewsDesk(budget or Budget(), clock)

    @property
    def queue(self):
        return self.desk.queue

    def offer(self, a: dict) -> None:
        self.desk.offer(a)

    async def pick(self, snap: ConversationSnapshot, quiet: bool, focus: str | None) -> list[dict]:
        # The discussion is deep mode on one session (before, the model was meant to call quiet_mode instead).
        self.desk.focus = focus
        items = self.desk.candidates(Moment(snap.user_speaking, snap.agent_speaking, snap.seconds_since_user_spoke))
        if not items:
            return []
        text = " ".join(n.summary for n in items)
        go, _ = await should_interrupt(self.jev, snap, text, max(n.urgency for n in items), items[0].session_id)
        if not go:
            self.desk.not_now()
            return []
        self.desk.mark_told(items)
        return [{"session_id": n.session_id, "category": n.category, "summary": n.summary} for n in items]


POLICIES = {"legacy": LegacyAnnouncer, "desk": DeskAnnouncer}


async def _old_triage(jev, s, events):
    """Triage as on main, where a terminal tool call that hung read as "finished" to the fallback."""
    if s.status == Status.WAITING and not s.pending_approval:
        return await decisions.triage(jev, s.model_copy(update={"status": Status.WORKING}), events)
    return await decisions.triage(jev, s, events)


class BeforeManager(SessionManager):
    """The manager as it was on main: every settled transition is announced, at once."""

    async def _announce(self, s, category, urgency, verified, summary):  # type: ignore[override]
        await self.hub.publish("announcement", {
            "session_id": s.id, "session": s.spoken_label(), "category": category,
            "urgency": round(urgency, 2), "verified": verified, "summary": summary})
        return True


# ------------------------------------------------------------------ the run
@dataclass
class Result:
    policy: str
    real_news: int
    published: Counter
    spoken: list[Spoken]
    held_at_end: int
    interruptions: int

    def report(self) -> str:
        by_cat = Counter(s.category for s in self.spoken)
        told = Counter((s.session_id, s.request, "outcome" if s.category in ("finished", "delivered") else s.summary) for s in self.spoken)
        repeats = sum(n - 1 for n in told.values() if n > 1)
        in_disc = [s for s in self.spoken if s.during_discussion]
        starts = sorted({s.at for s in self.spoken})
        windows = [sum(1 for t in starts if w <= t < w + 300) for w in range(0, CALL_S, 30)] or [0]
        lines = [
            f"policy: {self.policy}",
            f"  things worth hearing that happened:     {self.real_news} (turns that ended, deliveries, a permission prompt)",
            f"  announcements published by the server: {sum(self.published.values())} {dict(self.published)}",
            f"  times Parley broke in with news:        {self.interruptions}",
            f"  ...items of news said:                   {len(self.spoken)} {dict(by_cat)}",
            f"  ...repeats of news already given:        {repeats}",
            f"  ...items said during the technical discussion: {len(in_disc)} (unrelated to it: {sum(1 for s in in_disc if not s.related)})",
            f"  ...most interruptions in any five minutes:      {max(windows)}",
            f"  held for later at the end of the call:  {self.held_at_end}",
        ]
        return "\n".join(lines)


async def run(policy: str = "desk", seed: int = 7, before: bool = False) -> Result:
    rng = random.Random(seed)
    clock = Clock()
    settings = Settings(demo=False)
    hub_msgs: list[dict] = []

    class Hub:
        async def publish(self, kind, payload):
            if kind == "announcement":
                hub_msgs.append(payload)

    saved = dict(manager_mod.SETTLE_S)
    if before:
        manager_mod.SETTLE_S.update({k: 0.0 for k in saved})
        manager_mod.triage = _old_triage
    m = (BeforeManager if before else SessionManager)(settings, Hub(), JevClient(""))
    m.clock = clock
    m._baselined = True
    t0 = clock()

    # Permission modes in the mix seen in real transcripts: mostly auto, some bypass, some default.
    terms = [TerminalSession(f"t{i}", name, random.Random(seed * 10 + i), not before, mode) for i, (name, mode) in enumerate(
        [("Checkout flake", "auto"), ("Auth cookies", "bypassPermissions"), ("Search index", "default"), ("Billing export", "auto")])]
    for i, ts in enumerate(terms):
        ts.plan(t0 + i * 20, t0 + CALL_S, permission_prompt_at=t0 + 400 if i == 2 else None)
    drives = [DrivenSession(f"m{i}", name, random.Random(seed * 100 + i)) for i, name in enumerate(["Rate limit", "Retry queue"])]
    for i, d in enumerate(drives):
        m.sessions[d.sid] = Session(id=d.sid, source="claude-code", title=d.title, repo="api", managed=True)
        m.events[d.sid] = __import__("collections").deque(maxlen=50)
        d.plan(t0 + 30 + i * 90, t0 + CALL_S)

    talk = Talk(conversation(rng), t0)
    jev = JevClient("")
    desk = POLICIES[policy](jev, clock)
    published: Counter = Counter()
    spoken: list[Spoken] = []
    requests: dict[str, str] = {}  # news summary -> the request it was about, when it came in
    interruptions = 0
    focus = terms[0].sid
    next_poll = t0

    while clock() < t0 + CALL_S:
        now = clock()
        if now >= next_poll:
            for ts in terms:
                ts.advance(now)
                if ts.mtime:
                    await m._ingest(ts.session(now), list(ts.events))
            await m.tick()
            next_poll = now + POLL_S
        for d in drives:
            await d.advance(now, m)
        for a in hub_msgs:
            published[a["category"]] += 1
            src = m.sessions[a["session_id"]]
            requests[a["summary"]] = f"{src.turns}:{src.last_user}"
            desk.offer(dict(a))
        hub_msgs.clear()

        user, agent, since = talk.at(now)
        snap = ConversationSnapshot(user, agent, since, "", "the checkout flake")
        discussing = talk.discussing(now)
        picked = await desk.pick(snap, quiet=discussing, focus=focus if discussing else None)
        if policy != "legacy":  # the worker checks the session hasn't gone back to work before saying it
            picked = [a for a in picked if a["category"] == "delivered" or m.sessions[a["session_id"]].status != Status.WORKING]
        for a in picked:
            spoken.append(Spoken(now - t0, a["session_id"], a["category"], requests.get(a.get("summary", ""), ""),
                                 a.get("summary", ""), discussing, a["session_id"] == focus))
        if picked:
            interruptions += 1
            talk.agent_until = now + SPEAK_S
        clock.t += TICK_S
    held = len(getattr(desk, "queue", []))
    manager_mod.SETTLE_S.update(saved)
    manager_mod.triage = decisions.triage
    real = sum(ts.news for ts in terms) + sum(d.news for d in drives)
    return Result("before (main)" if before else f"after ({policy})", real, published, spoken, held, interruptions)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--policy", default="desk", choices=list(POLICIES))
    p.add_argument("--before", action="store_true", help="replay main as it was (implies --policy legacy)")
    p.add_argument("--compare", action="store_true", help="run each call before and after")
    p.add_argument("--seeds", type=int, default=1, help="run this many different calls")
    args = p.parse_args()
    for seed in range(7, 7 + args.seeds):
        print(f"call {seed - 6} (seed {seed})")
        if args.compare or args.before:
            print(asyncio.run(run("legacy", seed, before=True)).report())
        if args.compare or not args.before:
            print(asyncio.run(run(args.policy, seed)).report())
        print()


if __name__ == "__main__":
    main()
