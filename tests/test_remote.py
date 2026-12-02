"""Reaching Parley from a phone: tunnelled requests get nothing until the device is paired."""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

TUNNEL = {"x-forwarded-for": "203.0.113.9", "cf-connecting-ip": "203.0.113.9", "x-forwarded-proto": "https"}
PUBLIC = "https://quiet-otter.trycloudflare.com"


@pytest.fixture()
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("PARLEY_DEMO", "1")
    monkeypatch.setenv("PARLEY_HOME", str(tmp_path))
    monkeypatch.setenv("PARLEY_PUBLIC_URL", PUBLIC)
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    from parley.server.app import create_app

    return create_app()


def local(app):
    """A browser on the host machine."""
    return TestClient(app, base_url="http://127.0.0.1:7600", client=("127.0.0.1", 50000))


def tunnel(app):
    """A phone coming through cloudflared, which runs on the host and connects from loopback."""
    return TestClient(
        app, base_url="https://quiet-otter.trycloudflare.com", client=("127.0.0.1", 50001), headers=TUNNEL
    )


def test_the_host_machine_is_the_host(app):
    with local(app) as c:
        cfg = c.get("/api/config").json()
        assert cfg["is_host"] and cfg["can_pair"]
        assert cfg["livekit_url"] == "ws://127.0.0.1:7880"
        assert cfg["public_url"] == PUBLIC


def test_tunnelled_requests_get_nothing_unpaired(app):
    with tunnel(app) as c:
        r = c.get("/api/config")
        assert r.status_code == 401 and r.json()["pair"] is True
        assert c.get("/api/sessions").status_code == 401
        assert c.post("/api/sessions/demo_auth/message", json={"text": "hi"}).status_code == 401
        assert c.get("/rtc/validate").status_code == 401
        with pytest.raises(WebSocketDisconnect), c.websocket_connect("/ws"):
            pass
        # Only the host machine can make pairing links.
        assert c.post("/api/pair", json={}).status_code in (401, 403)


def test_loopback_without_forwarding_headers_but_a_public_host_is_not_local(app):
    # A proxy that strips forwarding headers still can't pass as local: the Host name gives it away.
    c = TestClient(app, base_url=PUBLIC, client=("127.0.0.1", 50002))
    with c:
        assert c.get("/api/config").status_code == 401


def test_pairing_makes_the_phone_a_host_once(app):
    with local(app) as host, tunnel(app) as phone:
        pair = host.post("/api/pair", json={}).json()
        assert pair["url"].startswith(PUBLIC + "/api/pair/")
        assert "<svg" in pair["qr_svg"]
        path = pair["url"][len(PUBLIC) :]

        r = phone.get(path, follow_redirects=False)
        assert r.status_code == 303
        cookie = r.headers["set-cookie"]
        assert "HttpOnly" in cookie and "Secure" in cookie and "samesite=lax" in cookie.lower()

        cfg = phone.get("/api/config").json()
        assert cfg["is_host"] is True and cfg["can_pair"] is False
        # LiveKit is relayed through this origin, over wss.
        assert cfg["livekit_url"] == "wss://quiet-otter.trycloudflare.com"
        assert (
            phone.post(
                "/api/sessions/demo_copy/message", json={"text": "add a test", "check": False}
            ).status_code
            == 200
        )
        # The test client won't put a Secure cookie on ws://; a browser does on wss://.
        token = phone.cookies["parley_device"]
        with phone.websocket_connect("/ws", headers={"cookie": f"parley_device={token}"}) as ws:
            assert ws.receive_json()["type"] == "snapshot"

        # The link works once. A used one lands on the app, which says it expired.
        other = tunnel(app)
        r = other.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/?pair=expired"
        assert "set-cookie" not in r.headers
        assert other.get("/api/config").status_code == 401


def test_cross_site_posts_are_refused_even_with_the_cookie(app):
    with local(app) as host, tunnel(app) as phone:
        code = host.post("/api/pair", json={}).json()["code"]
        phone.get(f"/api/pair/{code}")
        r = phone.post(
            "/api/sessions/demo_copy/message",
            json={"text": "x", "check": False},
            headers={"origin": "https://evil.example"},
        )
        assert r.status_code == 403


def test_forgetting_devices_unpairs_them(app):
    with local(app) as host, tunnel(app) as phone:
        phone.get(f"/api/pair/{host.post('/api/pair', json={}).json()['code']}")
        assert phone.get("/api/config").status_code == 200
        assert phone.post("/api/devices/forget", json={}).status_code == 403
        assert host.post("/api/devices/forget", json={}).json()["forgotten"] == 1
        assert phone.get("/api/config").status_code == 401


def test_lan_guests_still_join_as_guests(app):
    # --share: a laptop on the LAN connects directly, not through a tunnel.
    c = TestClient(app, base_url="http://192.168.1.20:7600", client=("192.168.1.31", 50003))
    with c:
        cfg = c.get("/api/config").json()
        assert cfg["is_host"] is False
        assert cfg["livekit_url"] == "ws://192.168.1.20:7600"  # relayed, so LiveKit stays on loopback
        assert c.post("/api/sessions/demo_auth/message", json={"text": "x"}).status_code == 403


def test_forwarding_headers_mark_a_request_relayed_whatever_the_peer(app):
    # If something in front rewrote the peer to the phone's public address, it is still not a LAN guest.
    c = TestClient(app, base_url=PUBLIC, client=("203.0.113.9", 50004), headers=TUNNEL)
    with c:
        assert c.get("/api/config").status_code == 401


def test_a_home_screen_app_pairs_itself_from_a_paired_phones_manifest(app):
    with local(app) as host, tunnel(app) as phone:
        # Unpaired, the manifest starts at the page that asks you to pair.
        assert phone.get("/manifest.webmanifest").json()["start_url"] == "/"
        phone.get(f"/api/pair/{host.post('/api/pair', json={}).json()['code']}")
        m = phone.get("/manifest.webmanifest")
        assert m.headers["cache-control"] == "no-store, private"
        start = m.json()["start_url"]
        assert start.startswith("/api/pair/install/")

        # The Home Screen app has its own, empty cookie jar.
        home_screen = tunnel(app)
        assert home_screen.get("/api/config").status_code == 401
        r = home_screen.get(start, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/"
        assert home_screen.get("/api/config").json()["is_host"] is True
        assert [d["name"] for d in host.get("/api/devices").json()] == ["device", "device (Home Screen)"]

        # Unpairing ends it, install links included.
        host.post("/api/devices/forget", json={})
        again = tunnel(app)
        assert again.get(start, follow_redirects=False).headers["location"] == "/?pair=expired"
        assert again.get("/api/config").status_code == 401


def test_the_host_machine_gets_a_plain_manifest(app):
    with local(app) as host:
        assert host.get("/manifest.webmanifest").json()["start_url"] == "/"
