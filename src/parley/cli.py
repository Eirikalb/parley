"""`parley up` and friends. One command starts everything:

    LiveKit (local dev server) -> Parley server (API + web app) -> voice agent

The voice agent starts as soon as a Gemini key exists, including one pasted
into the onboarding screen after startup.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

from . import __version__, tunnel
from .config import HOME_DIR, REPO_ROOT, USER_ENV, load_settings

WEB = REPO_ROOT / "web"
C = {"dim": "\033[2m", "b": "\033[1m", "g": "\033[32m", "y": "\033[33m", "r": "\033[31m", "x": "\033[0m"}


def say(msg: str, color: str = "") -> None:
    print(f"{C.get(color, '')}{msg}{C['x']}", flush=True)


def port_open(host: str, port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def build_web(force: bool = False) -> bool:
    if (WEB / "dist" / "index.html").exists() and not force:
        return True
    npm = shutil.which("npm")
    if not npm:
        say("npm not found: install Node 20+ to build the web app.", "r")
        return False
    say("Building the web app (first run only)…", "dim")
    if not (WEB / "node_modules").exists():
        subprocess.run([npm, "install", "--no-fund", "--no-audit"], cwd=WEB, check=True)
    subprocess.run([npm, "run", "build"], cwd=WEB, check=True)
    return True


class Supervisor:
    def __init__(self) -> None:
        self.procs: dict[str, subprocess.Popen] = {}

    def start(
        self, name: str, cmd: list[str], env: dict[str, str] | None = None, quiet: bool = False
    ) -> None:
        out = subprocess.DEVNULL if quiet else None
        self.procs[name] = subprocess.Popen(cmd, env={**os.environ, **(env or {})}, stdout=out, stderr=out)

    def alive(self, name: str) -> bool:
        p = self.procs.get(name)
        return bool(p and p.poll() is None)

    def stop_all(self) -> None:
        for p in self.procs.values():
            if p.poll() is None:
                p.send_signal(signal.SIGINT)
        deadline = time.time() + 6
        for p in self.procs.values():
            try:
                p.wait(timeout=max(0.1, deadline - time.time()))
            except subprocess.TimeoutExpired:
                p.kill()


def _stop_on(*sigs: signal.Signals) -> None:
    """Closing the terminal (SIGHUP) or a plain kill (SIGTERM) shuts down as cleanly as Ctrl-C."""

    def handler(*_: object) -> None:
        raise KeyboardInterrupt

    for sig in sigs:
        signal.signal(sig, handler)


def cmd_up(args: argparse.Namespace) -> int:
    _stop_on(signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    if args.demo:
        os.environ["PARLEY_DEMO"] = "1"
    if args.share:
        os.environ["PARLEY_HOST"] = "0.0.0.0"
    s = load_settings()
    sup = Supervisor()
    py = sys.executable

    say(f"\n  parley {__version__}", "b")
    if not build_web(force=args.rebuild):
        return 1

    # From the flag, or PARLEY_PHONE=1 in ~/.parley/.env: a running `--follow` copy picks that up when it restarts.
    phone = args.phone or s.phone
    try:
        tunnel_pid = phone_address(phone, s.port)
    except tunnel.TunnelError as e:
        say(f"  {e}", "r")
        return 1

    lk_env = {
        "LIVEKIT_URL": s.livekit_url,
        "LIVEKIT_API_KEY": s.livekit_api_key,
        "LIVEKIT_API_SECRET": s.livekit_api_secret,
    }
    if s.livekit_is_local and not port_open("127.0.0.1", 7880):
        lk = shutil.which("livekit-server")
        if not lk:
            say(
                "  livekit-server not found. Install it (macOS: brew install livekit) or set LIVEKIT_URL to LiveKit Cloud.",
                "r",
            )
            return 1
        # Signalling stays on loopback: browsers elsewhere reach it through the Parley server's /rtc
        # relay. Media (UDP 7882, TCP 7881) listens on every interface, so audio still goes direct.
        sup.start("livekit", [lk, "--dev", "--bind", "127.0.0.1"], quiet=not args.verbose)
        for _ in range(50):
            if port_open("127.0.0.1", 7880):
                break
            time.sleep(0.1)
        say("  ✓ LiveKit (local dev server)", "g")

    sup.start(
        "server",
        [
            py,
            "-m",
            "uvicorn",
            "parley.server.app:create_app",
            "--factory",
            "--host",
            s.host,
            "--port",
            str(s.port),
            "--log-level",
            "warning",
            # Keep the real peer address: a tunnel's requests must look relayed, never local (see remote.py).
            "--no-proxy-headers",
        ],
        env=lk_env,
    )
    for _ in range(100):
        if port_open("127.0.0.1", s.port):
            break
        time.sleep(0.1)
    say(f"  ✓ Parley server  {s.server_url}", "g")
    if args.share:
        say(f"  ↗ Share link      http://{lan_ip()}:{s.port}  (same network)", "y")
    if phone:
        show_pairing(s.port)

    def start_agent() -> None:
        fresh = load_settings()
        env = {**lk_env, "GOOGLE_API_KEY": fresh.gemini_api_key, "GEMINI_API_KEY": fresh.gemini_api_key}
        sup.start("agent", [py, "-m", "parley.agent.worker", "start"], env=env, quiet=not args.verbose)
        say("  ✓ Voice agent (Gemini Live)", "g")

    if s.has_voice:
        start_agent()
    else:
        say("  … Voice agent waits for a Gemini key. Paste one in the browser.", "y")

    if not args.no_browser:
        webbrowser.open(s.server_url)
    if args.follow:
        say(f"  ↻ Following {args.follow}: merged changes go live within a minute", "dim")
    say("\n  Ctrl-C to stop.\n", "dim")

    from .deploy import DeployError, follow

    next_check, skip = time.monotonic() + FOLLOW_EVERY_S, ""
    next_tunnel_check = time.monotonic() + 15
    try:
        while True:
            time.sleep(1.5)
            if args.follow and time.monotonic() >= next_check:
                next_check = time.monotonic() + FOLLOW_EVERY_S
                try:
                    update = follow(REPO_ROOT, args.follow, skip)
                except DeployError as e:
                    say(f"  ! Not updating: {e}", "y")
                    skip = _rev(args.follow)
                    update = None
                if update:
                    say(f"  ↻ Merged {update.after[:7]} ({update.subject}); restarting", "g")
                    sup.stop_all()
                    _relaunch(update)
            if not sup.alive("server"):
                say("Parley server exited.", "r")
                return 1
            if tunnel_pid and time.monotonic() >= next_tunnel_check:
                next_tunnel_check = time.monotonic() + 15
                tunnel_pid = keep_tunnel(tunnel_pid)
            if not sup.alive("agent") and load_settings().has_voice:
                if "agent" in sup.procs:
                    say("  Voice agent stopped; restarting…", "y")
                start_agent()
    except KeyboardInterrupt:
        say("\n  Stopping…", "dim")
    finally:
        sup.stop_all()
        if tunnel_pid:
            tunnel.stop(tunnel_pid)
    return 0


def phone_address(phone: bool, port: int) -> int:
    """Make sure the phone has an https address. Returns the tunnel's pid, which we stop on exit; 0 if none.

    After a `--follow` restart the tunnel from before is still running (an exec keeps children), and
    its address is already in PARLEY_PUBLIC_URL: adopt it, so it is still ours to stop at the end.
    Otherwise, in order: your named Cloudflare tunnel (PARLEY_TUNNEL_TOKEN), an https address you run
    yourself (PARLEY_PUBLIC_URL alone: Tailscale, a tunnel running as a service), or a quick tunnel.
    """
    found = tunnel.adopt()  # it also forgets a dead quick tunnel's address
    quick = bool(found) and tunnel.is_quick(found[1])
    if quick and os.environ.get("PARLEY_PUBLIC_URL") == found[1]:
        del os.environ["PARLEY_PUBLIC_URL"]  # set by us, not by you: look past it to your settings
    s = load_settings()
    if found and quick and phone and s.public_url:
        tunnel.stop(found[0])  # you've set up an address of your own since it started: switch to that
        found = None
    if found:
        os.environ["PARLEY_PUBLIC_URL"] = found[1]
        return found[0]
    if s.public_url:
        os.environ["PARLEY_PUBLIC_URL"] = s.public_url  # from ~/.parley/.env too, so the server sees it
    if not phone:
        return 0
    if s.tunnel_token:
        if not s.public_url:
            raise tunnel.TunnelError(
                "PARLEY_TUNNEL_TOKEN is set but PARLEY_PUBLIC_URL isn't. Set it to the address you routed "
                "to the tunnel, like https://parley.example.com"
            )
        return tunnel.start_named(s.tunnel_token, s.public_url, HOME_DIR / "tunnel.log")
    if s.public_url:
        return 0
    pid, url = tunnel.start(port, HOME_DIR / "tunnel.log")
    os.environ["PARLEY_PUBLIC_URL"] = url
    return pid


def keep_tunnel(pid: int) -> int:
    """A named tunnel that stopped comes back at the same address. A quick one can't: its address dies with it."""
    if not pid or tunnel.alive(pid):
        return pid
    s = load_settings()
    if s.tunnel_token and s.public_url:
        say("  ! The phone tunnel stopped; starting it again", "y")
        try:
            return tunnel.start_named(s.tunnel_token, s.public_url, HOME_DIR / "tunnel.log")
        except tunnel.TunnelError as e:
            say(f"  ! {e}", "r")
            return pid  # try again on the next check
    say("  ! The phone tunnel stopped. Restart Parley for a new address, then pair the phone again.", "r")
    tunnel.stop(pid)
    return 0


def show_pairing(port: int) -> bool:
    """Print a one-time link (and its QR code) that makes the phone that opens it a host."""
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/pair", data=b"{}", method="POST")
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=5) as r:
            pair = json.load(r)
    except OSError as e:
        say(f"  Couldn't make a pairing link: {e}. Is parley up running?", "r")
        return False
    if not pair.get("url"):
        say("  No public address. Start with `parley up --phone`, or set PARLEY_PUBLIC_URL.", "y")
        return False
    import segno

    say(f"  ↗ Phone           {os.environ.get('PARLEY_PUBLIC_URL') or pair['url'].split('/api/')[0]}", "y")
    say("    Scan to pair your phone as the host (one use, 10 minutes):", "dim")
    segno.make(pair["url"], error="m").terminal(compact=True, border=2)
    say(f"    {pair['url']}", "dim")
    say("    New code: `parley phone` · unpair every device: `parley phone --forget`", "dim")
    return True


def cmd_phone(args: argparse.Namespace) -> int:
    port = load_settings().port
    if args.forget:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/devices/forget", data=b"{}", method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                say(f"  Unpaired {json.load(r)['forgotten']} device(s).", "g")
        except OSError as e:
            say(f"  Couldn't reach Parley: {e}", "r")
            return 1
        return 0
    return 0 if show_pairing(port) else 1


FOLLOW_EVERY_S = 20


def _rev(ref: str) -> str:
    r = subprocess.run(["git", "rev-parse", ref], cwd=REPO_ROOT, capture_output=True, text=True)
    return r.stdout.strip()


def _relaunch(update) -> None:
    """Pick up what was just merged: dependencies, the web app, then this very command, new code and all."""
    if update.deps and (uv := shutil.which("uv")):
        subprocess.run([uv, "sync", "--quiet"], cwd=REPO_ROOT)
    if update.web:
        build_web(force=True)
    argv = [a for a in sys.argv[1:] if a != "--rebuild"]
    if "--no-browser" not in argv:
        argv.append("--no-browser")  # the open tab reconnects on its own
    os.execv(sys.executable, [sys.executable, "-m", "parley.cli", *argv])


def cmd_doctor(_: argparse.Namespace) -> int:
    s = load_settings()
    rows = [
        ("Gemini key (voice)", s.has_voice, "paste in the browser, or set GEMINI_API_KEY"),
        ("Jev key (decisions)", s.has_jev, "optional: heuristics are used without it. JEV_API_KEY"),
        ("Claude Code CLI", bool(shutil.which("claude")), "npm i -g @anthropic-ai/claude-code"),
        ("Claude transcripts", s.claude_projects_dir.exists(), str(s.claude_projects_dir)),
        (
            "livekit-server",
            bool(shutil.which("livekit-server")) or not s.livekit_is_local,
            "brew install livekit, or use LiveKit Cloud",
        ),
        ("Node / npm", bool(shutil.which("npm")), "Node 20+ to build the web app"),
        ("cloudflared (phone)", bool(shutil.which("cloudflared")), "optional, for `parley up --phone`: brew install cloudflared"),
        (
            "Phone address",
            bool(s.public_url),
            "a new quick-tunnel address each start. For a fixed one: PARLEY_TUNNEL_TOKEN and PARLEY_PUBLIC_URL (README)"
            if not s.tunnel_token
            else "PARLEY_TUNNEL_TOKEN needs PARLEY_PUBLIC_URL, the address you routed to the tunnel",
        ),
        ("Viktor via Slack", s.has_viktor, "optional: SLACK_BOT_TOKEN, VIKTOR_USER_ID, PARLEY_SLACK_CHANNEL"),
    ]
    for name, ok, hint in rows:
        mark = f"{C['g']}✓{C['x']}" if ok else f"{C['y']}·{C['x']}"
        print(f"  {mark} {name:<22} {'' if ok else C['dim'] + hint + C['x']}")
    print(f"\n  Keys file: {USER_ENV}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="parley", description="A voice line to all your coding agents.")
    sub = p.add_subparsers(dest="cmd")
    up = sub.add_parser("up", help="start everything")
    up.add_argument(
        "--demo", action="store_true", help="use three scripted sessions instead of your real ones"
    )
    up.add_argument("--share", action="store_true", help="let others on your network join the call")
    up.add_argument(
        "--phone",
        action="store_true",
        help="an https address for your phone (a Cloudflare tunnel) and a QR code to pair it",
    )
    up.add_argument("--no-browser", action="store_true")
    up.add_argument("--rebuild", action="store_true", help="rebuild the web app")
    up.add_argument("--verbose", action="store_true")
    up.add_argument(
        "--follow",
        metavar="BRANCH",
        default=os.environ.get("PARLEY_FOLLOW", ""),
        help="merge this branch (e.g. origin/main) whenever it moves, then rebuild and restart in place",
    )
    sub.add_parser("doctor", help="check your setup")
    phone = sub.add_parser("phone", help="pair a phone with the running Parley (prints a QR code)")
    phone.add_argument("--forget", action="store_true", help="unpair every paired device")
    sub.add_parser("agent", help="run only the voice agent worker")
    calls = sub.add_parser("calls", help="print the latest call: what was said, and the news said, held or dropped")
    calls.add_argument("file", nargs="?", help="a call log; default: the latest in ~/.parley/calls")
    args = p.parse_args(argv)
    if args.cmd == "calls":
        from pathlib import Path

        from .agent.calllog import latest, render

        path = Path(args.file) if args.file else latest()
        if not path or not path.exists():
            print("No calls logged yet.")
            return 1
        print(f"{path}\n")
        print(render(path))
        return 0
    if args.cmd == "agent":
        from .agent.worker import main as agent_main

        sys.argv = [sys.argv[0], "start"]
        agent_main()
        return 0
    if args.cmd == "doctor":
        return cmd_doctor(args)
    if args.cmd == "phone":
        return cmd_phone(args)
    if args.cmd in (None, "up"):
        if args.cmd is None:
            args = p.parse_args(["up", *(argv or sys.argv[1:])])
        return cmd_up(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
