"""An https address for your phone: a Cloudflare tunnel to the Parley server.

Two kinds:

* **Quick tunnel** (the default). No account and no DNS. `cloudflared` gives a
  random https://….trycloudflare.com address that lasts as long as the tunnel
  runs. A new address means pairing the phone again.
* **Named tunnel**, when `PARLEY_TUNNEL_TOKEN` is set. One you created in the
  Cloudflare dashboard, routed to a hostname on your own domain
  (`PARLEY_PUBLIC_URL`). The address never changes, so the phone stays paired,
  the installed app keeps working and Chrome remembers the microphone.

Either way the address is public, which is why the server answers relayed
requests only from paired devices (see server/remote.py).

The tunnel outlives `--follow` restarts: the restart is an exec in the same
process, which keeps its children, so the address (and the phone's pairing,
which is tied to it) stays the same.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
# cloudflared's log lines for a named tunnel: up, or turned away by Cloudflare (a deleted tunnel, a wrong token).
READY_RE = re.compile(r"Registered tunnel connection")
REFUSED_RE = re.compile(r'Register tunnel error from server side error="([^"]+)"')
ENV_PID, ENV_URL = "PARLEY_TUNNEL_PID", "PARLEY_TUNNEL_URL"


class TunnelError(RuntimeError):
    pass


def alive(pid: int) -> bool:
    try:
        if os.waitpid(pid, os.WNOHANG)[0] == pid:
            return False  # it exited; now reaped
    except ChildProcessError:
        pass  # not our child (or already reaped): ask the OS instead
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def is_quick(url: str) -> bool:
    return bool(URL_RE.fullmatch(url))


def adopt() -> tuple[int, str] | None:
    """The tunnel an earlier image of this process started, if it is still running.

    If it died, forget its address too, so a dead quick tunnel's address isn't mistaken for one of your own.
    """
    pid, url = os.environ.get(ENV_PID, ""), os.environ.get(ENV_URL, "")
    if pid.isdigit() and url and alive(int(pid)):
        return int(pid), url
    _forget()
    return None


def start(port: int, log_file: Path, timeout: float = 30) -> tuple[int, str]:
    """A quick tunnel: a new random address."""
    found: list[str] = []

    def ready(log: str) -> bool:
        m = URL_RE.search(log)
        if m:
            found.append(m.group(0))
        return bool(m)

    pid = _launch(["tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"], {}, log_file, ready, timeout)
    _remember(pid, found[0])
    return pid, found[0]


def start_named(token: str, url: str, log_file: Path, timeout: float = 30) -> int:
    """The named tunnel behind `url`. Where it sends requests (this server's port) is set in the dashboard."""
    if not url.startswith("https://"):
        raise TunnelError(f"PARLEY_PUBLIC_URL must be the tunnel's https address, like https://parley.example.com (got {url!r}).")

    def ready(log: str) -> bool:
        refused = REFUSED_RE.search(log)
        if refused:
            raise TunnelError(
                f"Cloudflare turned the tunnel away ({refused.group(1)}). Check PARLEY_TUNNEL_TOKEN in ~/.parley/.env "
                f"against the tunnel in the dashboard. See {log_file}"
            )
        return bool(READY_RE.search(log))

    # The token goes in the environment, not the command line, where anyone on this machine could read it with `ps`.
    pid = _launch(["tunnel", "--no-autoupdate", "run"], {"TUNNEL_TOKEN": token}, log_file, ready, timeout)
    _remember(pid, url)
    return pid


def stop(pid: int) -> None:
    if alive(pid):
        os.kill(pid, signal.SIGTERM)
    _forget()


def _launch(args: list[str], env: dict[str, str], log_file: Path, ready: Callable[[str], bool], timeout: float) -> int:
    cf = shutil.which("cloudflared")
    if not cf:
        raise TunnelError("cloudflared not found. Install it (macOS: brew install cloudflared).")
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with open(log_file, "w") as log:
        proc = subprocess.Popen(
            [cf, *args],
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
            env={**os.environ, **env},
        )
    deadline = time.time() + timeout
    try:
        while time.time() < deadline:
            text = log_file.read_text(errors="replace")
            if ready(text):
                return proc.pid
            if proc.poll() is not None:
                last = text.strip().splitlines()[-2:] if text.strip() else []
                said = " ".join(last).rstrip(".") or "no output"
                raise TunnelError(f"cloudflared exited: {said}. See {log_file}")
            time.sleep(0.25)
        raise TunnelError(f"The tunnel didn't come up within {timeout:.0f} s. See {log_file}")
    except TunnelError:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)  # don't leave it behind when `parley up` gives up
            except subprocess.TimeoutExpired:
                proc.kill()
        raise


def _remember(pid: int, url: str) -> None:
    os.environ[ENV_PID], os.environ[ENV_URL] = str(pid), url


def _forget() -> None:
    url = os.environ.pop(ENV_URL, None)
    os.environ.pop(ENV_PID, None)
    # A quick tunnel's address was ours to set; a named tunnel's is your setting, so it stays.
    if url and is_quick(url) and os.environ.get("PARLEY_PUBLIC_URL") == url:
        os.environ.pop("PARLEY_PUBLIC_URL")
