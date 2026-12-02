"""One registry for every session Parley can see, whatever the source.

The manager owns the truth the voice agent reports from. A status only changes
when a source says so (a transcript line, an SDK message, a Slack reply). When
it changes, triage runs once and the result is broadcast to every browser and
to the voice agent, which decides when to say it.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import delivery
from ..artifacts import diff_artifact, file_artifact, message_artifact, transcript_artifact
from ..config import HOME_DIR, Settings
from ..jev.client import JevClient
from ..jev.decisions import triage
from ..memory import Memory
from ..pulls import pr_artifact
from ..server.hub import Hub
from . import claude_code
from .demo import DEMO_DIFFS, DemoSource, seed_sessions
from .models import Artifact, Decision, Delivery, Recap, Session, SessionEvent, Status, now_ms
from .thread import brief, deep_context

log = logging.getLogger("parley.sessions")

SETTLED = {Status.IDLE, Status.DONE, Status.WAITING, Status.ERROR, Status.STALLED}
# How long a state read off a transcript must hold before Parley calls it news. A session in a terminal is only
# seen through its transcript file, and a quiet file looks the same whether the turn ended or a long command is
# still running. Facts from sessions Parley drives (an SDK result, an approval request) are news at once.
SETTLE_S = {Status.IDLE: 15.0, Status.DONE: 15.0, Status.WAITING: 60.0, Status.ERROR: 0.0, Status.STALLED: 0.0}

ORDER = {
    Status.WAITING: 0,
    Status.ERROR: 1,
    Status.STALLED: 2,
    Status.WORKING: 3,
    Status.DONE: 4,
    Status.IDLE: 5,
}


@dataclass
class _Settling:
    status: Status
    since: float
    before: Status  # what it was doing before it went quiet


def _fp(text: str) -> str:
    return hashlib.sha1(" ".join(text.split()).encode()).hexdigest()[:8]


def news_family(s: Session, category: str) -> str:
    """What a piece of news is about, so the same thing is only announced once per request.

    A turn's outcome ("finished", or a deliverable) is one piece of news, however it arrives. A question, a blocker
    or an approval is new news when its text differs.
    """
    if category in ("finished", "delivered"):
        return "outcome"
    if category == "approval":
        ap = s.pending_approval
        return f"approval:{ap.id if ap else _fp(s.status_reason)}"
    if category == "question":
        return f"question:{_fp(s.last_assistant[-300:])}"
    return f"{category}:{_fp(s.status_reason + s.last_assistant[-200:])}"


class SessionManager:
    def __init__(self, settings: Settings, hub: Hub, jev: JevClient):
        self.settings = settings
        self.hub = hub
        self.jev = jev
        self.sessions: dict[str, Session] = {}
        self.events: dict[str, deque[SessionEvent]] = {}
        self.runs: dict[str, claude_code.ManagedRun] = {}
        self.claude_alias: dict[str, str] = {}  # claude session id -> parley id
        self.decisions: deque[Decision] = deque(maxlen=200)
        self.artifacts: deque[Artifact] = deque(maxlen=50)
        self.recaps: deque[Recap] = deque(maxlen=20)
        self.demo: DemoSource | None = None
        self.viktor = None
        self._tasks: list[asyncio.Task] = []
        self._clocks: dict[str, asyncio.Task] = {}  # session id -> its request's delivery clock
        self._baselined = False
        self.clock = time.time
        self._settling: dict[str, _Settling] = {}  # transcript sessions that just went quiet
        self._requests: dict[str, int] = {}  # session id -> how many requests it has had (numbers the news)
        self._told: dict[str, set[str]] = {}  # session id -> news families announced for its current request
        self.memory = Memory(None)  # on disk once started for real (see start); tests and demos keep it in memory

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        if not self.settings.demo:
            self.memory = Memory(HOME_DIR / "memory.json")
        if self.settings.demo:
            self.demo = DemoSource(self._emit, self._update)
            for s in seed_sessions():
                self.sessions[s.id] = s
                self.events[s.id] = deque(maxlen=300)
            self._tasks.append(asyncio.create_task(self.demo.run()))
        else:
            self._tasks.append(asyncio.create_task(self._poll_claude()))
        if self.settings.has_viktor:
            from .viktor_slack import ViktorSlackSource

            self.viktor = ViktorSlackSource(
                self.settings.slack_bot_token, self.settings.viktor_user_id, self.settings.slack_channel
            )
            self._tasks.append(asyncio.create_task(self._poll_viktor()))
        self._baselined = self.settings.demo

    async def stop(self) -> None:
        for t in [*self._tasks, *self._clocks.values()]:
            t.cancel()
        for run in self.runs.values():
            await run.close()

    # ------------------------------------------------------------ reads
    def list(self) -> list[Session]:
        return sorted(
            self.sessions.values(), key=lambda s: (ORDER.get(s.status, 9), -s.attention, -s.last_activity)
        )

    def get(self, sid: str) -> Session | None:
        return self.sessions.get(sid) or self.sessions.get(self.claude_alias.get(sid, ""))

    def find(self, ref: str) -> Session | None:
        """Resolve a spoken reference: an id, a title fragment, or a repo name."""
        if s := self.get(ref):
            return s
        ref_l = ref.lower().strip()
        candidates = [
            s
            for s in self.list()
            if ref_l in s.title.lower() or ref_l == s.repo.lower() or ref_l in s.branch.lower()
        ]
        return candidates[0] if candidates else None

    def recent_events(self, sid: str, n: int = 40) -> list[SessionEvent]:
        return list(self.events.get(sid, []))[-n:]

    def snapshot(self) -> dict[str, Any]:
        return {
            "sessions": [s.model_dump(mode="json") for s in self.list()],
            "decisions": [d.model_dump(mode="json") for d in list(self.decisions)[-40:]],
            "artifacts": [a.model_dump(mode="json") for a in list(self.artifacts)[-5:]],
            "recaps": [r.model_dump(mode="json") for r in list(self.recaps)[-5:]],
        }

    def brief(self, s: Session) -> str:
        """The session's thread in a few lines, with what the human already heard and decided about it."""
        return brief(s, self.recent_events(s.id, 300), self.memory.line(s.id))

    async def context(self, sid: str, part: str = "thread", path: str = "") -> str:
        """A session's real context for the voice model: its thread, or a closer look at one part of it."""
        s = self._require(sid)
        events = self.recent_events(s.id, 300)
        if part == "thread":
            return deep_context(s, events, await self._diff_text(s))
        if part == "diff":
            return (await self._diff_text(s))[:20_000] or "(No uncommitted changes.)"
        if part == "transcript":
            lines = [f"{e.kind}{f' ({e.by})' if e.by else ''}: {' '.join(e.text.split())[:600]}" for e in events]
            return "\n".join(lines)[-15_000:] or "(Nothing in its transcript yet.)"
        if part == "file" and path:
            return file_artifact(s, path).content[:15_000]
        raise ValueError("part must be thread, diff, transcript, or file with a path")

    async def _diff_text(self, s: Session) -> str:
        if s.source == "demo":
            return DEMO_DIFFS.get(s.id, "")
        if s.source != "claude-code" or not s.cwd:
            return ""
        content = (await diff_artifact(s)).content
        return "" if content.startswith("(") else content

    # ------------------------------------------------------------ writes
    async def send(self, sid: str, text: str, by: str) -> Session:
        s = self._require(sid)
        self.memory.decided(s.id, f"sent it: {text}", by)
        if s.source == "demo" and self.demo:
            asyncio.create_task(self.demo.send(s.id, text, by))
        elif s.source == "viktor" and self.viktor:
            await self.viktor.send(s.id, text, by)
            await self._emit(SessionEvent(session_id=s.id, kind="user", text=text, by=by))
            await self._update(s.id, {"status": Status.WORKING, "status_reason": "waiting for Viktor"})
        elif s.source == "claude-code":
            run = self.runs.get(s.id)
            if run is None:
                run = await self._resume(s)
                await self._arm(s.id)
                await run.start(text)
                await self._emit(SessionEvent(session_id=s.id, kind="user", text=text, by=by))
            else:
                await self._arm(s.id)
                await run.send(text, by=by)
        return self.sessions[s.id]

    async def start_session(
        self, cwd: str, prompt: str, by: str, title: str | None = None, branch: str = ""
    ) -> Session:
        cwd = os.path.expanduser(cwd)
        if not os.path.isdir(cwd):
            raise ValueError(f"{cwd} is not a directory")
        sid = claude_code.new_managed_id()
        s = Session(
            id=sid,
            source="claude-code",
            title=title or prompt[:70],
            cwd=cwd,
            repo=os.path.basename(cwd.rstrip("/")),
            branch=branch,
            status=Status.WORKING,
            status_reason="starting",
            last_user=prompt,
            managed=True,
        )
        self.sessions[sid] = s
        self.events[sid] = deque(maxlen=300)
        self.memory.decided(sid, f"started it: {prompt}", by)
        await self._publish_session(s)
        await self._emit(SessionEvent(session_id=sid, kind="user", text=prompt, by=by))
        run = claude_code.ManagedRun(
            sid, cwd, self.settings.permission_mode, self._emit, self._update, **self._delivery_kit(sid)
        )
        self.runs[sid] = run
        await self._arm(sid)
        asyncio.create_task(self._start_run(run, prompt))
        return s

    async def note(self, sid: str, text: str) -> None:
        await self._emit(SessionEvent(session_id=sid, kind="note", text=text))

    async def _start_run(self, run: claude_code.ManagedRun, prompt: str) -> None:
        try:
            await run.start(prompt)
        except Exception as e:  # noqa: BLE001 - e.g. Claude Code not installed or not logged in
            log.exception("could not start Claude Code")
            await self._update(
                run.parley_id,
                {"status": Status.ERROR, "status_reason": f"could not start Claude Code: {e}"[:200]},
            )
            await self._emit(SessionEvent(session_id=run.parley_id, kind="error", text=str(e)[:600]))

    async def _resume(self, s: Session) -> claude_code.ManagedRun:
        run = claude_code.ManagedRun(
            s.id,
            s.cwd,
            self.settings.permission_mode,
            self._emit,
            self._update,
            resume=s.id,
            **self._delivery_kit(s.id),
        )
        self.runs[s.id] = run
        self.claude_alias[s.id] = s.id
        s.managed = True
        await self._emit(
            SessionEvent(
                session_id=s.id,
                kind="note",
                text="Parley resumed this session. If it is also open in a terminal, close it there first.",
            )
        )
        return run

    async def stop_session(self, sid: str) -> bool:
        """Interrupt a session. False when Parley doesn't drive it (e.g. it runs in a terminal)."""
        s = self._require(sid)
        if s.source == "demo" and self.demo:
            await self.demo.interrupt(s.id)
        elif run := self.runs.get(s.id):
            await run.interrupt()
        else:
            return False
        self.memory.decided(s.id, "stopped it")
        return True

    async def resolve_approval(self, sid: str, approval_id: str, allow: bool, by: str) -> bool:
        s = self._require(sid)
        ok = False
        asked = s.pending_approval.summary if s.pending_approval and s.pending_approval.id == approval_id else ""
        if s.source == "demo" and self.demo:
            ok = await self.demo.resolve(s.id, approval_id, allow)
        elif run := self.runs.get(s.id):
            ok = run.resolve(approval_id, allow, "" if allow else f"Denied by {by} from Parley.")
        if ok:
            self.memory.decided(s.id, f"{'approved' if allow else 'denied'} {asked or 'its request'}", by)
            await self._emit(
                SessionEvent(
                    session_id=s.id, kind="note", text=f"{'Approved' if allow else 'Denied'} by {by}."
                )
            )
        return ok

    async def show(
        self, kind: str, sid: str | None, by: str, path: str | None = None, number: int | None = None
    ) -> Artifact:
        s = self._require(sid) if sid else None
        if kind == "diff" and s and s.source == "demo":
            art = Artifact(
                kind="diff",
                title=f"Changes in {s.repo}",
                session_id=s.id,
                content=DEMO_DIFFS.get(s.id, ""),
                language="diff",
            )
        elif kind == "diff" and s:
            art = await diff_artifact(s)
        elif kind == "file" and s and path:
            art = file_artifact(s, path)
        elif kind == "pr" and s:
            art = await pr_artifact(s, number)
        elif kind == "transcript" and s:
            art = transcript_artifact(s, self.recent_events(s.id))
        elif s:
            art = message_artifact(s)
        else:
            raise ValueError("nothing to show")
        return await self._put_on_screen(art, by)

    async def _put_on_screen(self, art: Artifact, by: str) -> Artifact:
        art.shown_by = by
        self.artifacts.append(art)
        await self.hub.publish("artifact.show", art.model_dump(mode="json"))
        return art

    # ------------------------------------------------------------ delivery
    def _delivery_kit(self, sid: str) -> dict[str, Any]:
        """What every session Parley drives gets: the contract, and the tool to deliver with."""

        async def on_deliver(args: dict[str, Any]) -> str:
            return await self.deliver(sid, args)

        return {
            "tools": [delivery.deliver_tool(on_deliver)],
            "brief": delivery.brief(self.settings.deliver_deadline_s),
        }

    def _owes(self, s: Session) -> bool:
        return s.deliver_by is not None and s.delivered is None

    async def _arm(self, sid: str) -> None:
        """A new request: its deliverable is due in a few minutes, whatever came before."""
        if old := self._clocks.pop(sid, None):
            old.cancel()
        s = self.sessions[sid]
        self._new_request(sid)
        s.delivered = None
        s.deliver_by = now_ms() + self.settings.deliver_deadline_s * 1000
        await self._publish_session(s)
        self._clocks[sid] = asyncio.create_task(self._clock(sid))

    async def _clock(self, sid: str) -> None:
        cfg = self.settings
        try:
            await asyncio.sleep(min(cfg.deliver_nudge_s, cfg.deliver_deadline_s))
            s = self.sessions.get(sid)
            run = self.runs.get(sid)
            if s and self._owes(s) and run and run.busy:
                await run.send(delivery.nudge(cfg.deliver_deadline_s, cfg.deliver_nudge_s), by="parley")
            await asyncio.sleep(max(0, cfg.deliver_deadline_s - cfg.deliver_nudge_s))
            s = self.sessions.get(sid)
            if s and self._owes(s):
                await self._settle(sid, "ran out of time without delivering", keep_clock=True)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a broken clock must not take the session with it
            log.exception("delivery clock failed for %s", sid)

    async def deliver(self, sid: str, args: dict[str, Any]) -> str:
        """The session's own deliverable: show it to everyone and mark the request delivered."""
        s = self._require(sid)
        kind = args.get("kind")
        summary = " ".join(str(args.get("summary") or "").split())[:400]
        if kind == "pr":
            if not args.get("number"):
                raise ValueError("kind 'pr' needs the pull request number")
            art = await pr_artifact(s, int(args["number"]))
            if art.pr is None:  # pr_artifact says in the content what went wrong
                raise ValueError(f"Parley could not load that pull request {art.content[:300]}")
        elif kind == "file":
            path = str(args.get("path") or "")
            root = Path(os.path.expanduser(s.cwd)).resolve()
            target = (root / path).resolve()
            if not path or root not in target.parents or not target.is_file():
                raise ValueError(f"no file at {path!r} in the session's working directory")
            art = file_artifact(s, path)
        else:
            raise ValueError("kind must be 'pr' or 'file'")
        art = await self._put_on_screen(art, s.title)
        await self._delivered(s, Delivery(kind=kind, title=art.title, summary=summary, artifact_id=art.id))
        return "Delivered: it is on the human's screen now. Finish with a one-line wrap-up."

    async def _settle(self, sid: str, why: str, keep_clock: bool = False) -> None:
        """No deliverable came. Show what the session did instead, so there is always something to review."""
        s = self.sessions.get(sid)
        if not s or not self._owes(s):
            return
        art = await self.show("diff", sid, "Parley")
        if not art.content.strip() or art.content.startswith("("):
            art = await self.show("message", sid, "Parley")
            kind = "message"
        else:
            kind = "changes"
        await self._delivered(
            s, Delivery(kind=kind, title=art.title, summary=why, artifact_id=art.id, by_parley=True), keep_clock
        )

    async def _delivered(self, s: Session, d: Delivery, keep_clock: bool = False) -> None:
        if not keep_clock and (clock := self._clocks.pop(s.id, None)) and clock is not asyncio.current_task():
            clock.cancel()
        s.delivered = d
        await self._publish_session(s)
        text = (
            f"Parley put its {'changes' if d.kind == 'changes' else 'last reply'} on screen: the session {d.summary}."
            if d.by_parley
            else f"Delivered {'pull request' if d.kind == 'pr' else 'a file'}: {d.title}. {d.summary}".strip()
        )
        await self._emit(SessionEvent(session_id=s.id, kind="note", text=text, data={"delivery": d.model_dump()}))
        await self._announce(s, "delivered", 0.6, s.verified, _delivery_news(s, d))

    async def add_recap(self, room: str, text: str) -> Recap:
        r = Recap(room=room, text=text)
        self.recaps.append(r)
        await self.hub.publish("recap", r.model_dump(mode="json"))
        return r

    async def record_decision(self, d: Decision) -> None:
        self.decisions.append(d)
        await self.hub.publish("decision", d.model_dump(mode="json"))

    # ------------------------------------------------------------ internals
    def _require(self, sid: str | None) -> Session:
        s = self.get(sid or "")
        if not s:
            raise KeyError(f"unknown session {sid}")
        return s

    async def _emit(self, ev: SessionEvent) -> None:
        sid = self.claude_alias.get(ev.session_id, ev.session_id)
        ev.session_id = sid
        self.events.setdefault(sid, deque(maxlen=300)).append(ev)
        await self.hub.publish("session.event", ev.model_dump(mode="json"))

    async def _update(self, sid: str, fields: dict[str, Any]) -> None:
        sid = self.claude_alias.get(sid, sid)
        s = self.sessions.get(sid)
        if not s:
            return
        if "claude_session_id" in fields:
            self.claude_alias[fields.pop("claude_session_id")] = sid
        if fields.get("last_user") and fields["last_user"] != s.last_user and sid not in self._clocks:
            self._new_request(sid)  # a demo or Viktor session got a new request (Parley's own are armed)
        before = s.status
        for k, v in fields.items():
            if hasattr(s, k):
                setattr(s, k, v)
        s.last_activity = now_ms()
        await self._publish_session(s)
        if s.status != before and s.status in (Status.DONE, Status.ERROR) and self._owes(s):
            # The session handed back without delivering. What it did is still worth a look.
            await self._settle(s.id, "ended its turn without delivering")
        if s.status != before or fields.get("pending_approval"):
            await self._on_transition(s, before)

    async def _publish_session(self, s: Session) -> None:
        await self.hub.publish("session.updated", s.model_dump(mode="json"))

    async def _on_transition(self, s: Session, before: Status) -> None:
        if s.status not in SETTLED:
            s.attention = 0.0
            return
        if s.status == Status.IDLE and before == Status.IDLE:
            return
        t = await triage(self.jev, s, self.recent_events(s.id))
        s.attention = max(t.needs_human, t.urgency)
        if t.verified is not None:
            s.verified = t.verified
        await self.record_decision(t.decision)
        await self._publish_session(s)
        if t.announce:
            await self._announce(s, t.category, t.urgency, t.verified, _announcement(s, t.category, t.verified))

    # ------------------------------------------------------------ news
    def _new_request(self, sid: str) -> None:
        """The session was asked something new: what it does next is news again."""
        self._requests[sid] = self._requests.get(sid, 0) + 1
        self._told.pop(sid, None)

    async def _announce(
        self, s: Session, category: str, urgency: float, verified: bool | None, summary: str
    ) -> bool:
        """Tell the voice agent, once. A turn that ends and also delivers is one piece of news, not two; a session
        that settles, wakes and settles again on the same request has nothing new to say."""
        family = news_family(s, category)
        told = self._told.setdefault(s.id, set())
        if family in told:
            log.info("not announcing %s for %s: already told for this request", category, s.id)
            return False
        told.add(family)
        request = self._requests.get(s.id, 0)
        await self.hub.publish(
            "announcement",
            {
                # The request's text is in the key, so a key still means the same news after a server restart.
                "key": f"{s.id}:{request}:{_fp(s.last_user)}:{family}",
                "session_id": s.id,
                "session": s.spoken_label(),
                "category": category,
                "urgency": round(urgency, 2),
                "verified": verified,
                "summary": summary,
                "thread": self.brief(s),
            },
        )
        return True

    async def tick(self) -> None:
        """Triage the transcript sessions whose quiet has lasted long enough to be real."""
        now = self.clock()
        for sid, st in list(self._settling.items()):
            s = self.sessions.get(sid)
            if s is None or s.status != st.status:
                self._settling.pop(sid, None)
            elif now - st.since >= SETTLE_S.get(st.status, 0.0):
                self._settling.pop(sid, None)
                await self._on_transition(s, st.before)

    async def _poll_claude(self) -> None:
        while True:
            try:
                skip = set(self.claude_alias) | {sid for sid in self.runs}
                found = await asyncio.to_thread(
                    claude_code.discover,
                    self.settings.claude_projects_dir,
                    self.settings.discover_limit,
                    skip,
                )
                for s, evs in found:
                    await self._ingest(s, evs)
                await self.tick()
                self._baselined = True
            except Exception:  # noqa: BLE001 - discovery must keep going
                log.exception("claude discovery failed")
            await asyncio.sleep(2.0)

    async def _poll_viktor(self) -> None:
        while True:
            if self.viktor:
                for s, evs in await self.viktor.discover():
                    await self._ingest(s, evs)
            await asyncio.sleep(6.0)

    async def _ingest(self, fresh: Session, evs: list[SessionEvent]) -> None:
        cur = self.sessions.get(fresh.id)
        if cur is None:
            self.sessions[fresh.id] = fresh
            self.events[fresh.id] = deque(evs, maxlen=300)
            await self._publish_session(fresh)
            return
        known = {(e.kind, e.text[:200]) for e in self.events[fresh.id]}
        for e in evs:
            if (e.kind, e.text[:200]) not in known:
                await self._emit(e)
        changed = any(
            getattr(cur, k) != getattr(fresh, k)
            for k in ("status", "status_reason", "last_assistant", "title", "last_tool", "cost_usd")
        )
        if not changed:
            return
        before = cur.status
        if fresh.last_user != cur.last_user or fresh.turns > cur.turns:
            self._new_request(cur.id)
        for k in (
            "title",
            "status",
            "status_reason",
            "last_activity",
            "last_assistant",
            "last_user",
            "last_tool",
            "branch",
            "cost_usd",
            "turns",
        ):
            setattr(cur, k, getattr(fresh, k))
        if cur.status == Status.WORKING:
            cur.verified = None
        await self._publish_session(cur)
        if self._baselined and cur.status != before:
            if cur.status in SETTLED and cur.source == "claude-code":
                # Wait for the quiet to hold before triaging it; keep what it was doing before it first went quiet.
                prior = self._settling.get(cur.id)
                self._settling[cur.id] = _Settling(cur.status, self.clock(), prior.before if prior else before)
                await self.tick()
            else:
                self._settling.pop(cur.id, None)
                await self._on_transition(cur, before)


def _announcement(s: Session, category: str, verified: bool | None) -> str:
    last = s.last_assistant.strip().replace("\n", " ")
    first_sentence = last.split(". ")[0][:220] if last else ""
    if category == "approval" and s.pending_approval:
        ap = s.pending_approval
        return f"{s.spoken_label()} needs your approval to run {ap.tool} ⟦code: {ap.summary.partition(': ')[2] or ap.summary}⟧."
    if category == "approval":  # a terminal session's tool call that hasn't come back
        tool = s.status_reason.removeprefix("waiting on ")
        return f"{s.spoken_label()} has been stuck on one tool call for over a minute ⟦code: {tool}⟧. It may be waiting for a yes in its terminal, or the command is just slow."
    if category == "question":
        return f"{s.spoken_label()} has a question: {last[-300:]}"
    if category == "blocked":
        return f"{s.spoken_label()} is blocked: {first_sentence or s.status_reason}"
    if category == "finished":
        proof = {
            True: "Verified: the transcript shows the checks passing.",
            False: "It says it's done, but I see no evidence it ran tests or checked its work.",
            None: "",
        }[verified]
        shown = " Its deliverable is on your screen." if s.delivered else ""
        return f"{s.spoken_label()} finished: {first_sentence}. {proof}{shown}".strip()
    return f"{s.spoken_label()}: {first_sentence}"


def _delivery_news(s: Session, d: Delivery) -> str:
    if d.by_parley:
        what = "its changes so far" if d.kind == "changes" else "its last reply"
        return f"{s.spoken_label()} {d.summary}. I put {what} on your screen to review."
    what = "a pull request" if d.kind == "pr" else "a file"
    return f"{s.spoken_label()} delivered {what}, now on your screen: {d.summary or d.title}"
