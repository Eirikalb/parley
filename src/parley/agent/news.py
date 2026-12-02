"""When Parley may break into a call with background news, and what it says.

The server announces a session's news once per request (see SessionManager._announce). This desk decides when the
voice agent passes it on. It has no LiveKit in it, so the rules can be tested and simulated:

* One item per session. Newer news about a session replaces what was queued for it: the state moved on.
* Never twice. Each piece of news has a key; once told (or covered by a session_details call), it is never queued
  again on this call.
* An interruption budget. Urgent news (an approval, a blocker, a question) may break in at a pause Jev judges
  open, but not within `min_gap_s` of the last interruption. Several urgent items are one interruption: Parley
  says how many and briefs them one at a time, as the prompt already asks. Routine news (a finished turn, a deliverable) waits
  for a real lull, at most once every `routine_gap_s` and `routine_per_window` times per `window_s`, and goes out
  as one digest of everything routine that is waiting.
* No override. Before, anything Jev held went out anyway after 45 seconds at the first three-second pause. Now held
  news stays held until a real lull, or until the human asks what's new.
* Quiet holds routine news and questions; approvals and blockers still come through, as the quiet button promises.
* Deep mode (`focus` set to one session): only news about that session may come in, and it is worked into the
  discussion. Everything else is held, urgent or not, until the human steps back to the desk.
* Stale routine news (older than `stale_s`) is not volunteered; it is still there when the human asks.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

URGENT = {"approval", "blocked", "question"}


@dataclass
class Budget:
    min_gap_s: float = 30.0  # between any two interruptions Parley starts itself
    routine_gap_s: float = 150.0  # between two routine ones
    routine_per_window: int = 3
    window_s: float = 15 * 60.0
    lull_s: float = 6.0  # routine news waits until the human has been quiet this long, and Parley is silent
    stale_s: float = 20 * 60.0  # routine news older than this is left for when the human asks


@dataclass
class News:
    key: str
    session_id: str
    session: str
    category: str
    urgency: float
    summary: str
    at: float
    verified: bool | None = None
    thread: str = ""  # what it was asked, what it tried, what it needs, what is at stake

    @property
    def urgent(self) -> bool:
        return self.category in URGENT

    @classmethod
    def from_payload(cls, a: dict, at: float) -> News:
        key = a.get("key") or f"{a['session_id']}:{a['category']}:{a['summary'][:60]}"
        return cls(
            key=key,
            session_id=a["session_id"],
            session=a.get("session", ""),
            category=a["category"],
            urgency=float(a.get("urgency", 0.5)),
            summary=a["summary"],
            at=at,
            verified=a.get("verified"),
            thread=a.get("thread", ""),
        )


@dataclass
class Moment:
    """What the conversation is like right now, as far as interrupting goes."""

    user_speaking: bool
    agent_busy: bool  # speaking, thinking, or still starting
    seconds_since_user_spoke: float


@dataclass
class NewsDesk:
    budget: Budget = field(default_factory=Budget)
    clock: Callable[[], float] = time.time
    quiet: bool = False
    focus: str | None = None  # deep mode: the one session being discussed
    queue: dict[str, News] = field(default_factory=dict)  # session id -> its latest untold news
    told: set[str] = field(default_factory=set)
    spoken_at: list[float] = field(default_factory=list)
    routine_at: list[float] = field(default_factory=list)
    not_before: float = 0.0  # backoff after a "not now" from Jev

    # ------------------------------------------------------------ in
    def offer(self, payload: dict) -> str:
        """Take an announcement from the server. Returns what happened to it: repeat, queued or replaced."""
        n = News.from_payload(payload, self.clock())
        if n.key in self.told:
            return "repeat"
        old = self.queue.get(n.session_id)
        if old and old.key == n.key:
            return "repeat"
        self.queue[n.session_id] = n
        return "replaced" if old else "queued"

    # ------------------------------------------------------------ out
    def candidates(self, m: Moment) -> list[News]:
        """What may be said now, before Jev's judgment: one urgent item, or a digest of routine ones. Empty when
        nothing may break in."""
        now = self.clock()
        if not self.queue or m.user_speaking or m.agent_busy or now < self.not_before:
            return []
        if self.spoken_at and now - self.spoken_at[-1] < self.budget.min_gap_s:
            return []
        if self.focus:  # deep mode: only the session under discussion
            return sorted((n for n in self.queue.values() if n.session_id == self.focus), key=lambda n: n.at)
        urgent = [n for n in self.queue.values() if n.urgent]
        if self.quiet:  # what the quiet button promises: approvals and blockers still come through
            urgent = [n for n in urgent if n.category in ("approval", "blocked")]
        if urgent:  # all of them, most urgent first: one interruption that opens a briefing
            return sorted(urgent, key=lambda n: (-n.urgency, n.at))
        if self.quiet or m.seconds_since_user_spoke < self.budget.lull_s:
            return []
        if self.routine_at and now - self.routine_at[-1] < self.budget.routine_gap_s:
            return []
        recent = [t for t in self.routine_at if now - t < self.budget.window_s]
        if len(recent) >= self.budget.routine_per_window:
            return []
        fresh = [n for n in self.queue.values() if now - n.at < self.budget.stale_s]
        return sorted(fresh, key=lambda n: n.at)

    def not_now(self, seconds: float = 1.5) -> None:
        self.not_before = self.clock() + seconds

    def mark_told(self, items: list[News], interrupted: bool = True) -> None:
        """These were said (or covered some other way). `interrupted` is False when the human asked for them."""
        now = self.clock()
        for n in items:
            self.told.add(n.key)
            if (q := self.queue.get(n.session_id)) and q.key == n.key:
                del self.queue[n.session_id]
        if interrupted and items:
            self.spoken_at.append(now)
            if not any(n.urgent for n in items):
                self.routine_at.append(now)

    def drop(self, session_id: str) -> News | None:
        """Forget what's queued for a session, e.g. because the human just heard its details."""
        n = self.queue.pop(session_id, None)
        if n:
            self.told.add(n.key)
        return n

    def held(self) -> list[News]:
        return sorted(self.queue.values(), key=lambda n: (not n.urgent, n.at))


BRIEF_ORDER = (
    "In three or four short sentences, in this order: which session and what it was asked, what it tried, what it "
    "needs now and what is at stake, then your recommendation and how sure you are. Use the thread below; leave out "
    "what it doesn't say, and never read code aloud."
)


def news_instructions(items: list[News], focus_title: str = "") -> str:
    """What the voice model is asked to say when it breaks in."""
    if focus_title:
        lines = "\n".join(f"- {n.summary}" for n in items)
        return (
            f"News about {focus_title}, the session you are discussing. Work it into the discussion in a sentence or "
            f"two, saying what it changes for what you were just talking about, then carry on.\n{lines}"
        )
    if len(items) > 1 and items[0].urgent:
        rest = "\n\n".join(f"- {n.summary}\n{n.thread}".rstrip() for n in items[1:])
        return (
            f"Break in: {len(items)} background sessions need the human. Say how many, then brief only the first: "
            f"{BRIEF_ORDER} Ask one question about it. Brief the others the same way, one at a time, only after they "
            "have answered or set the first aside. Don't call it an update.\n"
            f"First: {items[0].summary}\n{items[0].thread}\n\nThe others:\n{rest}"
        )
    if len(items) == 1 and items[0].urgent:
        n = items[0]
        return (
            f"Break in with news from a background session that needs the human. {BRIEF_ORDER} Then one question "
            "about it, and stop. Don't call it an update, and if they haven't answered your last question, give the "
            "news without asking anything new.\n"
            f"What happened: {n.summary}\n{n.thread}"
        )
    if len(items) == 1:
        n = items[0]
        return (
            "Break in briefly with news from a background session. Say it in one or two short sentences: which "
            "session, what it was asked in a few words, and what it handed back. No question unless a decision is "
            "obviously needed, then stop. Don't call it an update.\n"
            f"What happened: {n.summary}\n{n.thread}"
        )
    lines = "\n".join(f"- {n.summary}" for n in items)
    return (
        f"Break in briefly: {len(items)} background sessions have news, none of it urgent. Say it in one or two "
        "sentences in all: name each by its short title and what it handed back (for example \"The auth session and "
        "the flaky test are both done; both are on your screen.\"). No details, no question, then stop; they can ask.\n"
        f"{lines}"
    )
