import json
import os
import subprocess
import sys
import time
from unittest import mock

import pytest

from parley import tunnel

ADDRESS = "https://parley.example.com"
TOKEN = "eyJhIjoiZmFrZSJ9-not-a-real-token"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """No real keys file, no tunnel from the shell this runs in."""
    from parley import cli, config

    keys = tmp_path / "keys.env"
    monkeypatch.setattr(config, "USER_ENV", keys)
    monkeypatch.setattr(config, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(cli, "HOME_DIR", tmp_path)
    with mock.patch.dict(os.environ):  # phone_address() sets PARLEY_PUBLIC_URL for the server: undo it after
        for name in ("PARLEY_PUBLIC_URL", "PARLEY_TUNNEL_TOKEN", "PARLEY_PHONE", tunnel.ENV_PID, tunnel.ENV_URL):
            os.environ.pop(name, None)
        yield keys


@pytest.fixture
def fake_cloudflared(monkeypatch, tmp_path):
    """A cloudflared that records how it was started, then acts out FAKE_CF: ok, refused or invalid."""
    bin_dir, record = tmp_path / "bin", tmp_path / "cloudflared.json"
    bin_dir.mkdir()
    script = bin_dir / "cloudflared"
    script.write_text(
        f"""#!{sys.executable}
import json, os, sys, time
open({str(record)!r}, "w").write(json.dumps({{"argv": sys.argv[1:], "token": os.environ.get("TUNNEL_TOKEN")}}))
mode = os.environ.get("FAKE_CF", "ok")
if mode == "invalid":
    print("Provided Tunnel token is not valid.", flush=True)
    sys.exit(255)
if mode == "refused":
    print('ERR Register tunnel error from server side error="Failed to get tunnel" connIndex=0', flush=True)
else:
    print("INF Registered tunnel connection connIndex=0 protocol=quic", flush=True)
time.sleep(60)
"""
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return lambda: json.loads(record.read_text())


def test_a_restart_adopts_the_running_tunnel(monkeypatch):
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        monkeypatch.setenv(tunnel.ENV_PID, str(proc.pid))
        monkeypatch.setenv(tunnel.ENV_URL, "https://quiet-otter.trycloudflare.com")
        assert tunnel.adopt() == (proc.pid, "https://quiet-otter.trycloudflare.com")
        tunnel.stop(proc.pid)
        proc.wait(timeout=5)
        assert tunnel.adopt() is None
    finally:
        proc.kill()


def test_a_dead_tunnel_is_not_adopted(monkeypatch):
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    monkeypatch.setenv(tunnel.ENV_PID, str(proc.pid))
    monkeypatch.setenv(tunnel.ENV_URL, "https://quiet-otter.trycloudflare.com")
    assert tunnel.adopt() is None


def test_phone_mode_can_come_from_the_keys_file_or_the_environment(monkeypatch, tmp_path):
    from parley import config

    keys = tmp_path / ".env"
    monkeypatch.setattr(config, "USER_ENV", keys)
    monkeypatch.delenv("PARLEY_PHONE", raising=False)
    assert config.load_settings().phone is False
    keys.write_text("PARLEY_PHONE=1\n")  # how a running `--follow` copy turns it on at its next restart
    assert config.load_settings().phone is True
    keys.write_text("")
    monkeypatch.setenv("PARLEY_PHONE", "1")
    assert config.load_settings().phone is True


def test_a_restart_keeps_the_tunnel_ours_to_stop(monkeypatch):
    # After an exec, the address is already in the environment; the tunnel must still be adopted.
    from parley import cli

    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        monkeypatch.setenv(tunnel.ENV_PID, str(proc.pid))
        monkeypatch.setenv(tunnel.ENV_URL, "https://quiet-otter.trycloudflare.com")
        monkeypatch.setenv("PARLEY_PUBLIC_URL", "https://quiet-otter.trycloudflare.com")
        monkeypatch.setattr(
            tunnel, "start", lambda *a: (_ for _ in ()).throw(AssertionError("no new tunnel"))
        )
        assert cli.phone_address(True, 7600) == proc.pid
    finally:
        proc.kill()


def test_your_own_address_needs_no_tunnel(monkeypatch):
    from parley import cli

    monkeypatch.delenv(tunnel.ENV_PID, raising=False)
    monkeypatch.setenv("PARLEY_PUBLIC_URL", "https://parley.my-tailnet.ts.net")
    monkeypatch.setattr(tunnel, "start", lambda *a: (_ for _ in ()).throw(AssertionError("no tunnel")))
    assert cli.phone_address(True, 7600) == 0


def test_a_named_tunnel_starts_from_the_keys_file(isolated, fake_cloudflared):
    from parley import cli

    isolated.write_text(f"PARLEY_PUBLIC_URL={ADDRESS}/\nPARLEY_TUNNEL_TOKEN={TOKEN}\n")
    pid = cli.phone_address(True, 7600)
    try:
        assert pid and tunnel.alive(pid)
        assert os.environ["PARLEY_PUBLIC_URL"] == ADDRESS  # the server process reads it from here
        seen = fake_cloudflared()
        assert seen["argv"] == ["tunnel", "--no-autoupdate", "run"]
        assert seen["token"] == TOKEN
        assert TOKEN not in " ".join(seen["argv"])  # never on the command line, where `ps` shows it
        assert tunnel.adopt() == (pid, ADDRESS)  # and a --follow restart keeps it
    finally:
        tunnel.stop(pid)


def test_a_token_needs_its_address(isolated, fake_cloudflared):
    from parley import cli

    isolated.write_text(f"PARLEY_TUNNEL_TOKEN={TOKEN}\n")
    with pytest.raises(tunnel.TunnelError, match="PARLEY_PUBLIC_URL"):
        cli.phone_address(True, 7600)


def test_a_named_tunnel_needs_https(fake_cloudflared, tmp_path):
    with pytest.raises(tunnel.TunnelError, match="https"):
        tunnel.start_named(TOKEN, "http://parley.example.com", tmp_path / "t.log")


def test_without_phone_mode_the_token_starts_nothing(isolated, fake_cloudflared):
    from parley import cli

    isolated.write_text(f"PARLEY_PUBLIC_URL={ADDRESS}\nPARLEY_TUNNEL_TOKEN={TOKEN}\n")
    assert cli.phone_address(False, 7600) == 0


def test_a_turned_away_token_fails_fast(monkeypatch, fake_cloudflared, tmp_path):
    monkeypatch.setenv("FAKE_CF", "refused")
    t0 = time.time()
    with pytest.raises(tunnel.TunnelError, match="Failed to get tunnel"):
        tunnel.start_named(TOKEN, ADDRESS, tmp_path / "t.log", timeout=20)
    assert time.time() - t0 < 5  # not the whole timeout: cloudflared would retry forever


def test_a_malformed_token_says_why(monkeypatch, fake_cloudflared, tmp_path):
    monkeypatch.setenv("FAKE_CF", "invalid")
    with pytest.raises(tunnel.TunnelError, match="token is not valid"):
        tunnel.start_named("nope", ADDRESS, tmp_path / "t.log")


def test_a_dead_quick_tunnel_is_forgotten_and_replaced(monkeypatch):
    # A restart after the quick tunnel died: its address is gone too, so start a new one, don't trust the old.
    from parley import cli

    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    old = "https://quiet-otter.trycloudflare.com"
    monkeypatch.setenv(tunnel.ENV_PID, str(proc.pid))
    monkeypatch.setenv(tunnel.ENV_URL, old)
    monkeypatch.setenv("PARLEY_PUBLIC_URL", old)
    monkeypatch.setattr(tunnel, "start", lambda *a: (4242, "https://new-heron.trycloudflare.com"))
    assert cli.phone_address(True, 7600) == 4242
    assert os.environ["PARLEY_PUBLIC_URL"] == "https://new-heron.trycloudflare.com"


def test_a_stopped_named_tunnel_comes_back(isolated, monkeypatch):
    from parley import cli

    isolated.write_text(f"PARLEY_PUBLIC_URL={ADDRESS}\nPARLEY_TUNNEL_TOKEN={TOKEN}\n")
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    monkeypatch.setattr(tunnel, "start_named", lambda token, url, log: 4343 if (token, url) == (TOKEN, ADDRESS) else 0)
    assert cli.keep_tunnel(proc.pid) == 4343


def test_a_stopped_quick_tunnel_is_let_go(monkeypatch):
    from parley import cli

    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    monkeypatch.setattr(tunnel, "start", lambda *a: (_ for _ in ()).throw(AssertionError("a new address needs a new pairing")))
    assert cli.keep_tunnel(proc.pid) == 0


def test_setting_up_a_named_tunnel_replaces_the_quick_one_at_the_next_restart(isolated, fake_cloudflared):
    # A --follow copy running a quick tunnel; you add the token and address; the next restart switches.
    from parley import cli

    quick = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    old = "https://quiet-otter.trycloudflare.com"
    os.environ.update({tunnel.ENV_PID: str(quick.pid), tunnel.ENV_URL: old, "PARLEY_PUBLIC_URL": old})
    isolated.write_text(f"PARLEY_PUBLIC_URL={ADDRESS}\nPARLEY_TUNNEL_TOKEN={TOKEN}\n")
    pid = 0
    try:
        pid = cli.phone_address(True, 7600)
        assert pid != quick.pid
        assert quick.wait(timeout=5) is not None  # the quick tunnel was stopped
        assert os.environ["PARLEY_PUBLIC_URL"] == ADDRESS
        assert tunnel.adopt() == (pid, ADDRESS)
    finally:
        quick.kill()
        if pid:
            tunnel.stop(pid)
