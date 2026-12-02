import subprocess
import sys

from parley import tunnel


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
