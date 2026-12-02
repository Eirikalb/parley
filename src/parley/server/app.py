"""The Parley HTTP + WebSocket server.

Everything that can change code on this machine (starting a session, steering
one, approving a tool call) is host-only by default: it must come from this
machine, not from a collaborator on the share link. Collaborators can listen,
talk to the voice agent and watch; the agent itself runs on the host.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .. import __version__
from ..artifacts import asset_file
from ..config import REPO_ROOT, load_settings, save_user_keys
from ..jev.client import JevClient
from ..jev.decisions import assess_instruction
from ..media import MAX_UPLOAD, MediaError
from ..screen import MAX_FRAME_BYTES, check_frame
from ..sessions.manager import SessionManager
from ..sessions.models import Decision
from ..workspaces import create_workspace, list_branches
from .hub import Hub

log = logging.getLogger("parley.server")
AGENT_TOKEN = secrets.token_urlsafe(24)  # shared with the agent process via env
LOCAL = {"127.0.0.1", "::1", "localhost"}
AGENT_NAME = "parley"  # the worker registers under this name; dispatch is explicit


class SendBody(BaseModel):
    text: str
    by: str = "you"
    check: bool = False  # run the instruction check before forwarding
    attachments: list[str] = Field(default_factory=list)  # ids from /api/media
    include_screen: bool = False  # add a picture of the shared screen


class StartBody(BaseModel):
    cwd: str
    prompt: str
    title: str | None = None
    by: str = "you"
    attachments: list[str] = Field(default_factory=list)


class ScreenBody(BaseModel):
    share_id: str = Field(min_length=8)
    session_ids: list[str]
    by: str = "you"


class WorkspaceBody(BaseModel):
    cwd: str  # anywhere in the repository
    base: str = ""  # the branch to start from; empty = the repository's default branch
    name: str = ""
    prompt: str = ""  # with a task, a session starts in the new workspace
    by: str = "you"
    attachments: list[str] = Field(default_factory=list)


class ApprovalBody(BaseModel):
    approval_id: str
    allow: bool
    by: str = "you"


class ShowBody(BaseModel):
    kind: str
    session_id: str | None = None
    path: str | None = None
    number: int | None = Field(default=None, ge=1)
    by: str = "parley"


class TokenBody(BaseModel):
    name: str
    room: str = "parley"


class RecapBody(BaseModel):
    room: str
    text: str


class DecisionBody(BaseModel):
    decision: dict


def create_app() -> FastAPI:
    settings = load_settings()
    hub = Hub()
    jev = JevClient(settings.jev_api_key)
    manager = SessionManager(settings, hub, jev)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        await manager.start()
        yield
        await manager.stop()
        await jev.close()

    app = FastAPI(title="Parley", version=__version__, lifespan=lifespan)
    app.state.manager = manager
    app.state.settings = settings

    def is_host(request: Request) -> bool:
        if request.headers.get("x-parley-agent") == AGENT_TOKEN:
            return True
        client = request.client.host if request.client else ""
        return client in LOCAL and "x-forwarded-for" not in request.headers

    def require_host(request: Request) -> None:
        if not is_host(request):
            raise HTTPException(403, "Only the host can do that. Ask them on the call.")

    # ------------------------------------------------------------ config
    @app.get("/api/config")
    async def config(request: Request):
        s = manager.settings
        return {
            "version": __version__,
            "livekit_url": _public_livekit_url(s.livekit_url, request),
            "has_voice": s.has_voice,
            "has_jev": s.has_jev,
            "has_viktor": s.has_viktor,
            "demo": s.demo,
            "stance": s.stance,
            "permission_mode": s.permission_mode,
            "voice_model": s.voice_model,
            "is_host": is_host(request),
        }

    @app.post("/api/config/keys")
    async def set_keys(body: dict, request: Request):
        require_host(request)
        written = save_user_keys({k: str(v) for k, v in body.items()})
        fresh = load_settings()
        manager.settings.gemini_api_key = fresh.gemini_api_key
        manager.settings.jev_api_key = fresh.jev_api_key
        jev.api_key = fresh.jev_api_key
        await hub.publish("config.changed", {"written": written})
        return {"written": written, "restart_agent": "GEMINI_API_KEY" in written}

    async def ensure_agent(room: str) -> str:
        """Make sure Parley is (or is about to be) in `room`.

        LiveKit only auto-dispatches an agent when a room is created. If the room
        already existed (a tab reconnected first, or the agent restarted), nobody
        would ever arrive. So dispatch explicitly whenever no agent is present.
        """
        from livekit import api

        s = manager.settings
        http_url = s.livekit_url.replace("ws://", "http://").replace("wss://", "https://")
        lk = api.LiveKitAPI(http_url, s.livekit_api_key, s.livekit_api_secret)
        try:
            rooms = await lk.room.list_rooms(api.ListRoomsRequest(names=[room]))
            if not rooms.rooms:
                # Dispatch calls fail against a room that doesn't exist yet, so make it.
                await lk.room.create_room(api.CreateRoomRequest(name=room, empty_timeout=600))
            else:
                res = await lk.room.list_participants(api.ListParticipantsRequest(room=room))
                if any(p.kind == api.ParticipantInfo.Kind.AGENT for p in res.participants):
                    return "present"
                for d in await lk.agent_dispatch.list_dispatch(room_name=room):
                    if d.agent_name == AGENT_NAME:
                        await lk.agent_dispatch.delete_dispatch(d.id, room)  # stale: its agent is gone
            await lk.agent_dispatch.create_dispatch(api.CreateAgentDispatchRequest(agent_name=AGENT_NAME, room=room))
            return "dispatched"
        except Exception as e:  # noqa: BLE001 - never block a join on this
            log.warning("could not dispatch the agent: %s", e)
            return "unavailable"
        finally:
            await lk.aclose()

    @app.post("/api/agent/summon")
    async def summon(body: TokenBody):
        return {"agent": await ensure_agent(body.room)}

    @app.post("/api/token")
    async def token(body: TokenBody):
        from livekit import api

        s = manager.settings
        identity = f"{_slug(body.name)}-{secrets.token_hex(3)}"
        grant = api.VideoGrants(
            room_join=True, room=body.room, can_publish=True, can_subscribe=True, can_publish_data=True
        )
        jwt = (
            api.AccessToken(s.livekit_api_key, s.livekit_api_secret)
            .with_identity(identity)
            .with_name(body.name[:40] or "guest")
            .with_grants(grant)
            .with_ttl(timedelta(hours=8))
            .to_jwt()
        )
        agent = await ensure_agent(body.room) if manager.settings.has_voice else "no-voice-key"
        return {"token": jwt, "identity": identity, "room": body.room, "agent": agent}

    # ------------------------------------------------------------ sessions
    @app.get("/api/sessions")
    async def list_sessions():
        return [s.model_dump(mode="json") for s in manager.list()]

    @app.get("/api/sessions/{sid}")
    async def get_session(sid: str):
        s = manager.find(sid)
        if not s:
            raise HTTPException(404, "no such session")
        return {
            "session": s.model_dump(mode="json"),
            "events": [e.model_dump(mode="json") for e in manager.recent_events(s.id, 80)],
        }

    @app.post("/api/sessions")
    async def start_session(body: StartBody, request: Request):
        require_host(request)
        try:
            files = manager.media.get(body.attachments)
            s = await manager.start_session(body.cwd, body.prompt, body.by, body.title, files)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return s.model_dump(mode="json")

    @app.get("/api/branches")
    async def branches(cwd: str, request: Request):
        require_host(request)  # any path on this machine can be asked about
        try:
            return await list_branches(cwd)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/workspaces")
    async def new_workspace(body: WorkspaceBody, request: Request):
        require_host(request)
        task = body.prompt.strip()
        try:
            files = manager.media.get(body.attachments)  # before a workspace exists to clean up
            ws = await create_workspace(body.cwd, body.base, body.name, task)
            s = await manager.start_session(ws.path, task, body.by, attachments=files, branch=ws.branch) if task else None
        except (ValueError, OSError) as e:
            raise HTTPException(400, str(e)) from e
        if s and ws.note:
            await manager.note(s.id, ws.note)
        return {"workspace": ws.model_dump(), "session": s.model_dump(mode="json") if s else None}

    @app.post("/api/sessions/{sid}/message")
    async def send(sid: str, body: SendBody, request: Request):
        require_host(request)
        s = manager.find(sid)
        if not s:
            raise HTTPException(404, "no such session")
        try:
            files = manager.media.get(body.attachments)
        except MediaError as e:
            raise HTTPException(400, str(e)) from e
        if body.check and body.text.strip():
            stance, decision = await assess_instruction(jev, s, body.text)
            await manager.record_decision(decision)
            if stance != "proceed":
                return {"forwarded": False, "stance": stance, "decision": decision.model_dump(mode="json")}
        try:
            if body.include_screen:
                files.append(await manager.screen_attachment())
            if not body.text.strip() and not files:
                raise MediaError("nothing to send")
            s = await manager.send(s.id, body.text, body.by, files)
        except MediaError as e:
            raise HTTPException(400, str(e)) from e
        except Exception as e:  # noqa: BLE001
            raise HTTPException(500, f"could not send: {e}") from e
        return {"forwarded": True, "session": s.model_dump(mode="json")}

    @app.post("/api/sessions/{sid}/stop")
    async def stop(sid: str, request: Request):
        require_host(request)
        if not await manager.stop_session(sid):
            raise HTTPException(
                409, "Parley isn't driving that session (it runs in a terminal), so it can't stop it."
            )
        return {"ok": True}

    @app.post("/api/sessions/{sid}/approval")
    async def approval(sid: str, body: ApprovalBody, request: Request):
        require_host(request)
        ok = await manager.resolve_approval(sid, body.approval_id, body.allow, body.by)
        if not ok:
            raise HTTPException(409, "that approval is no longer pending")
        return {"ok": True}

    @app.post("/api/artifacts")
    async def show(body: ShowBody, request: Request):
        if body.kind in ("file", "pr"):
            require_host(request)  # guests see what's shown, but can't pull arbitrary files or pull requests
        try:
            art = await manager.show(body.kind, body.session_id, body.by, body.path, body.number)
        except (KeyError, ValueError) as e:
            raise HTTPException(400, str(e)) from e
        return art.model_dump(mode="json")

    # ------------------------------------------------------------ files and screen
    # Bodies are raw bytes plus a custom header rather than form data: a form can be posted here by any
    # web page the host has open, and would look local. A custom header makes the browser ask first.
    @app.post("/api/media")
    async def upload(request: Request):
        require_host(request)
        name = request.headers.get("x-parley-name")
        if not name:
            raise HTTPException(400, "missing X-Parley-Name")
        if int(request.headers.get("content-length") or 0) > MAX_UPLOAD:
            raise HTTPException(413, f"files can be up to {MAX_UPLOAD // 1024 // 1024} MB")
        try:
            a = await manager.media.save(unquote(name), request.stream())
        except MediaError as e:
            raise HTTPException(400, str(e)) from e
        return a.public()

    @app.get("/api/media/{aid}/preview")
    async def preview(aid: str, request: Request):
        require_host(request)
        a = manager.media.items.get(aid)
        if not a or not a.preview:
            raise HTTPException(404, "no preview")
        return Response(a.preview, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/api/screen")
    async def share_screen(body: ScreenBody, request: Request):
        require_host(request)
        try:
            return await manager.share_screen(body.share_id, body.session_ids, body.by)
        except MediaError as e:
            raise HTTPException(400, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, "no such session") from e

    @app.post("/api/screen/frame")
    async def screen_frame(request: Request):
        """A JPEG, or an empty body to say the screen hasn't changed."""
        require_host(request)
        data = b""
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_FRAME_BYTES:
                raise HTTPException(413, "frame too large")
        try:
            if data:
                data = await asyncio.to_thread(check_frame, data)
        except MediaError as e:
            raise HTTPException(400, str(e)) from e
        try:
            manager.screen.add(request.headers.get("x-parley-share", ""), data)
        except MediaError as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True}

    @app.delete("/api/screen/{share_id}")
    async def stop_screen(share_id: str, request: Request):
        require_host(request)
        if share_id == manager.screen.share_id:  # not a share that has since replaced it
            await manager.stop_screen()
        return {"ok": True}

    @app.get("/api/artifacts/{aid}/assets/{index}")
    async def asset(aid: str, index: int):
        art = next((a for a in manager.artifacts if a.id == aid), None)
        found = asset_file(art, index) if art else None
        if not found:
            raise HTTPException(404, "no such file on screen")
        path, mime = found
        headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
        if mime != "application/pdf":  # browsers won't open a PDF in a sandbox
            headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; media-src 'self'; sandbox"
        return FileResponse(path, media_type=mime, headers=headers)

    @app.post("/api/recaps")
    async def recap(body: RecapBody, request: Request):
        require_host(request)
        r = await manager.add_recap(body.room, body.text)
        return r.model_dump(mode="json")

    @app.post("/api/decisions")
    async def decision(body: DecisionBody, request: Request):
        require_host(request)
        await manager.record_decision(Decision.model_validate(body.decision))
        return {"ok": True}

    @app.post("/api/assess")
    async def assess(body: SendBody, sid: str, request: Request):
        require_host(request)
        s = manager.find(sid)
        if not s:
            raise HTTPException(404, "no such session")
        stance, decision = await assess_instruction(jev, s, body.text)
        await manager.record_decision(decision)
        return {"stance": stance, "decision": decision.model_dump(mode="json")}

    @app.get("/api/snapshot")
    async def snapshot():
        return manager.snapshot()

    @app.get("/api/health")
    async def health():
        return {"ok": True, "sessions": len(manager.sessions), "listeners": hub.listeners}

    # ------------------------------------------------------------ live events
    @app.websocket("/ws")
    async def ws(socket: WebSocket):
        await socket.accept()
        q = hub.subscribe()
        try:
            await socket.send_json({"type": "snapshot", "payload": manager.snapshot()})
            sender = asyncio.create_task(_pump(q, socket))
            while True:
                await socket.receive_text()  # keepalive / ignored
        except WebSocketDisconnect:
            pass
        finally:
            hub.unsubscribe(q)
            with contextlib.suppress(Exception):
                sender.cancel()

    # ------------------------------------------------------------ web app
    dist = REPO_ROOT / "web" / "dist"
    if dist.exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}")
        async def spa(path: str):
            f = dist / path
            if path and f.is_file() and Path(dist) in f.resolve().parents:
                return FileResponse(f)
            return FileResponse(dist / "index.html")
    else:

        @app.get("/")
        async def no_web():
            return JSONResponse(
                {
                    "hint": "The web app isn't built. Run `parley up` (it builds it) or `cd web && npm run dev`."
                }
            )

    return app


async def _pump(q: asyncio.Queue[str], socket: WebSocket) -> None:
    while True:
        msg = await q.get()
        await socket.send_text(msg)


def _slug(name: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")[:24] or "guest"


def _public_livekit_url(url: str, request: Request) -> str:
    """A collaborator on the LAN can't reach 127.0.0.1; hand them the host's address instead."""
    host = request.url.hostname or "127.0.0.1"
    if host not in LOCAL:
        for local in ("127.0.0.1", "localhost"):
            url = url.replace(local, host)
    return url
