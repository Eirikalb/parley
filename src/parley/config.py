"""Settings, read from the environment, a repo-local `.env` and `~/.parley/.env`.

Keys pasted into the onboarding screen are written to `~/.parley/.env`, never to
the repository, so a fork can't leak them by accident.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

HOME_DIR = Path(os.environ.get("PARLEY_HOME", Path.home() / ".parley"))
USER_ENV = HOME_DIR / ".env"
REPO_ROOT = Path(__file__).resolve().parents[2]

# The names the onboarding screen may write. Anything else is refused.
WRITABLE_KEYS = {
    "GEMINI_API_KEY",
    "JEV_API_KEY",
    "LIVEKIT_URL",
    "LIVEKIT_API_KEY",
    "LIVEKIT_API_SECRET",
    "SLACK_BOT_TOKEN",
    "VIKTOR_USER_ID",
    "PARLEY_SLACK_CHANNEL",
}


def _merged_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for path in (USER_ENV, REPO_ROOT / ".env"):
        if path.exists():
            env.update({k: v for k, v in dotenv_values(path).items() if v is not None})
    env.update(os.environ)
    return env


def _bool(v: str | None, default: bool = False) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    gemini_api_key: str = ""
    jev_api_key: str = ""
    livekit_url: str = "ws://127.0.0.1:7880"
    livekit_api_key: str = "devkey"
    livekit_api_secret: str = "secret"
    host: str = "127.0.0.1"
    port: int = 7600
    voice_model: str = "gemini-3.1-flash-live-preview"
    # The Live API 404s on the SDK's default version for these models; v1beta works.
    gemini_api_version: str = "v1beta"
    voice: str = "Zubenelgenubi"
    stance: str = "direct"  # gentle | direct | devils-advocate
    silence_ms: int = 900  # how long a pause ends your turn
    permission_mode: str = "default"  # default | acceptEdits | bypassPermissions
    claude_projects_dir: Path = field(default_factory=lambda: Path.home() / ".claude" / "projects")
    discover_limit: int = 24
    demo: bool = False
    phone: bool = False  # an https address and pairing for phones, like `parley up --phone`
    public_url: str = ""  # an https address of your own for the phone; with tunnel_token, the named tunnel's
    tunnel_token: str = ""  # a named Cloudflare tunnel's token: a stable phone address instead of a quick tunnel
    # A request to a session Parley drives must end in a pull request or a file to review, on screen, by then.
    deliver_nudge_s: int = 4 * 60
    deliver_deadline_s: int = 5 * 60
    slack_bot_token: str = ""
    viktor_user_id: str = ""
    slack_channel: str = ""

    @property
    def server_url(self) -> str:
        host = "127.0.0.1" if self.host in ("0.0.0.0", "::") else self.host
        return f"http://{host}:{self.port}"

    @property
    def has_voice(self) -> bool:
        return bool(self.gemini_api_key)

    @property
    def has_jev(self) -> bool:
        return bool(self.jev_api_key)

    @property
    def has_viktor(self) -> bool:
        return bool(self.slack_bot_token and self.viktor_user_id and self.slack_channel)

    @property
    def livekit_is_local(self) -> bool:
        return any(h in self.livekit_url for h in ("127.0.0.1", "localhost", "0.0.0.0"))


def load_settings() -> Settings:
    env = _merged_env()
    s = Settings()
    s.gemini_api_key = env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY", "")
    s.jev_api_key = env.get("JEV_API_KEY") or env.get("TYPESAFE_API_KEY", "")
    s.livekit_url = env.get("LIVEKIT_URL", s.livekit_url)
    s.livekit_api_key = env.get("LIVEKIT_API_KEY", s.livekit_api_key)
    s.livekit_api_secret = env.get("LIVEKIT_API_SECRET", s.livekit_api_secret)
    s.host = env.get("PARLEY_HOST", s.host)
    s.port = int(env.get("PARLEY_PORT", s.port))
    s.voice_model = env.get("PARLEY_VOICE_MODEL", s.voice_model)
    s.voice = env.get("PARLEY_VOICE", s.voice)
    s.gemini_api_version = env.get("PARLEY_GEMINI_API_VERSION", s.gemini_api_version)
    s.stance = env.get("PARLEY_STANCE", s.stance)
    s.silence_ms = int(env.get("PARLEY_SILENCE_MS", s.silence_ms))
    s.permission_mode = env.get("PARLEY_PERMISSION_MODE", s.permission_mode)
    if env.get("CLAUDE_PROJECTS_DIR"):
        s.claude_projects_dir = Path(env["CLAUDE_PROJECTS_DIR"]).expanduser()
    s.discover_limit = int(env.get("PARLEY_DISCOVER_LIMIT", s.discover_limit))
    s.deliver_deadline_s = int(env.get("PARLEY_DELIVER_S", s.deliver_deadline_s))
    s.deliver_nudge_s = int(env.get("PARLEY_DELIVER_NUDGE_S", max(0, s.deliver_deadline_s - 60)))
    s.demo = _bool(env.get("PARLEY_DEMO"))
    s.phone = _bool(env.get("PARLEY_PHONE"))
    s.public_url = env.get("PARLEY_PUBLIC_URL", "").strip().rstrip("/")
    s.tunnel_token = env.get("PARLEY_TUNNEL_TOKEN", "").strip()
    s.slack_bot_token = env.get("SLACK_BOT_TOKEN", "")
    s.viktor_user_id = env.get("VIKTOR_USER_ID", "")
    s.slack_channel = env.get("PARLEY_SLACK_CHANNEL", "")
    return s


def save_user_keys(values: dict[str, str]) -> list[str]:
    """Merge `values` into ~/.parley/.env. Returns the names written."""
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    current = {k: v for k, v in dotenv_values(USER_ENV).items() if v is not None} if USER_ENV.exists() else {}
    written = []
    for k, v in values.items():
        if k not in WRITABLE_KEYS or not isinstance(v, str):
            continue
        v = v.strip()
        if not v or any(c in v for c in "\n\r"):
            continue
        current[k] = v
        written.append(k)
    lines = [f'{k}="{v}"' for k, v in sorted(current.items())]
    USER_ENV.write_text("\n".join(lines) + "\n")
    USER_ENV.chmod(0o600)
    return written
