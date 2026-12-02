"""An https address for your phone: a Cloudflare quick tunnel to the Parley server.

No account and no DNS. `cloudflared` gives a random https://….trycloudflare.com
address that lasts as long as the tunnel runs. It is public, which is why the
server answers relayed requests only from paired devices (see server/remote.py).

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
from pathlib import Path

URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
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


def adopt() -> tuple[int, str] | None:
    """The tunnel an earlier image of this process started, if it is still running."""
    pid, url = os.environ.get(ENV_PID, ""), os.environ.get(ENV_URL, "")
    if pid.isdigit() and url and alive(int(pid)):
        return int(pid), url
    return None


def start(port: int, log_file: Path, timeout: float = 30) -> tuple[int, str]:
    cf = shutil.which("cloudflared")
    if not cf:
        raise TunnelError("cloudflared not found. Install it (macOS: brew install cloudflared).")
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with open(log_file, "w") as log:
        proc = subprocess.Popen(
            [cf, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
        )
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise TunnelError(f"cloudflared exited. See {log_file}")
        m = URL_RE.search(log_file.read_text(errors="replace"))
        if m:
            os.environ[ENV_PID], os.environ[ENV_URL] = str(proc.pid), m.group(0)
            return proc.pid, m.group(0)
        time.sleep(0.25)
    proc.terminate()
    raise TunnelError(f"No tunnel address after {timeout:.0f} s. See {log_file}")


def stop(pid: int) -> None:
    if alive(pid):
        os.kill(pid, signal.SIGTERM)
    os.environ.pop(ENV_PID, None)
    os.environ.pop(ENV_URL, None)
