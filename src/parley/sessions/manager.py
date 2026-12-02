"""One registry for every session Parley can see, whatever the source.

The manager owns the truth the voice agent reports from. A status only changes
when a source says so (a transcript line, an SDK message, a Slack reply). When
it changes, triage runs once and the result is broadcast to every browser and
to the voice agent, which decides when to say it.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections import deque
from typing import Any

from ..artifacts import diff_artifact, file_artifact, message_artifact, transcript_artifact
from ..config import Settings
from ..jev.client import JevClient
from ..jev.decisions import triage
from ..media import Attachment, MediaError, MediaStore, content_for
from ..pulls import pr_artifact
from ..screen import ScreenShare, screen_server
from ..server.hub import Hub
from . import claude_code
from .demo import DEMO_DIFFS, DemoSource, seed_sessions
from .models import Artifact, Decision, Recap, Session, SessionEvent, Status, now_ms

log = logging.getLogger("parley.sessions")

SETTLED = {Status.IDLE, Status.DONE, Status.WAITING, Status.ERROR, Status.STALLED}
ORDER = {
    Status.WAITING: 0,
    Status.ERROR: 1,
    Status.STALLED: 2,
    Status.WORKING: 3,
    Status.DONE: 4,
    Status.IDLE: 5,
}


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
        self.media = MediaStore(settings.media_dir)
        self.screen = ScreenShare()
        self.demo: DemoSource | None = None
        self.viktor = None
        self._tasks: list[asyncio.Task] = []
        self._baselined = False

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        await asyncio.to_thread(self.media.sweep)
        self._tasks.append(asyncio.create_task(self._watch_screen()))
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
        for t in self._tasks:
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
            "screen": self.screen.public(),
            "recaps": [r.model_dump(mode="json") for r in list(self.recaps)[-5:]],
        }

    # ------------------------------------------------------------ writes
    async def send(
        self, sid: str, text: str, by: str, attachments: list[Attachment] | None = None
    ) -> Session:
        s = self._require(sid)
        files = attachments or []
        data = {"attachments": [a.public() for a in files]} if files else {}
        if files and s.source == "viktor":
            raise MediaError("Files can only be sent to Claude Code sessions.")
        if s.source == "demo" and self.demo:
            asyncio.create_task(self.demo.send(s.id, text, by, data))
        elif s.source == "viktor" and self.viktor:
            await self.viktor.send(s.id, text, by)
            await self._emit(SessionEvent(session_id=s.id, kind="user", text=text, by=by))
            await self._update(s.id, {"status": Status.WORKING, "status_reason": "waiting for Viktor"})
        elif s.source == "claude-code":
            run = self.runs.get(s.id)
            content = content_for(text, files, self._screen_note(s.id))
            if run is None:
                run = await self._resume(s)
                await run.start(text, content)
                await self._emit(SessionEvent(session_id=s.id, kind="user", text=text, by=by, data=data))
            else:
                await run.send(text, by=by, content=content, data=data)
        return self.sessions[s.id]

    async def start_session(
        self,
        cwd: str,
        prompt: str,
        by: str,
        title: str | None = None,
        attachments: list[Attachment] | None = None,
        branch: str = "",
    ) -> Session:
        files = attachments or []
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
        await self._publish_session(s)
        data = {"attachments": [a.public() for a in files]} if files else {}
        await self._emit(SessionEvent(session_id=sid, kind="user", text=prompt, by=by, data=data))
        run = claude_code.ManagedRun(
            sid,
            cwd,
            self.settings.permission_mode,
            self._emit,
            self._update,
            screen_server=self._screen_server(sid),
        )
        self.runs[sid] = run
        asyncio.create_task(self._start_run(run, prompt, content_for(prompt, files)))
        return s

    async def note(self, sid: str, text: str) -> None:
        await self._emit(SessionEvent(session_id=sid, kind="note", text=text))

    async def _start_run(
        self, run: claude_code.ManagedRun, prompt: str, content: claude_code.Content
    ) -> None:
        try:
            await run.start(prompt, content)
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
            screen_server=self._screen_server(s.id),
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
            return True
        if run := self.runs.get(s.id):
            await run.interrupt()
            return True
        return False

    async def resolve_approval(self, sid: str, approval_id: str, allow: bool, by: str) -> bool:
        s = self._require(sid)
        ok = False
        if s.source == "demo" and self.demo:
            ok = await self.demo.resolve(s.id, approval_id, allow)
        elif run := self.runs.get(s.id):
            ok = run.resolve(approval_id, allow, "" if allow else f"Denied by {by} from Parley.")
        if ok:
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
        art.shown_by = by
        self.artifacts.append(art)
        await self.hub.publish("artifact.show", art.model_dump(mode="json"))
        return art

    async def add_recap(self, room: str, text: str) -> Recap:
        r = Recap(room=room, text=text)
        self.recaps.append(r)
        await self.hub.publish("recap", r.model_dump(mode="json"))
        return r

    async def record_decision(self, d: Decision) -> None:
        self.decisions.append(d)
        await self.hub.publish("decision", d.model_dump(mode="json"))

    # ------------------------------------------------------------ screen
    async def share_screen(self, share_id: str, session_ids: list[str], by: str) -> dict[str, Any]:
        sids = []
        for sid in session_ids:
            s = self._require(sid)
            if s.source == "viktor":
                raise MediaError("The screen can only be shared with Claude Code sessions.")
            sids.append(s.id)
        added = set(sids) - self.screen.sessions
        self.screen.start(share_id, sids, by)
        for sid in added:
            await self._emit(SessionEvent(session_id=sid, kind="note", text=f"{by} shared their screen."))
        await self.hub.publish("screen", self.screen.public())
        return self.screen.public()

    async def stop_screen(self) -> None:
        told = set(self.screen.sessions)
        self.screen.stop()
        for sid in told:
            await self._emit(SessionEvent(session_id=sid, kind="note", text="Screen sharing stopped."))
        await self.hub.publish("screen", self.screen.public())

    async def screen_attachment(self) -> Attachment:
        frame = self.screen.latest()
        if not frame:
            raise MediaError("Nobody is sharing their screen. Share it from Parley first.")

        async def chunks():
            yield frame

        return await self.media.save("screen.jpg", chunks())

    async def _watch_screen(self) -> None:
        """A closed tab can't say it stopped sharing; its frames just stop coming."""
        while True:
            await asyncio.sleep(3)
            if self.screen.stale:
                await self.stop_screen()

    def _screen_note(self, sid: str) -> str:
        if not self.screen.shared_with(sid):
            return ""
        return "The human is sharing their screen. Look with the view_screen tool (MCP server parley) when it helps."

    def _screen_server(self, sid: str) -> Any:
        async def looked() -> None:
            await self._emit(SessionEvent(session_id=sid, kind="note", text="Looked at the shared screen."))

        return screen_server(self.screen, sid, looked)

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
        before = s.status
        for k, v in fields.items():
            if hasattr(s, k):
                setattr(s, k, v)
        s.last_activity = now_ms()
        await self._publish_session(s)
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
            await self.hub.publish(
                "announcement",
                {
                    "session_id": s.id,
                    "session": s.spoken_label(),
                    "category": t.category,
                    "urgency": round(t.urgency, 2),
                    "verified": t.verified,
                    "summary": _announcement(s, t.category, t.verified),
                },
            )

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
            await self._on_transition(cur, before)


def _announcement(s: Session, category: str, verified: bool | None) -> str:
    last = s.last_assistant.strip().replace("\n", " ")
    first_sentence = last.split(". ")[0][:220] if last else ""
    if category == "approval" and s.pending_approval:
        ap = s.pending_approval
        return f"{s.spoken_label()} needs your approval to run {ap.tool} ⟦code: {ap.summary.partition(': ')[2] or ap.summary}⟧."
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
        return f"{s.spoken_label()} finished: {first_sentence}. {proof}".strip()
    return f"{s.spoken_label()}: {first_sentence}"
