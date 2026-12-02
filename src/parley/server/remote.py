"""Reaching Parley from somewhere other than this machine: your phone.

A phone needs three things the desktop gets for free:

* **https**, or the browser won't open the microphone. A tunnel (or Tailscale)
  in front of the server provides it.
* **One address.** The phone can't reach LiveKit on 127.0.0.1:7880, so the
  server relays LiveKit's signalling (`/rtc`) on its own origin. Audio itself
  still flows straight to LiveKit's media ports over the LAN (or the tailnet).
* **A way to be the host from far away.** Requests that arrive through a
  tunnel come from 127.0.0.1 like local ones, but they are not local. They get
  nothing until the device is paired: the host opens a one-time pairing link
  (a QR code on the desktop or in the terminal), and that device keeps a
  cookie that makes it the host.

What counts as local: a request from this machine's loopback address, for a
local host name, that carries no forwarding headers. Anything a reverse proxy
or tunnel relays has at least one of those, so it never passes as local.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import secrets
import time
from pathlib import Path

from starlette.requests import HTTPConnection
from starlette.websockets import WebSocket, WebSocketDisconnect

log = logging.getLogger("parley.remote")

LOCAL = {"127.0.0.1", "::1", "localhost"}
COOKIE = "parley_device"
DEVICE_HEADER = "x-parley-device"
PAIR_TTL_S = 10 * 60
# Headers a reverse proxy or tunnel adds. cloudflared sets the first four, Tailscale the last.
FORWARD_HEADERS = ("x-forwarded-for", "forwarded", "cf-connecting-ip", "x-real-ip", "tailscale-user-login")


def _client(conn: HTTPConnection) -> str:
    return conn.client.host if conn.client else ""


def direct_local(conn: HTTPConnection) -> bool:
    """Typed into a browser on this machine (or a script on it), not relayed from elsewhere."""
    if _client(conn) not in LOCAL:
        return False
    if any(h in conn.headers for h in FORWARD_HEADERS):
        return False
    return (conn.url.hostname or "") in LOCAL


def relayed(conn: HTTPConnection) -> bool:
    """Arrived through a tunnel or reverse proxy.

    Uvicorn runs with --no-proxy-headers, so a tunnel's requests show up from
    loopback. Any forwarding header counts too, in case something in front
    rewrote the client address: a LAN guest has no reason to send one.
    """
    if any(h in conn.headers for h in FORWARD_HEADERS):
        return True
    return _client(conn) in LOCAL and not direct_local(conn)


def is_https(conn: HTTPConnection) -> bool:
    proto = conn.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    return (proto or conn.url.scheme) in ("https", "wss")


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _device_name(user_agent: str) -> str:
    ua = user_agent.lower()
    for key, name in (
        ("iphone", "iPhone"),
        ("ipad", "iPad"),
        ("android", "Android phone"),
        ("macintosh", "Mac"),
    ):
        if key in ua:
            return name
    return "device"


class Devices:
    """Paired devices, kept as hashes in ~/.parley/devices.json so a copied file can't sign anyone in."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._codes: dict[str, float] = {}  # one-time pairing codes -> expiry
        self._known: dict[str, dict] = self._load()

    def _load(self) -> dict[str, dict]:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._known, indent=2))
        tmp.chmod(0o600)
        tmp.replace(self.path)

    # ---------------------------------------------------------------- pairing
    def new_code(self) -> str:
        now = time.time()
        self._codes = {c: exp for c, exp in self._codes.items() if exp > now}
        code = secrets.token_urlsafe(18)
        self._codes[code] = now + PAIR_TTL_S
        return code

    def redeem(self, code: str, user_agent: str = "") -> str | None:
        """Trade a pairing code (once, before it expires) for a device token."""
        exp = self._codes.pop(code, 0)
        if exp < time.time():
            return None
        return self._add(_device_name(user_agent))

    def _add(self, name: str) -> str:
        token = secrets.token_urlsafe(32)
        self._known[_digest(token)] = {"name": name, "paired_at": int(time.time())}
        self._save()
        return token

    # ---------------------------------------------------------------- the Home Screen
    # On iPhone, an app added to the Home Screen keeps its own cookies, apart from Safari's, so it
    # starts unpaired. A paired device's manifest therefore starts the app at an install link that
    # pairs it. The link only goes to a device that is already paired, and `forget_all` ends it.
    def install_link(self, conn: HTTPConnection) -> str | None:
        rec = self._known.get(_digest(self.token_of(conn)))
        if rec is None:
            return None
        token = secrets.token_urlsafe(24)
        rec["installs"] = [*rec.get("installs", [])[-4:], _digest(token)]  # the last few stay valid
        self._save()
        return f"/api/pair/install/{token}"

    def redeem_install(self, token: str) -> str | None:
        d = _digest(token)
        rec = next((r for r in list(self._known.values()) if d in r.get("installs", [])), None)
        return self._add(f"{rec['name']} (Home Screen)") if rec else None

    # ---------------------------------------------------------------- checking
    def token_of(self, conn: HTTPConnection) -> str:
        return conn.cookies.get(COOKIE) or conn.headers.get(DEVICE_HEADER, "")

    def paired(self, conn: HTTPConnection) -> bool:
        token = self.token_of(conn)
        return bool(token) and _digest(token) in self._known

    def list(self) -> list[dict]:
        return [{"name": r["name"], "paired_at": r["paired_at"]} for r in self._known.values()]

    def forget_all(self) -> int:
        n = len(self._known)
        self._known = {}
        self._codes = {}
        self._save()
        return n


# -------------------------------------------------------------------- LiveKit relay
def public_livekit_url(livekit_url: str, local_livekit: bool, conn: HTTPConnection) -> str:
    """The LiveKit address to hand this browser.

    On this machine: LiveKit itself. Anywhere else, when LiveKit runs here: this
    server's own origin, which relays signalling to it (see `relay_rtc`). LiveKit
    Cloud is reachable from anywhere, so it is handed out unchanged.
    """
    if direct_local(conn) or not local_livekit:
        return livekit_url
    host = conn.headers.get("x-forwarded-host") or conn.headers.get("host") or ""
    return f"{'wss' if is_https(conn) else 'ws'}://{host}"


async def relay_rtc(ws: WebSocket, upstream: str) -> None:
    """Relay one LiveKit signalling connection, message for message, both ways."""
    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidStatus, WebSocketException

    url = upstream.rstrip("/") + ws.url.path + (f"?{ws.url.query}" if ws.url.query else "")
    try:
        up = await connect(url, max_size=None, open_timeout=10, ping_interval=None)
    except InvalidStatus as e:
        # LiveKit refused (bad token, no such room). The client asks /rtc/validate for the reason.
        log.info("LiveKit refused a relayed call: %s", e.response.status_code)
        await ws.close(code=1008)
        return
    except (TimeoutError, OSError, WebSocketException) as e:
        log.warning("LiveKit unreachable for a relayed call: %s", e)
        await ws.close(code=1011)
        return
    await ws.accept()

    async def down() -> None:  # LiveKit -> browser
        async for msg in up:
            if isinstance(msg, bytes):
                await ws.send_bytes(msg)
            else:
                await ws.send_text(msg)

    async def upward() -> None:  # browser -> LiveKit
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("bytes") is not None:
                await up.send(msg["bytes"])
            elif msg.get("text") is not None:
                await up.send(msg["text"])

    tasks = [asyncio.create_task(down()), asyncio.create_task(upward())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        for t in tasks:
            t.cancel()
        with contextlib.suppress(Exception):
            await up.close()
        with contextlib.suppress(Exception):
            await ws.close()
