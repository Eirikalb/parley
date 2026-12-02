"""`parley up` and friends. One command starts everything:

    LiveKit (local dev server) -> Parley server (API + web app) -> voice agent

The voice agent starts as soon as a Gemini key exists, including one pasted
into the onboarding screen after startup.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import webbrowser

from . import __version__
from .config import REPO_ROOT, USER_ENV, load_settings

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


def cmd_up(args: argparse.Namespace) -> int:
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
        lk_cmd = [lk, "--dev", "--bind", "0.0.0.0" if args.share else "127.0.0.1"]
        if args.share:
            lk_cmd += ["--node-ip", lan_ip()]
        sup.start("livekit", lk_cmd, quiet=not args.verbose)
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
            if not sup.alive("agent") and load_settings().has_voice:
                if "agent" in sup.procs:
                    say("  Voice agent stopped; restarting…", "y")
                start_agent()
    except KeyboardInterrupt:
        say("\n  Stopping…", "dim")
    finally:
        sup.stop_all()
    return 0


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
    if args.cmd in (None, "up"):
        if args.cmd is None:
            args = p.parse_args(["up", *(argv or sys.argv[1:])])
        return cmd_up(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
