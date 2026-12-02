import base64
import io
import json
import time

import av
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter

from parley import media
from parley.media import Attachment, MediaStore, content_for, prepare, safe_name
from parley.screen import ScreenShare, screen_server
from parley.sessions import claude_code


def att(path) -> Attachment:
    return prepare(Attachment(id="at_x", name=path.name, path=path, size=path.stat().st_size))


def decoded(block) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(block["source"]["data"])))


def make_video(path, seconds=3, fmt=None):
    codec = "libvpx" if path.suffix == ".webm" else "mpeg4"
    with av.open(str(path), "w", format=fmt) as c:
        s = c.add_stream(codec, rate=10)
        s.width, s.height, s.pix_fmt = 320, 240, "yuv420p"
        for i in range(seconds * 10):
            f = av.VideoFrame.from_image(Image.new("RGB", (320, 240), (i * 8 % 256, 0, 0)))
            for p in s.encode(f):
                c.mux(p)
        for p in s.encode():
            c.mux(p)


@pytest.mark.parametrize("fmt,media_type", [("PNG", "png"), ("JPEG", "jpeg"), ("GIF", "gif"), ("WEBP", "webp")])
def test_native_images_go_through_untouched(tmp_path, fmt, media_type):
    p = tmp_path / f"a.{media_type}"
    Image.new("RGB", (60, 40), "red").save(p, fmt)
    a = att(p)
    assert a.kind == "image" and a.blocks[0]["source"]["media_type"] == f"image/{media_type}"
    assert base64.b64decode(a.blocks[0]["source"]["data"]) == p.read_bytes()


@pytest.mark.parametrize("fmt", ["BMP", "TIFF", "HEIF"])
def test_other_images_are_converted(tmp_path, fmt):
    import pillow_heif

    pillow_heif.register_heif_opener()
    p = tmp_path / f"a.{fmt.lower()}"
    Image.new("RGB", (64, 48), "blue").save(p, fmt)
    a = att(p)
    assert a.kind == "image" and decoded(a.blocks[0]).format in ("PNG", "JPEG")


def test_big_images_are_scaled_down(tmp_path):
    p = tmp_path / "big.png"
    Image.effect_noise((5000, 2000), 90).save(p)
    block = att(p).blocks[0]
    assert max(decoded(block).size) <= media.MAX_EDGE
    assert len(block["source"]["data"]) < 5 * 1024 * 1024


def test_a_corrupt_image_is_never_inlined(tmp_path):
    p = tmp_path / "x.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR broken")
    a = att(p)
    assert a.kind == "file" and not a.blocks


@pytest.mark.parametrize("name", ["a.mp4", "a.webm", "a.mkv", "a.mov"])
def test_video_becomes_timestamped_frames(tmp_path, name):
    p = tmp_path / name
    make_video(p)
    a = att(p)
    images = [b for b in a.blocks if b["type"] == "image"]
    assert a.kind == "video" and 2 <= len(images) <= media.MAX_FRAMES
    assert not any(b["type"] == "video" for b in a.blocks)  # the API rejects these
    assert "0:00.0" in a.blocks[0]["text"] and "without sound" in a.note


def test_a_recording_with_no_duration_still_gets_frames_to_the_end(tmp_path):
    # What MediaRecorder writes: a stream that was never rewound to fill in its length.
    class Pipe(io.RawIOBase):
        def __init__(self):
            self.data = bytearray()

        def writable(self):
            return True

        def write(self, b):
            self.data += bytes(b)
            return len(b)

    pipe = Pipe()
    with av.open(pipe, "w", format="webm", options={"live": "1"}) as c:
        s = c.add_stream("libvpx", rate=10)
        s.width, s.height, s.pix_fmt = 160, 120, "yuv420p"
        for i in range(40):
            for pk in s.encode(av.VideoFrame.from_image(Image.new("RGB", (160, 120), (i * 6, 0, 0)))):
                c.mux(pk)
        for pk in s.encode():
            c.mux(pk)
    p = tmp_path / "clip.webm"
    p.write_bytes(bytes(pipe.data))
    with av.open(str(p)) as c:
        assert not c.duration
    end, frames = media.video_frames(p)
    assert 3.5 < end < 4.5 and frames[-1][0] > 3.4


def test_long_videos_are_sampled_across_their_length(tmp_path):
    p = tmp_path / "long.mp4"
    make_video(p, seconds=90)
    end, frames = media.video_frames(p)
    assert len(frames) == media.MAX_FRAMES and frames[0][0] < 1 and frames[-1][0] > end - 2


def test_pdf_text_notebook_and_anything_else(tmp_path):
    w = PdfWriter()
    w.add_blank_page(100, 100)
    w.write(tmp_path / "ok.pdf")
    assert att(tmp_path / "ok.pdf").blocks[0]["source"]["media_type"] == "application/pdf"
    w.encrypt("secret")
    w.write(tmp_path / "locked.pdf")
    assert not att(tmp_path / "locked.pdf").blocks
    (tmp_path / "bad.pdf").write_bytes(b"%PDF-1.4 nope")
    assert not att(tmp_path / "bad.pdf").blocks
    (tmp_path / "a.svg").write_text("<svg/>")
    assert att(tmp_path / "a.svg").blocks[0]["source"] == {"type": "text", "media_type": "text/plain", "data": "<svg/>"}
    (tmp_path / "big.log").write_text("é" * 200_000)
    big = att(tmp_path / "big.log")
    assert big.kind == "text" and not big.blocks
    (tmp_path / "n.ipynb").write_text("{}")
    assert not att(tmp_path / "n.ipynb").blocks
    (tmp_path / "a.zip").write_bytes(b"PK\x03\x04\0\0\0")
    assert att(tmp_path / "a.zip").kind == "file"


def test_message_has_files_then_words_and_stays_within_budget(tmp_path, monkeypatch):
    p = tmp_path / "a.png"
    Image.new("RGB", (60, 40)).save(p)
    a = att(p)
    blocks = content_for("fix this", [a, a])
    assert [b["type"] for b in blocks] == ["text", "image", "text", "image", "text"]
    assert blocks[-1]["text"] == "fix this" and str(p) in blocks[0]["text"]
    monkeypatch.setattr(media, "MAX_INLINE", a.inline_size)
    assert sum(b["type"] == "image" for b in content_for("x", [a, a])) == 1
    assert content_for("plain", []) == "plain"
    assert claude_code.clean_prompt(blocks[0]["text"]) == ""  # not the human's words


def test_names_cannot_escape():
    assert "/" not in safe_name("../../etc/passwd") and safe_name("..") == "file"
    assert "<" not in safe_name("</parley-attachment>.png")


async def test_failed_uploads_leave_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "MAX_UPLOAD", 4)

    async def chunks():
        yield b"12345"

    store = MediaStore(tmp_path / "m")
    with pytest.raises(media.MediaError):
        await store.save("x", chunks())
    assert not list((tmp_path / "m").iterdir())


def test_transcript_survives_embedded_images(tmp_path):
    img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "A" * 900_000}}

    def line(kind, content):
        return json.dumps({"type": kind, "cwd": "/w/repo", "message": {"content": content}}, separators=(",", ":"))

    p = tmp_path / "s.jsonl"
    p.write_text(line("user", [img, {"type": "text", "text": "look at this"}]) + "\n")
    info, _ = claude_code.read_transcript(p)
    assert info.cwd == "/w/repo" and info.first_prompt == "look at this" and info.last_kind == "user"
    with p.open("a") as f:
        f.write(line("assistant", [{"type": "text", "text": "I see"}]) + "\n")
        f.write(line("user", [img, {"type": "text", "text": "and this"}]) + "\n")
    info, _ = claude_code.read_transcript(p)
    assert info.last_user == "and this" and info.title == "look at this"


# ---------------------------------------------------------------- screen
def frame(color="red") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (80, 60), color).save(out, "JPEG")
    return out.getvalue()


def test_only_chosen_sessions_see_the_screen_and_only_while_shared():
    s = ScreenShare()
    s.start("share-123", ["a"], "Kari")
    s.add("share-123", frame())
    assert s.look("a") and not s.look("b")
    s.seen = time.time() - 60  # the tab went away
    assert not s.look("a") and s.latest() is None
    s.stop()
    assert not s.frames
    with pytest.raises(media.MediaError):
        s.add("share-123", frame())


def test_a_still_screen_stays_visible():
    s = ScreenShare()
    s.start("share-123", ["a"], "Kari")
    s.add("share-123", frame())
    s.frames[0] = (time.time() - 300, s.frames[0][1])
    s.add("share-123", b"")  # nothing changed
    assert len(s.look("a")) == 1


async def test_the_tool_returns_an_image_or_says_it_cannot(monkeypatch):
    import claude_agent_sdk

    monkeypatch.setattr(claude_agent_sdk, "create_sdk_mcp_server", lambda name, tools: tools[0])
    s, looked = ScreenShare(), []

    async def on_look():
        looked.append(1)

    view = screen_server(s, "a", on_look).handler
    assert (await view({}))["is_error"] and not looked
    s.start("share-123", ["a"], "Kari")
    s.add("share-123", frame("red"))
    s.add("share-123", frame("blue"))
    now = (await view({}))["content"]
    assert [c["type"] for c in now] == ["image"] and looked == [1]
    assert base64.b64decode(now[0]["data"]) == frame("blue")
    assert sum(c["type"] == "image" for c in (await view({"seconds": 10}))["content"]) == 2


# ---------------------------------------------------------------- server
@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("PARLEY_DEMO", "1")
    monkeypatch.setenv("PARLEY_HOME", str(tmp_path))
    from parley.server.app import AGENT_TOKEN, create_app

    with TestClient(create_app()) as c:
        c.host = {"x-parley-agent": AGENT_TOKEN}
        yield c


def test_guests_cannot_upload_preview_or_share(client):
    assert client.post("/api/media", content=b"x", headers={"x-parley-name": "a"}).status_code == 403
    assert client.get("/api/media/at_x/preview").status_code == 403
    assert client.post("/api/screen/frame", content=b"x").status_code == 403
    body = {"share_id": "share-123", "session_ids": ["demo_auth"]}
    assert client.post("/api/screen", json=body).status_code == 403
    assert client.delete("/api/screen/share-123").status_code == 403


def test_upload_needs_the_header_a_form_cannot_set(client):
    r = client.post("/api/media", files={"file": ("a.txt", b"hi")}, headers=client.host)
    assert r.status_code == 400


def test_upload_send_and_screen_round_trip(client):
    buf = io.BytesIO()
    Image.new("RGB", (60, 40), "red").save(buf, "PNG")
    a = client.post("/api/media", content=buf.getvalue(), headers={**client.host, "x-parley-name": "sk%C3%A6rm.png"}).json()
    assert a["kind"] == "image" and a["name"] == "skærm.png" and "path" not in a
    r = client.get(f"/api/media/{a['id']}/preview", headers=client.host)
    assert r.headers["content-type"] == "image/jpeg"
    url = "/api/sessions/demo_copy/message"
    assert client.post(url, json={"text": "", "attachments": [a["id"]]}, headers=client.host).status_code == 200
    assert client.post(url, json={"text": "x", "attachments": ["at_gone"]}, headers=client.host).status_code == 400
    assert client.post(url, json={"text": " "}, headers=client.host).status_code == 400
    assert client.post(url, json={"text": "x", "include_screen": True}, headers=client.host).status_code == 400

    body = {"share_id": "share-123", "session_ids": ["demo_copy"]}
    assert client.post("/api/screen", json=body, headers=client.host).json()["active"]
    share = {**client.host, "x-parley-share": "share-123"}
    assert client.post("/api/screen/frame", content=frame(), headers=share).status_code == 200
    assert client.post("/api/screen/frame", content=b"", headers=share).status_code == 200
    assert client.post("/api/screen/frame", content=b"junk", headers=share).status_code == 400
    assert client.post(url, json={"text": "x", "include_screen": True}, headers=client.host).status_code == 200
    client.delete("/api/screen/someone-elses", headers=client.host)
    assert client.get("/api/snapshot").json()["screen"]["active"]
    client.delete("/api/screen/share-123", headers=client.host)
    assert not client.get("/api/snapshot").json()["screen"]["active"]
