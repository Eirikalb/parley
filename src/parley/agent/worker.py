"""The voice agent: a LiveKit Agents worker with Gemini Live as its voice and brain.

It joins the call room, listens to whoever has the floor, calls tools on the
Parley server, and delivers background updates when Jev says it's a good moment.
Run it with `parley agent` (or let `parley up` start it).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from urllib.parse import urlencode

import httpx
from google.genai import types as genai_types
from livekit import rtc
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    RunContext,
    cli,
    function_tool,
    room_io,
)
from livekit.plugins import google

from ..config import load_settings
from ..jev.client import JevClient
from ..jev.decisions import ConversationSnapshot, should_interrupt
from .calllog import CallLog
from .news import Moment, News, NewsDesk, news_instructions
from .prompt import instructions

log = logging.getLogger("parley.agent")


# ------------------------------------------------------------------ server API
class ParleyAPI:
    def __init__(self, base: str):
        self.base = base
        self.http = httpx.AsyncClient(base_url=base, timeout=20)

    async def get(self, path: str):
        r = await self.http.get(path)
        r.raise_for_status()
        return r.json()

    async def post(self, path: str, body: dict, timeout: float = 20):
        r = await self.http.post(path, json=body, timeout=timeout)
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
            except ValueError:
                detail = r.text
            raise RuntimeError(str(detail))
        return r.json()


# ------------------------------------------------------------------ conversation state
@dataclass
class Convo:
    user_speaking: bool = False
    agent_state: str = "initializing"
    last_user_at: float = field(default_factory=time.time)
    last_user_text: str = ""
    topic: str = "getting started"
    floor_name: str = "you"
    quiet: bool = False
    actions: list[str] = field(default_factory=list)
    mode: str = "desk"  # "desk": many sessions, brief; "deep": one session, a technical discussion
    focus_id: str = ""
    focus_title: str = ""

    def snapshot(self) -> ConversationSnapshot:
        return ConversationSnapshot(
            user_speaking=self.user_speaking,
            agent_speaking=self.agent_state == "speaking",
            seconds_since_user_spoke=time.time() - self.last_user_at,
            last_user_utterance=self.last_user_text,
            topic=self.topic,
        )


_TOOL_VERB = {
    "Bash": "running a shell command",
    "Edit": "editing a file",
    "MultiEdit": "editing a file",
    "Write": "writing a file",
    "Read": "reading code",
    "Grep": "searching the code",
    "Glob": "looking through files",
    "WebFetch": "reading a web page",
    "WebSearch": "searching the web",
}


def code(text: str) -> str:
    """Mark text the model must understand but never read aloud (see the prompt)."""
    return f"⟦code: {text}⟧" if text else ""


def speakable_reason(reason: str) -> str:
    """'Bash: pnpm test' -> 'running a shell command ⟦code: pnpm test⟧'."""
    tool, sep, rest = reason.partition(": ")
    if sep and tool in _TOOL_VERB:
        return f"{_TOOL_VERB[tool]} {code(rest)}"
    if reason.startswith("needs approval: "):
        return f"needs approval {speakable_reason(reason.removeprefix('needs approval: '))}"
    if reason.startswith("waiting on "):
        return f"waiting on {speakable_reason(reason.removeprefix('waiting on '))}"
    return reason


def _line(s: dict) -> str:
    bits = [f"{s['title']} ({s['repo']})" if s.get("repo") else s["title"], f"status: {s['status']}"]
    if s.get("status_reason"):
        bits.append(speakable_reason(s["status_reason"][:160]))
    if s.get("verified") is True:
        bits.append("verified done")
    elif s.get("verified") is False:
        bits.append("claims done, no evidence it checked")
    if s.get("pending_approval"):
        ap = s["pending_approval"]
        bits.append(
            f"NEEDS APPROVAL to run {ap['tool']} {code(ap['summary'].partition(': ')[2] or ap['summary'])}"
        )
    if d := s.get("delivered"):
        what = {"pr": "a pull request", "file": "a file", "changes": "its changes", "message": "its last reply"}
        who = "Parley showed" if d.get("by_parley") else "delivered"
        bits.append(f"{who} {what.get(d.get('kind'), 'something')}: {d.get('title', '')}")
    elif s.get("deliver_by"):
        left = round((s["deliver_by"] - time.time() * 1000) / 60000)
        bits.append(f"deliverable due in {left} min" if left > 0 else "deliverable overdue")
    bits.append(f"id {s['id']}")
    return " | ".join(bits)


STATUS_WORDS = {
    "waiting": "needs you",
    "error": "blocked",
    "stalled": "stalled",
    "working": "working",
    "done": "done",
    "idle": "idle",
}


def recap_line(s: dict) -> str:
    """A line for humans reading the recap later: no IDs, code shown as code."""
    title = f"**{s['title']}**" + (f" ({s['repo']})" if s.get("repo") else "")
    state = STATUS_WORDS.get(s["status"], s["status"])
    if s.get("pending_approval"):
        ap = s["pending_approval"]
        cmd = ap["summary"].partition(": ")[2] or ap["summary"]
        return f"{title}: needs your approval to run `{cmd}`"
    if s.get("verified") is True:
        state += ", verified"
    elif s.get("verified") is False:
        state += ", unverified"
    detail = (s.get("last_assistant") or "").strip().split("\n")[0][:160]
    return f"{title}: {state}" + (
        f". {detail}" if detail and s["status"] in ("done", "idle", "error") else ""
    )


def needing_human(sessions: list[dict]) -> list[dict]:
    return [s for s in sessions if s["status"] in ("waiting", "error", "stalled") or s.get("attention", 0) >= 0.6]


def agenda(sessions: list[dict], memory: dict[str, str] | None = None) -> str:
    """The desk's view of every session. `memory` maps a session id to what the human already heard and decided."""
    memory = memory or {}
    needs = needing_human(sessions)
    working = [s for s in sessions if s["status"] == "working" and s not in needs]
    rest = [s for s in sessions if s not in needs and s not in working]

    def recall(s: dict) -> str:
        m = memory.get(s["id"], "")
        return f" | {m}".replace("\n", " | ") if m else ""

    out = [f"Needs the human: {len(needs)}."] + [
        f"- {_line(s)}"
        + (f" | asked: {' '.join(s['last_user'].split())[:140]}" if s.get("last_user") else "")
        + recall(s)
        for s in needs
    ]
    out += [f"Working: {len(working)}."] + [f"- {_line(s)}" for s in working[:5]]
    out += [f"Idle or done: {len(rest)}."] + [f"- {_line(s)}" for s in rest[:4]]
    return "\n".join(out)


def roster(sessions: list[dict], focus_id: str, focus_title: str) -> str:
    """What list_sessions shows in deep mode: names to route by, nothing to brief. No statuses, no news, no memory,
    so the voice model has nothing about other sessions to volunteer."""
    others = [s for s in sessions if s["id"] != focus_id]
    lines = "\n".join(
        f"- {s['title']}" + (f" ({s['repo']})" if s.get("repo") else "") + f" | id {s['id']}" for s in others
    )
    return (
        f"You are deep on {focus_title}. These are the other sessions, for routing only: use one only if the human "
        "named it. Don't mention them, their status, or that anything is waiting; that is held until step_back.\n"
        + (lines or "(none)")
    )


def repo_cwd(sessions: list[dict], name: str) -> str | None:
    """Where a repository known by `name` is checked out. A worktree answers to its own name; its repository's
    name means the main checkout, even when only its worktrees have sessions."""
    name = name.lower().strip()
    cwds = [(s.get("repo", "").lower(), s["cwd"]) for s in sessions if s.get("cwd")]
    for repo, cwd in cwds:
        if repo == name:
            return cwd
    for _, cwd in cwds:
        main, sep, _ = cwd.partition("/.claude/worktrees/")
        if sep and main.rsplit("/", 1)[-1].lower() == name:
            return main
    return None


class ParleyAgent(Agent):
    def __init__(
        self, api: ParleyAPI, convo: Convo, stance: str, deliver_s: int = 300, desk: NewsDesk | None = None
    ):
        super().__init__(instructions=instructions(stance, deliver_s))
        self.api = api
        self.convo = convo
        self.desk = desk or NewsDesk()
        self.on_mode: Callable[[], Awaitable[None]] | None = None  # publishes the mode to the room

    async def _session(self, ref: str) -> dict:
        data = await self.api.get(f"/api/sessions/{ref}")
        self.convo.topic = data["session"]["title"]
        return data

    @function_tool()
    async def list_sessions(self, context: RunContext) -> str:
        """List every coding session Parley can see, most urgent first, with its real status."""
        sessions = await self.api.get("/api/sessions")
        if not sessions:
            return "No coding sessions found."
        if self.convo.mode == "deep":
            return roster(sessions, self.convo.focus_id, self.convo.focus_title)
        return agenda(sessions, await self._memory())

    async def _memory(self) -> dict[str, str]:
        try:
            return (await self.api.get("/api/memory")).get("lines", {})
        except Exception:  # noqa: BLE001 - memory is a help, not a requirement
            return {}

    async def _told(self, items: list[News]) -> None:
        """Record that the human heard these, so no later turn or call repeats them as new."""
        for n in items:
            try:
                await self.api.post(f"/api/sessions/{n.session_id}/memory", {"kind": "told", "text": n.summary, "key": n.key})
            except Exception:  # noqa: BLE001
                pass

    @function_tool()
    async def remember(self, context: RunContext, session: str, decision: str) -> str:
        """Record a decision the human made about a session that no other tool records: "leave it till tomorrow",
        "go with option two", "don't merge until CI is green", "drop it". Call it silently, right after they decide.

        Args:
            session: The session's id, or a few words of its title, or its repository name.
            decision: What they decided, in a few plain words.
        """
        try:
            res = await self.api.post(f"/api/sessions/{session}/memory", {"kind": "decided", "text": decision, "by": self.convo.floor_name})
        except Exception as e:  # noqa: BLE001
            return f"Could not record it: {e}"
        self.convo.actions.append(f"Decided about {session}: {decision}")
        self.desk.drop(res.get("session_id", ""))
        return "Recorded. Don't mention it."

    @function_tool()
    async def session_details(self, context: RunContext, session: str) -> str:
        """Get the latest from one session: what it was asked, its last message, its last tool call and any pending approval.

        Args:
            session: The session's id, or a few words of its title, or its repository name.
        """
        try:
            data = await self._session(session)
        except Exception:
            return f"No session matches '{session}'. Call list_sessions to see what exists."
        s = data["session"]
        if n := self.desk.drop(s["id"]):  # whatever was queued about it is covered by this
            await self._told([n])
        now = next((ln[5:] for ln in data.get("brief", "").splitlines() if ln.startswith("Now: ")), "")
        now = re.sub(r" \(since [^)]*\)$", "", now)  # the record keeps its own time
        if now:  # you look a session up to talk about it: remember what state they heard
            try:
                await self.api.post(f"/api/sessions/{s['id']}/memory", {"kind": "told", "text": f"its state: {now}"})
            except Exception:  # noqa: BLE001
                pass
        recent = [f"{e['kind']}: {e['text'][:200]}" for e in data["events"][-6:]]
        return (
            f"{data.get('brief', '')}\n\nDetails:\n{_line(s)}\nBranch: {code(s.get('branch', ''))}\nAsked: {s.get('last_user', '')[:500]}\nLast message: {s.get('last_assistant', '')[-1200:]}\n"
            f"Last tool: {speakable_reason(s.get('last_tool', ''))}\nRecent (for you; never read code or paths aloud):\n"
            + "\n".join(recent)
        )

    @function_tool()
    async def send_to_session(
        self, context: RunContext, session: str, message: str, confirmed: bool = False
    ) -> str:
        """Relay an instruction from the human to a coding session. The instruction is checked first; risky or
        ambiguous ones are held so you can raise the concern. Pass confirmed=true only after the human explicitly
        confirmed a held instruction.

        Args:
            session: The session's id, or a few words of its title, or its repository name.
            message: The instruction, written the way the coding agent should read it. Expand pronouns using context.
            confirmed: True only when the human has explicitly confirmed after you raised a concern.
        """
        try:
            data = await self._session(session)
        except Exception:
            return f"No session matches '{session}'."
        s = data["session"]
        try:
            res = await self.api.post(
                f"/api/sessions/{s['id']}/message",
                {"text": message, "by": self.convo.floor_name, "check": not confirmed},
            )
        except RuntimeError as e:
            return f"Could not send: {e}"
        if not res.get("forwarded"):
            d = res.get("decision", {})
            return (
                f"HELD, not sent. Stance: {res.get('stance')}. Why: {d.get('outcome')} Signals: {json.dumps(d.get('answers', {}))}. "
                "Tell the human your concern in one sentence and ask whether to send it anyway."
            )
        self.convo.actions.append(f"Sent to {s['title']}: {message}")
        return (
            f"Sent to {s['title']}. Confirm in a few words which session got what; don't claim it worked yet."
        )

    @function_tool()
    async def start_session(self, context: RunContext, repository: str, task: str) -> str:
        """Start a new Claude Code session on a task.

        Args:
            repository: A repository name Parley already knows (from an existing session) or an absolute path.
            task: The task, written as a clear instruction for the coding agent.
        """
        cwd, unknown = await self._repo_path(repository)
        if unknown:
            return unknown
        try:
            s = await self.api.post(
                "/api/sessions", {"cwd": cwd, "prompt": task, "by": self.convo.floor_name}
            )
        except RuntimeError as e:
            return f"Could not start: {e}"
        self.convo.actions.append(f"Started '{task[:80]}' in {s['repo']}")
        return f"Started a new session in {s['repo']}. It's working; I'll tell you when it needs you."

    async def _repo_path(self, repository: str) -> tuple[str, str]:
        """(path, "") for a repository the human named, or ("", what to say instead)."""
        if repository.startswith(("/", "~")):
            return repository, ""
        sessions = await self.api.get("/api/sessions")
        if cwd := repo_cwd(sessions, repository):
            return cwd, ""
        known = sorted({s["repo"] for s in sessions if s.get("repo")})
        return "", f"I don't know a repository called {repository}. Known: {', '.join(known[:12])}."

    @function_tool()
    async def create_workspace(
        self, context: RunContext, repository: str, branch: str = "", task: str = "", name: str = ""
    ) -> str:
        """Create a new workspace: a separate copy of a repository on its own new branch, started from a given
        branch. Existing checkouts are left alone. With a task, also starts a Claude Code session in it. Use this
        instead of start_session when the human names a branch to start from, or asks for a workspace or worktree.

        Args:
            repository: A repository name Parley already knows (from an existing session) or an absolute path.
            branch: The existing branch to start from, as the human said it. Empty for the default branch.
            task: What the new session should do, as a clear instruction. Empty to only create the workspace.
            name: A name for the workspace and its new branch, only if the human gave one.
        """
        cwd, unknown = await self._repo_path(repository)
        if unknown:
            return unknown
        try:
            res = await self.api.post(
                "/api/workspaces",
                {"cwd": cwd, "base": branch, "name": name, "prompt": task, "by": self.convo.floor_name},
                timeout=240,  # a fetch and a full checkout
            )
        except httpx.TimeoutException:
            return "It is taking unusually long and may still finish. Check list_sessions before trying again."
        except RuntimeError as e:
            return f"Could not create the workspace: {e}"
        ws = res["workspace"]
        self.convo.actions.append(
            f"Created workspace `{ws['branch']}` from `{ws['base']}` in {ws['repo']}"
            + (f" and started '{task[:80]}'" if res["session"] else "")
        )
        said = f"Created a workspace in {ws['repo']} from {ws['base']}, on new branch {code(ws['branch'])}. {ws['note']}".strip()
        if res["session"]:
            return f"{said} A session is working in it. Confirm in a few words which branch it started from."
        return f"{said} No session is in it yet. To start one there, call start_session with repository {code(ws['path'])}."

    @function_tool()
    async def stop_session(self, context: RunContext, session: str) -> str:
        """Interrupt a session that is working. Only when the human asks you to stop it.

        Args:
            session: The session's id, or a few words of its title, or its repository name.
        """
        try:
            data = await self._session(session)
            await self.api.post(f"/api/sessions/{data['session']['id']}/stop", {})
        except Exception as e:
            return f"Could not stop it: {e}"
        self.convo.actions.append(f"Stopped {data['session']['title']}")
        return f"Interrupted {data['session']['title']}."

    @function_tool()
    async def answer_approval(
        self, context: RunContext, session: str, approve: bool, human_said_yes_explicitly: bool
    ) -> str:
        """Approve or deny a session's pending tool call. Before approving, describe exactly what will run and
        get an explicit yes from the human.

        Args:
            session: The session's id, or a few words of its title, or its repository name.
            approve: True to allow, False to deny.
            human_said_yes_explicitly: True only if the human clearly said yes to this specific action after you described it.
        """
        try:
            data = await self._session(session)
        except Exception:
            return f"No session matches '{session}'."
        s = data["session"]
        ap = s.get("pending_approval")
        if not ap:
            return f"{s['title']} has nothing waiting for approval."
        if approve and not human_said_yes_explicitly:
            return f"Not approved yet. Describe this to the human in plain words and ask for an explicit yes: {ap['summary']}"
        try:
            await self.api.post(
                f"/api/sessions/{s['id']}/approval",
                {"approval_id": ap["id"], "allow": approve, "by": self.convo.floor_name},
            )
        except RuntimeError as e:
            return f"Could not record that: {e}"
        self.convo.actions.append(f"{'Approved' if approve else 'Denied'} in {s['title']}: {ap['summary']}")
        return f"{'Approved' if approve else 'Denied'}. {s['title']} continues."

    @function_tool()
    async def show_on_screen(
        self, context: RunContext, session: str, what: str = "diff", path: str = "", number: int = 0
    ) -> str:
        """Put something on everyone's screen instead of reading it aloud.

        Args:
            session: The session's id, or a few words of its title, or its repository name.
            what: One of: diff (uncommitted changes), message (the agent's last message), transcript (recent activity), file, pr (a pull request, with its checks, reviews and files).
            path: For what=file, the path relative to the repository root. Images, video, audio and PDFs work too.
            number: For what=pr, the pull request's number. Leave 0 for the one of the session's current branch.
        """
        try:
            data = await self._session(session)
            art = await self.api.post(
                "/api/artifacts",
                {"kind": what, "session_id": data["session"]["id"], "path": path or None, "number": number or None, "by": "parley"},
            )
        except Exception as e:
            return f"Could not show it: {e}"
        return f"'{art['title']}' is on everyone's screen. Say so briefly; don't read it."

    @function_tool()
    async def catch_up(self, context: RunContext) -> str:
        """What background news is waiting that you haven't told the human yet. Call it when they ask what's new,
        what else there is, or what they missed. What it returns counts as told."""
        if self.convo.mode == "deep":
            return f"You are deep on {self.convo.focus_title}. If they want to hear what else there is, call step_back."
        items = self.desk.held()
        if not items:
            return "Nothing new is waiting."
        self.desk.mark_told(items, interrupted=False)
        await self._told(items)
        lines = "\n".join(f"- {'URGENT ' if n.urgent else ''}{n.summary}" for n in items)
        return (
            f"{len(items)} waiting, most important first. Lead with how many, take the most urgent one the usual "
            f"way, and name the rest in a few words each:\n{lines}"
        )

    async def set_mode(self, mode: str, sid: str = "", title: str = "") -> None:
        c = self.convo
        c.mode, c.focus_id, c.focus_title = mode, sid, title
        self.desk.focus = sid or None
        if self.on_mode:
            await self.on_mode()

    @function_tool()
    async def go_deep(self, context: RunContext, session: str) -> str:
        """Switch to deep mode: a technical discussion about one session. Call it as soon as the human wants to work
        through one session's problem with you. Returns that session's real context (what it was asked, what it
        did, what it said, its uncommitted changes). Everything about other sessions is held until step_back.

        Args:
            session: The session's id, or a few words of its title, or its repository name.
        """
        try:
            data = await self.api.get(f"/api/sessions/{session}/context")
        except Exception:
            return f"No session matches '{session}'. Call list_sessions to see what exists; you are still at the desk."
        s = data["session"]
        switching = self.convo.mode == "deep" and self.convo.focus_id != s["id"]
        await self.set_mode("deep", s["id"], s["title"])
        self.desk.drop(s["id"])
        self.convo.topic = s["title"]
        lead = (
            f'Say in a few words that you are switching to {s["title"]}'
            if switching
            else f'Say in a few words that you are going deep on {s["title"]} and holding everything else'
        )
        return (
            f"Deep mode on {s['title']}. {lead}, then pick up the human's question from what follows. Think with "
            "them: the real problem, the options and their trade-offs, what you'd do and how sure you are. Use dig "
            "for the full diff, a file or the transcript. Stay on this session until they step back. From here on, "
            "say nothing about any other session: not news you heard or briefed earlier in this call, not what is "
            "waiting, not what a tool shows you about them. If the human asks about another session, answer just "
            "that, then come back here.\n\n"
            + data["text"]
        )

    @function_tool()
    async def dig(self, context: RunContext, what: str = "diff", path: str = "", session: str = "") -> str:
        """Look closer at a session, for your own understanding (nothing goes on screen; use show_on_screen for
        that). Most useful in deep mode.

        Args:
            what: One of: diff (all its uncommitted changes), transcript (everything it did, in order), file.
            path: For what=file, the path relative to the repository root.
            session: Which session. Leave empty for the one in deep mode.
        """
        ref = session or self.convo.focus_id
        if not ref:
            return "Which session? Name it, or go deep on one first."
        try:
            data = await self.api.get(f"/api/sessions/{ref}/context?" + urlencode({"part": what, "path": path}))
        except Exception as e:
            return f"Could not look: {e}"
        return f"(For your understanding; describe it, never read it out.)\n{code(data['text'])}"

    @function_tool()
    async def step_back(self, context: RunContext) -> str:
        """Leave deep mode and go back to the desk: brief updates across all sessions. Call it when the human says
        "step back", "back to the desk", "zoom out", "what else is there", or wraps up the discussion."""
        was = self.convo.focus_title
        await self.set_mode("desk")
        items = self.desk.held()
        self.desk.mark_told(items, interrupted=False)
        await self._told(items)
        try:
            needs = needing_human(await self.api.get("/api/sessions"))
        except Exception:  # noqa: BLE001
            needs = []
        held_ids = {n.session_id for n in items}
        out = [f"Back at the desk (was deep on {was}). Say so in a few words."]
        if items:
            out.append("Came in while you were deep:\n" + "\n".join(
                f"- {'URGENT ' if n.urgent else ''}{n.summary}" for n in items))
        if waiting := [s for s in needs if s["id"] not in held_ids]:
            memory = await self._memory()
            out.append("Still needs them from before:\n" + "\n".join(
                f"- {_line(s)}" + (f" | {memory[s['id']]}".replace("\n", " | ") if memory.get(s["id"]) else "")
                for s in waiting))
        if len(out) == 1:
            out.append("Nothing came in and nothing needs them: say so and stop.")
        else:
            out.append(
                "Say how many things need them in all, then brief only the most urgent the desk way and ask one "
                "question about it. Name what merely finished in a few words."
            )
        return "\n".join(out)


# ------------------------------------------------------------------ background updates
class Announcer:
    """Feeds the server's announcements to the news desk, and breaks in when the desk and Jev both say so."""

    def __init__(
        self,
        session: AgentSession,
        api: ParleyAPI,
        jev: JevClient,
        convo: Convo,
        ws_url: str,
        desk: NewsDesk,
        calls: CallLog | None = None,
    ):
        self.session = session
        self.api = api
        self.jev = jev
        self.convo = convo
        self.ws_url = ws_url
        self.desk = desk
        self.calls = calls
        self.on_held: Callable[[], Awaitable[None]] | None = None  # publishes the held count to the room
        self.on_told: Callable[[list[News]], Awaitable[None]] | None = None  # records what the human heard
        self._held = 0

    def _log(self, kind: str, **fields) -> None:
        if self.calls:
            self.calls.write(kind, **fields)

    async def listen(self) -> None:
        import websockets

        while True:
            try:
                async with websockets.connect(self.ws_url, max_size=8_000_000) as ws:
                    async for raw in ws:
                        msg = json.loads(raw)
                        if msg.get("type") == "announcement":
                            a = msg["payload"]
                            outcome = self.desk.offer(a)
                            self._log(
                                "news.in",
                                outcome=outcome,
                                key=a.get("key"),
                                category=a["category"],
                                session=a.get("session"),
                                summary=a["summary"],
                            )
            except Exception as e:  # noqa: BLE001 - reconnect forever
                log.warning("announcer socket: %s", e)
                await asyncio.sleep(2)

    async def _still_true(self, n: News) -> bool:
        """A session that went back to work since its news came in has moved on; don't report the old state."""
        if n.category == "delivered":
            return True  # the deliverable is on screen whatever the session does next
        try:
            s = (await self.api.get(f"/api/sessions/{n.session_id}"))["session"]
        except Exception:  # noqa: BLE001 - can't check; say it
            return True
        return s["status"] != "working"

    async def deliver(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            c = self.convo
            self.desk.quiet = c.quiet
            moment = Moment(
                user_speaking=c.user_speaking,
                agent_busy=c.agent_state in ("speaking", "thinking", "initializing"),
                seconds_since_user_spoke=time.time() - c.last_user_at,
            )
            if self.on_held and len(self.desk.queue) != self._held:
                self._held = len(self.desk.queue)
                await self.on_held()
            items = self.desk.candidates(moment)
            if not items:
                continue
            urgency = max(n.urgency for n in items)
            go, decision = await should_interrupt(
                self.jev, c.snapshot(), " ".join(n.summary for n in items), urgency, items[0].session_id
            )
            if not go:
                self.desk.not_now()
                continue
            fresh = []
            for n in items:
                if await self._still_true(n):
                    fresh.append(n)
                else:
                    self.desk.drop(n.session_id)
                    self._log("news.dropped", why="session went back to work", key=n.key, session=n.session)
            if not fresh:
                continue
            self.desk.mark_told(fresh)
            self._log("news.said", keys=[n.key for n in fresh], summaries=[n.summary for n in fresh])
            if self.on_told:
                await self.on_told(fresh)
            try:
                await self.api.post("/api/decisions", {"decision": decision.model_dump(mode="json")})
            except RuntimeError:
                pass
            self.session.generate_reply(
                instructions=news_instructions(fresh, c.focus_title if c.mode == "deep" else "")
            )


# ------------------------------------------------------------------ entrypoint
# One warm process is plenty for a single-user tool; LiveKit's default warms several.
server = AgentServer(num_idle_processes=1)


@server.rtc_session(agent_name="parley")  # explicit dispatch: see ensure_agent in server/app.py
async def entrypoint(ctx: JobContext) -> None:
    settings = load_settings()
    api = ParleyAPI(settings.server_url)
    jev = JevClient(settings.jev_api_key)
    convo = Convo()
    await ctx.connect()

    model = google.realtime.RealtimeModel(
        model=settings.voice_model,
        voice=settings.voice,
        api_key=settings.gemini_api_key,
        api_version=settings.gemini_api_version,
        temperature=0.7,
        # People thinking out loud pause mid-sentence. The default end-of-turn is
        # eager and cuts them off, the most common complaint about voice agents.
        realtime_input_config=genai_types.RealtimeInputConfig(
            automatic_activity_detection=genai_types.AutomaticActivityDetection(
                end_of_speech_sensitivity=genai_types.EndSensitivity.END_SENSITIVITY_LOW,
                silence_duration_ms=settings.silence_ms,
                prefix_padding_ms=200,
            )
        ),
    )
    session = AgentSession(llm=model)
    desk = NewsDesk()
    calls = CallLog(ctx.room.name)
    agent = ParleyAgent(api, convo, settings.stance, settings.deliver_deadline_s, desk)

    @session.on("user_state_changed")
    def _user_state(ev) -> None:
        convo.user_speaking = ev.new_state == "speaking"
        if convo.user_speaking:
            convo.last_user_at = time.time()

    @session.on("agent_state_changed")
    def _agent_state(ev) -> None:
        convo.agent_state = ev.new_state

    @session.on("user_input_transcribed")
    def _transcribed(ev) -> None:
        convo.last_user_at = time.time()
        if ev.is_final:
            convo.last_user_text = ev.transcript

    @session.on("conversation_item_added")
    def _said(ev) -> None:
        item = ev.item
        role, text = getattr(item, "role", None), getattr(item, "text_content", None)
        if role in ("user", "assistant") and text:
            calls.write("user" if role == "user" else "agent", text=text, who=convo.floor_name if role == "user" else None)

    @session.on("function_tools_executed")
    def _tools(ev) -> None:
        outputs = getattr(ev, "function_call_outputs", []) or []
        for i, call in enumerate(getattr(ev, "function_calls", []) or []):
            out = getattr(outputs[i], "output", "") if i < len(outputs) and outputs[i] else ""
            calls.write("tool", name=getattr(call, "name", ""), args=getattr(call, "arguments", ""), output=str(out)[:1500])

    await session.start(
        agent=agent,
        room=ctx.room,
        room_options=room_io.RoomOptions(text_input=True, close_on_disconnect=False),
    )

    names = {p.identity: (p.name or p.identity) for p in ctx.room.remote_participants.values()}

    floor = {
        "identity": session.room_io.linked_participant.identity
        if session.room_io.linked_participant
        else None
    }

    async def take_floor(data: rtc.RpcInvocationData) -> str:
        identity = data.caller_identity
        changed = identity != floor["identity"]
        floor["identity"] = identity
        session.room_io.set_participant(identity)
        p = ctx.room.remote_participants.get(identity)
        convo.floor_name = (p.name if p else None) or names.get(identity, identity)
        await ctx.room.local_participant.set_attributes({"parley.floor": identity})
        if changed and len(ctx.room.remote_participants) > 1:
            # The model can't see who is speaking; tell it, briefly and out loud.
            session.generate_reply(
                instructions=f"{convo.floor_name} just took the floor. Acknowledge them by name in three or four words, then listen."
            )
        return json.dumps({"floor": identity})

    async def interrupt(data: rtc.RpcInvocationData) -> str:
        session.interrupt()
        return "ok"

    async def quiet(data: rtc.RpcInvocationData) -> str:
        convo.quiet = desk.quiet = json.loads(data.payload or "{}").get("on", not convo.quiet)
        calls.write("quiet", on=convo.quiet, by="button")
        return json.dumps({"quiet": convo.quiet})

    async def publish_mode() -> None:
        """What the web app shows: desk or deep, which session, and how much is held."""
        try:
            await ctx.room.local_participant.set_attributes(
                {
                    "parley.mode": convo.mode,
                    "parley.focus": convo.focus_title,
                    "parley.held": str(len(desk.queue)),
                }
            )
        except Exception as e:  # noqa: BLE001 - a missing indicator must not break the call
            log.warning("could not publish the mode: %s", e)

    async def on_mode() -> None:
        calls.write("mode", mode=convo.mode, focus=convo.focus_title)
        await publish_mode()

    agent.on_mode = on_mode

    async def mode(data: rtc.RpcInvocationData) -> str:
        """The web app's mode chip: clicking it while deep steps back to the desk."""
        want = json.loads(data.payload or "{}").get("mode", "desk")
        if want == "desk" and convo.mode == "deep":
            session.generate_reply(
                instructions="The human clicked to leave deep mode. Call step_back and do what it says."
            )
        return json.dumps({"mode": convo.mode})

    lp = ctx.room.local_participant
    lp.register_rpc_method("parley.mode", mode)
    lp.register_rpc_method("parley.floor", take_floor)
    lp.register_rpc_method("parley.interrupt", interrupt)
    lp.register_rpc_method("parley.quiet", quiet)

    announcer = Announcer(
        session, api, jev, convo, settings.server_url.replace("http", "ws") + "/ws", desk, calls
    )
    announcer.on_held = publish_mode
    announcer.on_told = agent._told
    tasks = [asyncio.create_task(announcer.listen()), asyncio.create_task(announcer.deliver())]
    await publish_mode()

    first = next(iter(ctx.room.remote_participants.values()), None)
    if first:
        convo.floor_name = first.name or first.identity
    try:
        remembered = await api.get("/api/memory")
        desk.told.update(remembered.get("told_keys", []))  # news given on an earlier call isn't new
        sessions = await api.get("/api/sessions")
        brief = agenda(sessions, remembered.get("lines", {})) if sessions else "No sessions yet."
    except Exception:  # noqa: BLE001
        brief = "The Parley server isn't answering."
    session.generate_reply(
        instructions=(
            f"Greet {convo.floor_name} in one short sentence. Then start briefing them: say how many sessions "
            "need them, walk through only the most urgent one in order (what it was asked, what it tried, what it needs, "
            "your recommendation; call session_details for it first), ask one question about it and stop. Take up the next only after they answer. "
            "Where a line says you already told them about it, say only that it is still waiting and what changed since, "
            "in a sentence; don't brief it again from scratch. Where it says what they decided, go by it. "
            f"If none need them, say so and ask nothing. Use these exact counts:\n{brief}"
        )
    )

    async def recap() -> None:
        for t in tasks:
            t.cancel()
        calls.write("news.held", count=len(desk.queue), keys=[n.key for n in desk.held()])
        try:
            sessions = await api.get("/api/sessions")
        except Exception:  # noqa: BLE001
            return
        lines = ["## Call recap", ""]
        if convo.actions:
            lines += ["**Done on the call**", *[f"- {a}" for a in convo.actions], ""]
        lines.append("**Where things stand**")
        for s in sessions[:10]:
            lines.append(f"- {recap_line(s)}")
        try:
            await api.post("/api/recaps", {"room": ctx.room.name, "text": "\n".join(lines)})
        except RuntimeError:
            pass
        await jev.close()

    ctx.add_shutdown_callback(recap)


def main() -> None:
    cli.run_app(server)


if __name__ == "__main__":
    main()
