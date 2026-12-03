"""The Parley HTTP + WebSocket server.

Everything that can change code on this machine (starting a session, steering
one, approving a tool call) is host-only by default: it must come from this
machine, or from a device the host paired (their phone), not from a
collaborator on the share link. Collaborators can listen, talk to the voice
agent and watch; the agent itself runs on the host.

Requests relayed by a tunnel or reverse proxy (how a phone reaches Parley over
https) get nothing at all until their device is paired. See `remote.py`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.requests import HTTPConnection

from .. import __version__
from ..artifacts import asset_file
from ..config import HOME_DIR, REPO_ROOT, load_settings, save_user_keys
from ..jev.client import JevClient
from ..jev.decisions import assess_instruction
from ..pulls import GhError, merge_pr
from ..sessions.manager import SessionManager
from ..sessions.models import Decision
from ..workspaces import create_workspace, list_branches
from . import remote
from .hub import Hub

log = logging.getLogger("parley.server")
AGENT_TOKEN = secrets.token_urlsafe(24)  # shared with the agent process via env
AGENT_NAME = "parley"  # the worker registers under this name; dispatch is explicit


class MemoryBody(BaseModel):
    kind: Literal["told", "decided"]
    text: str = Field(min_length=1, max_length=600)
    key: str = ""
    by: str = ""


class SendBody(BaseModel):
    text: str
    by: str = "you"
    check: bool = False  # run the instruction check before forwarding


class StartBody(BaseModel):
    cwd: str
    prompt: str
    title: str | None = None
    by: str = "you"


class WorkspaceBody(BaseModel):
    cwd: str  # anywhere in the repository
    base: str = ""  # the branch to start from; empty = the repository's default branch
    name: str = ""
    prompt: str = ""  # with a task, a session starts in the new workspace
    by: str = "you"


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


class MergeBody(BaseModel):
    by: str = "you"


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
    devices = remote.Devices(Path(os.environ.get("PARLEY_HOME") or HOME_DIR) / "devices.json")
    app.state.manager = manager
    app.state.settings = settings
    app.state.devices = devices

    def is_host(conn: HTTPConnection) -> bool:
        if conn.headers.get("x-parley-agent") == AGENT_TOKEN:
            return True
        return remote.direct_local(conn) or devices.paired(conn)

    def allowed(conn: HTTPConnection) -> bool:
        """Relayed requests (a tunnel) need a paired device; a guest on the LAN share link doesn't."""
        return is_host(conn) or not remote.relayed(conn)

    def require_host(request: Request) -> None:
        if not is_host(request):
            raise HTTPException(403, "Only the host can do that. Ask them on the call.")

    @app.middleware("http")
    async def gate(request: Request, call_next):
        path = request.url.path
        guarded = path.startswith("/api/") and not path.startswith("/api/pair/") or path.startswith("/rtc")
        if guarded and not allowed(request):
            return JSONResponse(
                {
                    "detail": "This device isn't paired. Open the pairing link from the host's screen.",
                    "pair": True,
                },
                status_code=401,
            )
        if guarded and request.method not in ("GET", "HEAD") and not _same_origin(request):
            return JSONResponse({"detail": "Cross-site request refused."}, status_code=403)
        return await call_next(request)

    # ------------------------------------------------------------ config
    @app.get("/api/config")
    async def config(request: Request):
        s = manager.settings
        return {
            "version": __version__,
            "livekit_url": remote.public_livekit_url(s.livekit_url, s.livekit_is_local, request),
            "has_voice": s.has_voice,
            "has_jev": s.has_jev,
            "has_viktor": s.has_viktor,
            "demo": s.demo,
            "stance": s.stance,
            "permission_mode": s.permission_mode,
            "voice_model": s.voice_model,
            "is_host": is_host(request),
            "public_url": os.environ.get("PARLEY_PUBLIC_URL", ""),
            "can_pair": remote.direct_local(request),
            "build": _build_id(),
        }

    # ------------------------------------------------------------ pairing a phone
    @app.post("/api/pair")
    async def new_pairing(request: Request):
        """A one-time link that makes the device that opens it a host. Only from this machine."""
        if not remote.direct_local(request):
            raise HTTPException(403, "Pair new devices from the host machine.")
        base = os.environ.get("PARLEY_PUBLIC_URL", "").rstrip("/")
        code = devices.new_code()
        url = f"{base}/api/pair/{code}" if base else ""
        return {
            "url": url,
            "code": code,
            "expires_in": remote.PAIR_TTL_S,
            "qr_svg": _qr_svg(url) if url else "",
        }

    @app.get("/api/pair/{code}")
    async def redeem_pairing(code: str, request: Request):
        if devices.paired(request):  # scanned again on a phone that's already paired
            return RedirectResponse("/", status_code=303)
        return _paired(request, devices.redeem(code, request.headers.get("user-agent", "")))

    def _paired(request: Request, token: str | None) -> RedirectResponse:
        if not token:
            # A page, not an error body: this is opened by a phone's camera. The app says what happened.
            return RedirectResponse("/?pair=expired", status_code=303)
        res = RedirectResponse("/", status_code=303)
        res.set_cookie(
            remote.COOKIE,
            token,
            max_age=60 * 60 * 24 * 365,
            httponly=True,
            samesite="lax",
            secure=remote.is_https(request),
        )
        return res

    @app.get("/api/devices")
    async def list_devices(request: Request):
        require_host(request)
        return devices.list()

    @app.post("/api/devices/forget")
    async def forget_devices(request: Request):
        if not remote.direct_local(request):
            raise HTTPException(403, "Unpair devices from the host machine.")
        return {"forgotten": devices.forget_all()}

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
            "brief": manager.brief(s),
        }

    @app.get("/api/sessions/{sid}/context")
    async def session_context(sid: str, request: Request, part: str = "thread", path: str = ""):
        require_host(request)  # transcripts, diffs and files: only for the voice agent on this machine
        s = manager.find(sid)
        if not s:
            raise HTTPException(404, "no such session")
        try:
            text = await manager.context(s.id, part, path)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"session": s.model_dump(mode="json"), "text": text}

    @app.get("/api/memory")
    async def memory(request: Request):
        """What the human already heard and decided, per session, for the voice agent."""
        require_host(request)
        m = manager.memory
        return {"told_keys": m.told_keys(), "lines": {sid: m.line(sid) for sid in m.data}}

    @app.post("/api/sessions/{sid}/memory")
    async def remember(sid: str, body: MemoryBody, request: Request):
        require_host(request)
        s = manager.find(sid)
        if not s:
            raise HTTPException(404, "no such session")
        if body.kind == "told":
            manager.memory.told(s.id, body.text, body.key)
        else:
            manager.memory.decided(s.id, body.text, body.by)
        return {"ok": True, "session_id": s.id}

    @app.post("/api/sessions")
    async def start_session(body: StartBody, request: Request):
        require_host(request)
        try:
            s = await manager.start_session(body.cwd, body.prompt, body.by, body.title)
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
            ws = await create_workspace(body.cwd, body.base, body.name, task)
            s = await manager.start_session(ws.path, task, body.by, branch=ws.branch) if task else None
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
        if body.check:
            stance, decision = await assess_instruction(jev, s, body.text)
            await manager.record_decision(decision)
            if stance != "proceed":
                return {"forwarded": False, "stance": stance, "decision": decision.model_dump(mode="json")}
        try:
            s = await manager.send(s.id, body.text, body.by)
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

    @app.post("/api/artifacts/{aid}/merge")
    async def merge(aid: str, body: MergeBody, request: Request):
        """Merge the pull request on screen. A person's call: the host taps Merge; the agent can't."""
        if request.headers.get("x-parley-agent") == AGENT_TOKEN:
            raise HTTPException(403, "Merging is a person's call. Ask them to tap Merge on the pull request.")
        require_host(request)
        art = next((a for a in manager.artifacts if a.id == aid), None)
        s = manager.find(art.session_id) if art and art.session_id else None
        if not art or not art.pr or not s:
            raise HTTPException(404, "That pull request isn't on screen any more. Show it again.")
        number = int(art.pr["number"])
        try:
            base = await merge_pr(s, number)
        except GhError as e:
            raise HTTPException(409, str(e)) from e
        log.info("%s merged #%s into %s", body.by, number, base)
        await manager.note(s.id, f"{body.by} merged pull request #{number} into {base}.")
        with contextlib.suppress(Exception):  # the merge happened; a refreshed view is a bonus
            await manager.show("pr", s.id, body.by, number=number)
        return {"merged": True, "number": number, "base": base}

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
        if not allowed(socket):
            await socket.close(code=1008)
            return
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

    # ------------------------------------------------------------ LiveKit, relayed
    # A phone can't reach LiveKit on this machine's loopback, so its signalling
    # comes through here, on the same https origin as the app. Audio goes direct.
    async def rtc(socket: WebSocket):
        if not allowed(socket) or not manager.settings.livekit_is_local:
            await socket.close(code=1008)
            return
        await remote.relay_rtc(socket, manager.settings.livekit_url)

    async def rtc_validate(request: Request):
        import httpx

        s = manager.settings
        if not s.livekit_is_local:
            raise HTTPException(404)
        base = s.livekit_url.replace("ws://", "http://").replace("wss://", "https://").rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=10) as http:
                r = await http.get(base + request.url.path, params=request.query_params)
        except httpx.HTTPError:
            return Response("LiveKit isn't running on the host.", status_code=503, media_type="text/plain")
        return Response(r.content, status_code=r.status_code, media_type=r.headers.get("content-type"))

    for prefix in ("/rtc", "/rtc/v1"):
        app.add_api_websocket_route(prefix, rtc)
        app.add_api_route(prefix + "/validate", rtc_validate, methods=["GET"])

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


def _build_id() -> str:
    """Changes whenever the web app is rebuilt (a merge with --follow), so open pages can offer to reload."""
    try:
        return str((REPO_ROOT / "web" / "dist" / "index.html").stat().st_mtime_ns)
    except OSError:
        return ""


def _same_origin(request: Request) -> bool:
    """Browsers send Origin on cross-site POSTs; refuse those even if a cookie came along."""
    origin = request.headers.get("origin")
    if not origin:
        return True
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    return origin.split("://", 1)[-1] == host


def _qr_svg(text: str) -> str:
    import segno

    return segno.make(text, error="m").svg_inline(scale=6, border=2, dark="#000", light="#fff")
