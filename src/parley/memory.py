"""What Parley has told the human about each session, and what the human decided, kept across calls.

The voice model's context window rolls, and every call starts empty, so Parley forgot what it had said and
repeated it. This record is fed back into each session's brief ("You told them 12 min ago: …; they decided: …"),
into the desk's agenda, and into the news desk, which won't volunteer news it already gave on an earlier call.

Stored as JSON in ~/.parley/memory.json, a few entries per session, newest last. Nothing here is a status: the
status still comes only from the session itself.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger("parley.memory")

PER_SESSION = 12  # entries of each kind kept per session
SESSIONS = 200  # sessions kept, most recently touched first


def ago(seconds: float) -> str:
    m = round(seconds / 60)
    if m < 1:
        return "just now"
    if m < 90:
        return f"{m} min ago"
    h = round(m / 60)
    return f"{h} h ago" if h < 36 else f"{round(h / 24)} days ago"


class Memory:
    def __init__(self, path: Path | None, clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock
        self.data: dict[str, dict[str, Any]] = {}
        self._load()

    # ------------------------------------------------------------ writes
    def told(self, sid: str, text: str, key: str = "") -> None:
        """Parley told the human this about the session."""
        self._add(sid, "told", {"text": " ".join(text.split())[:300], "key": key})

    def decided(self, sid: str, text: str, by: str = "") -> None:
        """The human decided this about the session: an approval, an instruction, "leave it", "option two"."""
        self._add(sid, "decided", {"text": " ".join(text.split())[:300], "by": by})

    def _add(self, sid: str, kind: str, entry: dict[str, Any]) -> None:
        if not sid or not entry["text"]:
            return
        s = self.data.setdefault(sid, {"told": [], "decided": []})
        entries = s[kind]
        if entries and entries[-1]["text"] == entry["text"]:
            entries[-1]["at"] = self.clock()  # the same thing again: just refresh when
        else:
            entries.append({**entry, "at": self.clock()})
            del entries[:-PER_SESSION]
        s["touched"] = self.clock()
        self._save()

    # ------------------------------------------------------------ reads
    def of(self, sid: str) -> dict[str, list[dict[str, Any]]]:
        s = self.data.get(sid, {})
        return {"told": list(s.get("told", [])), "decided": list(s.get("decided", []))}

    def told_keys(self) -> list[str]:
        return [e["key"] for s in self.data.values() for e in s.get("told", []) if e.get("key")]

    def line(self, sid: str, told: int = 2, decided: int = 2) -> str:
        """One or two lines for the voice model about what the human already knows and chose."""
        s = self.of(sid)
        now = self.clock()
        parts = []
        if s["told"]:
            parts.append(
                "You already told them: "
                + "; ".join(f"{e['text']} ({ago(now - e['at'])})" for e in s["told"][-told:])
            )
        if s["decided"]:
            parts.append(
                "They decided: "
                + "; ".join(
                    f"{e['text']}" + (f" ({e['by']}, " if e.get("by") else " (") + f"{ago(now - e['at'])})"
                    for e in s["decided"][-decided:]
                )
            )
        return "\n".join(parts)

    def snapshot(self) -> dict[str, dict[str, list[dict[str, Any]]]]:
        return {sid: self.of(sid) for sid in self.data}

    # ------------------------------------------------------------ disk
    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text())
            self.data = data if isinstance(data, dict) else {}
        except (OSError, ValueError) as e:
            log.warning("could not read %s: %s", self.path, e)

    def _save(self) -> None:
        if len(self.data) > SESSIONS:
            keep = sorted(self.data, key=lambda k: self.data[k].get("touched", 0))[-SESSIONS:]
            self.data = {k: self.data[k] for k in keep}
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data))
            tmp.replace(self.path)
        except OSError as e:
            log.warning("could not write %s: %s", self.path, e)
