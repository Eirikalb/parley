"""Three scripted sessions, so Parley can be tried (and screenshotted) without
touching anyone's real work. Turn on with PARLEY_DEMO=1 or `parley up --demo`.

The script exercises every path the voice agent has to handle: an approval, a
failure, a "done" claim with evidence, and one without.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from typing import Any

from .models import Approval, Session, SessionEvent, Status, now_ms

Emit = Callable[[SessionEvent], Awaitable[None]]
Update = Callable[[str, dict[str, Any]], Awaitable[None]]


def seed_sessions() -> list[Session]:
    t = now_ms()
    return [
        Session(
            id="demo_auth",
            source="demo",
            title="Move session tokens to httpOnly cookies",
            cwd="~/code/acme-web",
            repo="acme-web",
            branch="auth/cookies",
            status=Status.WORKING,
            status_reason="Edit: src/auth/session.ts",
            last_user="Move the session token out of localStorage into an httpOnly cookie, keep the refresh flow working.",
            last_activity=t,
        ),
        Session(
            id="demo_flaky",
            source="demo",
            title="Fix the flaky checkout e2e test",
            cwd="~/code/acme-web",
            repo="acme-web",
            branch="fix/checkout-flake",
            status=Status.WORKING,
            status_reason="Bash: pnpm test:e2e checkout --repeat 20",
            last_user="The checkout e2e test fails about one run in five on CI. Find out why and fix it.",
            last_activity=t - 40_000,
        ),
        Session(
            id="demo_copy",
            source="demo",
            title="Rewrite the pricing page copy",
            cwd="~/code/acme-site",
            repo="acme-site",
            branch="copy/pricing",
            status=Status.IDLE,
            status_reason="finished its turn",
            last_user="Rewrite the pricing page so the free tier limits are obvious.",
            last_assistant="Done! I rewrote the pricing page copy. The free tier limits are now in the first table row and the FAQ explains overage.",
            last_activity=t - 300_000,
        ),
    ]


class DemoSource:
    def __init__(self, emit: Emit, update: Update):
        self.emit = emit
        self.update = update
        self.pending: dict[str, Approval] = {}
        self.approved: asyncio.Event = asyncio.Event()

    async def run(self) -> None:
        await asyncio.sleep(6)
        await self._say("demo_flaky", "tool", "Bash: pnpm test:e2e checkout --repeat 20")
        await asyncio.sleep(10)
        await self._say(
            "demo_auth",
            "assistant",
            "The cookie is set server-side now. The old token in localStorage has to go, and the build folder still has the previous bundle cached.",
        )
        approval = Approval(
            tool="Bash",
            summary="Bash: rm -rf build && pnpm build",
            input={"command": "rm -rf build && pnpm build"},
        )
        self.pending[approval.id] = approval
        await self.update(
            "demo_auth",
            {
                "status": Status.WAITING,
                "status_reason": f"needs approval: {approval.summary}",
                "pending_approval": approval,
            },
        )
        await self.emit(
            SessionEvent(
                session_id="demo_auth",
                kind="approval",
                text=approval.summary,
                data={"approval": approval.model_dump()},
            )
        )
        await asyncio.sleep(12)
        await self._say(
            "demo_flaky",
            "assistant",
            "Found it: the test clicks 'Pay' before the Stripe iframe finishes loading. When the network is slow the click lands on nothing. Should I wait on the iframe's ready event, or stub Stripe in e2e entirely?",
        )
        await self.update("demo_flaky", {"status": Status.IDLE, "status_reason": "finished its turn"})
        try:
            await asyncio.wait_for(self.approved.wait(), timeout=600)
        except TimeoutError:
            return
        await asyncio.sleep(4)
        await self._say("demo_auth", "tool", "Bash: pnpm test src/auth")
        await asyncio.sleep(5)
        await self._say(
            "demo_auth",
            "result",
            "Moved the session token to an httpOnly, SameSite=Lax cookie and removed the localStorage path. pnpm test src/auth: 42 passed, 0 failed. Refresh flow verified with the existing integration test.",
        )
        await self.update(
            "demo_auth",
            {"status": Status.DONE, "status_reason": "returned a result", "cost_usd": 0.82, "turns": 14},
        )

    async def _say(self, sid: str, kind: str, text: str) -> None:
        fields: dict[str, Any] = {"last_activity": now_ms()}
        if kind == "assistant" or kind == "result":
            fields["last_assistant"] = text
        if kind == "tool":
            fields.update({"last_tool": text, "status": Status.WORKING, "status_reason": text})
        await self.update(sid, fields)
        await self.emit(SessionEvent(session_id=sid, kind=kind, text=text))  # type: ignore[arg-type]

    async def send(self, sid: str, text: str, by: str) -> None:
        await self.emit(SessionEvent(session_id=sid, kind="user", text=text, by=by))
        await self.update(
            sid, {"status": Status.WORKING, "status_reason": "thinking", "last_user": text, "verified": None}
        )
        await asyncio.sleep(2.5 + random.random() * 2)
        reply = f"On it. I'll {text.rstrip('.').lower()[:120]} and report back with test output."
        await self._say(sid, "assistant", reply)

    async def resolve(self, sid: str, approval_id: str, allow: bool) -> bool:
        if approval_id not in self.pending:
            return False
        self.pending.pop(approval_id)
        await self.update(
            sid,
            {
                "pending_approval": None,
                "status": Status.WORKING,
                "status_reason": "approved" if allow else "denied",
            },
        )
        await self.emit(
            SessionEvent(
                session_id=sid, kind="note", text="Approved from Parley." if allow else "Denied from Parley."
            )
        )
        if allow:
            self.approved.set()
        return True

    async def interrupt(self, sid: str) -> None:
        await self.update(sid, {"status": Status.IDLE, "status_reason": "interrupted"})
        await self.emit(SessionEvent(session_id=sid, kind="note", text="Interrupted from Parley."))
