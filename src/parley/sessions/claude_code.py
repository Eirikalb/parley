"""Claude Code as a session source.

Two halves:

* **Discovery** reads the transcripts Claude Code already writes under
  `~/.claude/projects/<project>/<session>.jsonl`. It tails each file, so a
  48 MB transcript costs one 256 KB read per poll, and it never writes to them.
* **Managed runs** go through the Claude Agent SDK. Parley starts them, can
  steer them mid-task, interrupt them, and answer their permission prompts
  (by voice or by click). A discovered session becomes managed the moment you
  steer it: Parley resumes it through the SDK.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import Approval, Session, SessionEvent, Status, new_id, now_ms

log = logging.getLogger("parley.claude")

TAIL_BYTES = 256 * 1024
MAX_SCAN_BYTES = 32 * 1024 * 1024  # how far to look past lines made huge by embedded images
HEAD_BYTES = 96 * 1024
WORKING_WINDOW_S = 20  # a transcript written to this recently is "working"
STALLED_AFTER_S = 180

# Tools that only read. Parley lets these through without asking a human.
READ_ONLY_TOOLS = {
    "Read",
    "Grep",
    "Glob",
    "LS",
    "TodoWrite",
    "NotebookRead",
    "WebSearch",
    "WebFetch",
    "Task",
    "Agent",
}
EDIT_TOOLS = {"Edit", "MultiEdit", "Write", "NotebookEdit"}

_TAG_BLOCK = re.compile(r"<([a-z_\-]+)[^>]*>.*?</\1>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")


def clean_prompt(text: str) -> str:
    """Strip harness wrappers (`<system_instruction>…`) so a title reads like what the human asked."""
    t = _TAG_BLOCK.sub(" ", text or "")
    t = _TAG.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def _iso_ms(ts: str | None) -> int | None:
    if not ts:
        return None
    try:
        return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def _blocks(message: Any) -> list[dict]:
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content or [] if isinstance(b, dict)]


def _tool_summary(name: str, inp: dict) -> str:
    if not isinstance(inp, dict):
        return name
    for key in ("command", "file_path", "path", "pattern", "url", "query", "description", "prompt"):
        if inp.get(key):
            v = str(inp[key]).replace("\n", " ")
            return f"{name}: {v[:140]}"
    return name


@dataclass
class TranscriptInfo:
    session_id: str
    title: str = ""
    custom_title: str = ""
    ai_title: str = ""
    first_prompt: str = ""
    cwd: str = ""
    branch: str = ""
    last_assistant: str = ""
    last_user: str = ""
    last_tool: str = ""
    pending_tool: str = ""  # tool_use with no tool_result after it
    last_kind: str = ""  # "assistant" | "user" | "tool_result"
    last_ts: int | None = None
    cost_usd: float | None = None
    turns: int = 0
    events: list[SessionEvent] = field(default_factory=list)


def parse_lines(session_id: str, lines: list[str], info: TranscriptInfo | None = None) -> TranscriptInfo:
    """Fold transcript lines into a TranscriptInfo. Unknown line types are ignored."""
    info = info or TranscriptInfo(session_id=session_id)
    pending: dict[str, str] = {}
    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            d = json.loads(raw)
        except json.JSONDecodeError:
            continue
        t = d.get("type")
        if t == "custom-title" and d.get("customTitle"):
            info.custom_title = d["customTitle"]
            continue
        if t == "ai-title" and d.get("aiTitle"):
            info.ai_title = d["aiTitle"]
            continue
        if t == "summary" and d.get("summary") and not info.title:
            info.title = d["summary"]
            continue
        if t == "cost-state":
            info.cost_usd = d.get("totalCostUSD", info.cost_usd)
            continue
        if t not in ("user", "assistant") or d.get("isSidechain"):
            continue
        info.cwd = d.get("cwd") or info.cwd
        info.branch = d.get("gitBranch") or info.branch
        ts = _iso_ms(d.get("timestamp"))
        if ts:
            info.last_ts = ts
        for b in _blocks(d.get("message")):
            bt = b.get("type")
            if t == "assistant" and bt == "text" and b.get("text", "").strip():
                info.last_assistant = b["text"].strip()
                info.last_kind = "assistant"
                info.events.append(
                    SessionEvent(
                        session_id=session_id, kind="assistant", text=info.last_assistant, ts=ts or now_ms()
                    )
                )
            elif t == "assistant" and bt == "tool_use":
                summary = _tool_summary(b.get("name", "tool"), b.get("input", {}))
                pending[b.get("id", "")] = summary
                info.last_tool = summary
                info.last_kind = "assistant"
                info.events.append(
                    SessionEvent(session_id=session_id, kind="tool", text=summary, ts=ts or now_ms())
                )
            elif t == "user" and bt == "tool_result":
                pending.pop(b.get("tool_use_id", ""), None)
                info.last_kind = "tool_result"
            elif t == "user" and bt == "text":
                text = clean_prompt(b.get("text", ""))
                if not text or text.startswith("Caveat:") or text.startswith("[Request interrupted"):
                    continue
                info.last_user = text
                info.first_prompt = info.first_prompt or text
                info.last_kind = "user"
                info.turns += 1
                info.events.append(
                    SessionEvent(session_id=session_id, kind="user", text=text, ts=ts or now_ms())
                )
    info.pending_tool = next(reversed(pending.values()), "") if pending else ""
    info.events = info.events[-60:]
    info.title = info.custom_title or info.ai_title or info.title
    return info


def status_from(info: TranscriptInfo, mtime_s: float, now_s: float | None = None) -> tuple[Status, str]:
    """Read a status off the transcript. Only facts in the file count; nothing is guessed from prose."""
    age = (now_s or time.time()) - mtime_s
    if info.pending_tool:
        if age < WORKING_WINDOW_S:
            return Status.WORKING, info.pending_tool
        return Status.WAITING, f"waiting on {info.pending_tool}"
    if info.last_kind in ("user", "tool_result"):
        if age > STALLED_AFTER_S:
            return Status.STALLED, "a message went in and nothing came back"
        return Status.WORKING, info.last_tool or "thinking"
    if age < 5:
        return Status.WORKING, "writing"
    return Status.IDLE, "finished its turn"


def read_transcript(path: Path) -> tuple[TranscriptInfo, float]:
    sid = path.stem
    size = path.stat().st_size
    mtime = path.stat().st_mtime
    with path.open("rb") as f:
        raw = f.read(min(size, HEAD_BYTES))
        # An attached image can make the first message far longer than the window. Read that line to its end.
        if len(raw) < size and not raw.endswith(b"\n"):
            raw += f.readline(MAX_SCAN_BYTES)
        head = raw.decode("utf-8", "replace").splitlines()
        if size > len(raw):
            tail = _tail_lines(f, size, len(raw))
        else:
            tail = []
    info = parse_lines(sid, head)
    first_prompt, head_title = info.first_prompt, info.title
    if tail:
        head_info = info
        info = parse_lines(
            sid,
            tail,
            TranscriptInfo(session_id=sid, first_prompt=first_prompt, cwd=info.cwd, branch=info.branch),
        )
        info.title = info.title or head_title or head_info.title
    if not info.title:
        info.title = (info.first_prompt or "Untitled session")[:70]
    return info, mtime


def _tail_lines(f: Any, size: int, head_size: int) -> list[str]:
    """Whole lines from the end of the file, looking further back until there is a conversation turn."""
    window = TAIL_BYTES
    while True:
        start = max(0, size - window)
        f.seek(start)
        lines = f.read().decode("utf-8", "replace").splitlines()[1 if start else 0 :]
        turn = any('"type":"user"' in x or '"type":"assistant"' in x for x in (y.replace('": "', '":"') for y in lines))
        if turn or start <= head_size or window >= MAX_SCAN_BYTES:
            return lines
        window *= 4


def to_session(info: TranscriptInfo, mtime: float) -> Session:
    status, reason = status_from(info, mtime)
    repo = os.path.basename(info.cwd.rstrip("/")) if info.cwd else ""
    return Session(
        id=info.session_id,
        source="claude-code",
        title=info.title,
        cwd=info.cwd,
        repo=repo,
        branch=info.branch,
        status=status,
        status_reason=reason,
        last_activity=int(mtime * 1000),
        last_assistant=info.last_assistant[:4000],
        last_user=info.last_user[:2000],
        last_tool=info.last_tool,
        cost_usd=info.cost_usd,
        turns=info.turns,
    )


# path -> (mtime, size, TranscriptInfo). A transcript is only re-read when it changed.
_CACHE: dict[Path, tuple[float, int, TranscriptInfo]] = {}


def _read_cached(path: Path) -> tuple[TranscriptInfo, float]:
    st = path.stat()
    hit = _CACHE.get(path)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2], st.st_mtime
    info, mtime = read_transcript(path)
    _CACHE[path] = (st.st_mtime, st.st_size, info)
    return info, mtime


def discover(
    projects_dir: Path, limit: int, skip: set[str] | None = None
) -> list[tuple[Session, list[SessionEvent]]]:
    if not projects_dir.exists():
        return []
    stamped = []
    for p in projects_dir.glob("*/*.jsonl"):
        try:
            stamped.append((p.stat().st_mtime, p))
        except OSError:
            continue
    out = []
    for _, path in sorted(stamped, reverse=True):
        if skip and path.stem in skip:
            continue
        try:
            info, mtime = _read_cached(path)
        except OSError:
            continue
        if not info.cwd and not info.last_assistant:
            continue  # an empty shell of a session
        out.append((to_session(info, mtime), info.events))
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------------------------ managed runs

Emit = Callable[[SessionEvent], Awaitable[None]]
Update = Callable[[str, dict[str, Any]], Awaitable[None]]


Content = str | list[dict[str, Any]]


async def _user_message(content: Content) -> AsyncIterator[dict[str, Any]]:
    yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}


class ManagedRun:
    """A Claude Code session Parley drives through the Agent SDK."""

    def __init__(
        self,
        parley_id: str,
        cwd: str,
        permission_mode: str,
        emit: Emit,
        update: Update,
        resume: str | None = None,
        tools: list[Any] | None = None,
        brief: str = "",
    ):
        self.parley_id = parley_id
        self.cwd = cwd
        self.permission_mode = permission_mode
        self.emit = emit
        self.update = update
        self.resume = resume
        self.tools = tools or []  # Parley's own tools for this session, served as MCP server "parley"
        self.brief = brief  # appended to Claude Code's system prompt
        self.claude_session_id: str | None = resume
        self.client = None
        self.reader: asyncio.Task | None = None
        self.pending: dict[str, tuple[Approval, asyncio.Future]] = {}
        self.busy = False

    async def _can_use_tool(self, tool_name: str, tool_input: dict, context: Any):
        from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

        if tool_name in READ_ONLY_TOOLS:
            return PermissionResultAllow()
        if tool_name in EDIT_TOOLS and self.permission_mode in ("acceptEdits", "bypassPermissions"):
            return PermissionResultAllow()
        if self.permission_mode == "bypassPermissions":
            return PermissionResultAllow()
        approval = Approval(
            tool=tool_name, summary=_tool_summary(tool_name, tool_input), input=_trim_input(tool_input)
        )
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending[approval.id] = (approval, fut)
        await self._show_pending()
        await self.emit(
            SessionEvent(
                session_id=self.parley_id,
                kind="approval",
                text=approval.summary,
                data={"approval": approval.model_dump()},
            )
        )
        # No timer. An approval nobody gave is not an approval.
        try:
            allow, note = await fut
        finally:
            # Also when the call is cancelled, so a dead prompt can't hide the ones behind it.
            self.pending.pop(approval.id, None)
        await self._show_pending(settled="approved" if allow else "denied")
        if allow:
            return PermissionResultAllow()
        return PermissionResultDeny(message=note or "The human denied this from Parley.")

    async def _show_pending(self, settled: str = "working") -> None:
        """Show the oldest unanswered approval. Claude asks for several at once when it calls tools in
        parallel; each one blocks the session until it is answered, so none may drop out of sight."""
        waiting = next((a for a, f in self.pending.values() if not f.done()), None)
        await self.update(
            self.parley_id,
            {
                "status": Status.WAITING if waiting else Status.WORKING,
                "status_reason": f"needs approval: {waiting.summary}" if waiting else settled,
                "pending_approval": waiting,
            },
        )

    def resolve(self, approval_id: str, allow: bool, note: str = "") -> bool:
        item = self.pending.get(approval_id)
        if not item or item[1].done():
            return False
        item[1].set_result((allow, note))
        return True

    async def start(self, prompt: str, content: Content | None = None) -> None:
        from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, create_sdk_mcp_server

        sdk_mode = (
            "default"
            if self.permission_mode not in ("acceptEdits", "bypassPermissions")
            else self.permission_mode
        )
        options = ClaudeAgentOptions(
            cwd=self.cwd,
            permission_mode=sdk_mode,
            resume=self.resume,
            can_use_tool=self._can_use_tool,
            setting_sources=["user", "project", "local"],
            system_prompt={"type": "preset", "preset": "claude_code", "append": self.brief}
            if self.brief
            else None,
            mcp_servers={"parley": create_sdk_mcp_server("parley", tools=self.tools)} if self.tools else {},
            # Parley's own tools only report back to Parley; they never need an approval.
            allowed_tools=[f"mcp__parley__{t.name}" for t in self.tools],
            # One line from Claude Code can carry several images; the default limit of 1 MB ends the run.
            max_buffer_size=64 * 1024 * 1024,
        )
        self.client = ClaudeSDKClient(options=options)
        await self.client.connect()
        self.reader = asyncio.create_task(self._read())
        await self.send(prompt, by="parley-start", content=content)

    async def send(
        self, text: str, by: str = "", content: Content | None = None, data: dict[str, Any] | None = None
    ) -> None:
        """`text` is what people see. `content` is what Claude gets when that is more than the text."""
        if not self.client:
            raise RuntimeError("run not started")
        self.busy = True
        await self.update(
            self.parley_id,
            {"status": Status.WORKING, "status_reason": "thinking", "last_user": text, "verified": None},
        )
        if by != "parley-start":
            await self.emit(SessionEvent(session_id=self.parley_id, kind="user", text=text, by=by, data=data or {}))
        if content is None or isinstance(content, str):
            await self.client.query(content or text)
        else:
            await self.client.query(_user_message(content))

    async def interrupt(self) -> None:
        if self.client:
            await self.client.interrupt()
            await self.emit(
                SessionEvent(session_id=self.parley_id, kind="note", text="Interrupted from Parley.")
            )

    async def close(self) -> None:
        for _, fut in list(self.pending.values()):
            if not fut.done():
                fut.set_result((False, "Parley closed the session."))
        if self.reader:
            self.reader.cancel()
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:  # noqa: BLE001 - best effort on shutdown
                pass

    async def _read(self) -> None:
        from claude_agent_sdk import (
            AssistantMessage,
            ResultMessage,
            SystemMessage,
            TextBlock,
            ToolResultBlock,
            ToolUseBlock,
            UserMessage,
        )

        assert self.client is not None
        try:
            async for msg in self.client.receive_messages():
                if isinstance(msg, SystemMessage) and msg.subtype == "init":
                    sid = (msg.data or {}).get("session_id")
                    if sid:
                        self.claude_session_id = sid
                        await self.update(self.parley_id, {"claude_session_id": sid})
                elif isinstance(msg, AssistantMessage):
                    for b in msg.content:
                        if isinstance(b, TextBlock) and b.text.strip():
                            await self.update(self.parley_id, {"last_assistant": b.text.strip()[:4000]})
                            await self.emit(
                                SessionEvent(session_id=self.parley_id, kind="assistant", text=b.text.strip())
                            )
                        elif isinstance(b, ToolUseBlock):
                            summary = _tool_summary(b.name, b.input)
                            fields: dict[str, Any] = {"last_tool": summary}
                            if not self.pending:
                                fields |= {"status": Status.WORKING, "status_reason": summary}
                            await self.update(self.parley_id, fields)
                            await self.emit(
                                SessionEvent(session_id=self.parley_id, kind="tool", text=summary)
                            )
                elif isinstance(msg, UserMessage):
                    for b in msg.content if isinstance(msg.content, list) else []:
                        if isinstance(b, ToolResultBlock) and b.is_error:
                            await self.emit(
                                SessionEvent(
                                    session_id=self.parley_id,
                                    kind="tool_result",
                                    text=str(b.content)[:600],
                                    data={"error": True},
                                )
                            )
                elif isinstance(msg, ResultMessage):
                    self.busy = False
                    ok = not msg.is_error
                    await self.update(
                        self.parley_id,
                        {
                            "status": Status.DONE if ok else Status.ERROR,
                            "status_reason": "returned a result" if ok else f"ended with {msg.subtype}",
                            "cost_usd": msg.total_cost_usd,
                            "turns": msg.num_turns,
                        },
                    )
                    await self.emit(
                        SessionEvent(
                            session_id=self.parley_id,
                            kind="result" if ok else "error",
                            text=(msg.result or msg.subtype or "")[:4000],
                            data={"cost_usd": msg.total_cost_usd, "turns": msg.num_turns},
                        )
                    )
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - surface any SDK failure as a session error
            log.exception("managed run failed")
            await self.update(self.parley_id, {"status": Status.ERROR, "status_reason": str(e)[:200]})
            await self.emit(SessionEvent(session_id=self.parley_id, kind="error", text=str(e)[:600]))


def _trim_input(inp: dict) -> dict:
    out = {}
    for k, v in (inp or {}).items():
        s = v if isinstance(v, (int, float, bool)) or v is None else str(v)
        out[k] = s[:2000] if isinstance(s, str) else s
    return out


def new_managed_id() -> str:
    return new_id("cc")
