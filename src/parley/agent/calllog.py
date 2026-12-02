"""A per-call log on disk: what both sides said, and every piece of news offered, said, held or dropped.

One JSON object per line in ~/.parley/calls/<started>-<room>.jsonl, so a call can be reviewed afterwards
(`parley calls` prints the latest). Logging never breaks a call: a write that fails is skipped.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from ..config import HOME_DIR

log = logging.getLogger("parley.calllog")

CALLS_DIR = HOME_DIR / "calls"


class CallLog:
    def __init__(self, room: str, folder: Path | None = None, clock=time.time):
        self.clock = clock
        self.started = clock()
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(self.started))
        safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in room)[:40] or "call"
        self.path = (folder or CALLS_DIR) / f"{stamp}-{safe}.jsonl"

    def write(self, kind: str, **fields: Any) -> None:
        row = {"t": round(self.clock() - self.started, 1), "kind": kind, **fields}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as f:
                f.write(json.dumps(row, default=str) + "\n")
        except OSError as e:
            log.warning("call log: %s", e)


def latest(folder: Path | None = None) -> Path | None:
    files = sorted((folder or CALLS_DIR).glob("*.jsonl"))
    return files[-1] if files else None


def render(path: Path) -> str:
    """A call log as a readable transcript."""
    out = []
    for raw in path.read_text().splitlines():
        try:
            r = json.loads(raw)
        except ValueError:
            continue
        m, s = divmod(int(r.get("t", 0)), 60)
        at = f"{m:02d}:{s:02d}"
        k = r.get("kind")
        if k in ("user", "agent"):
            who = r.get("who") or ("you" if k == "user" else "Parley")
            out.append(f"{at}  {who}: {r.get('text', '')}")
        elif k == "news.said":
            out.append(f"{at}  ** news said: {' | '.join(r.get('summaries', []))}")
        elif k == "news.in":
            out.append(f"{at}     news in ({r.get('outcome')}): {r.get('category')} {r.get('session')}")
        elif k == "news.dropped":
            out.append(f"{at}     news dropped ({r.get('why')}): {r.get('session')}")
        elif k == "tool":
            out.append(f"{at}     tool {r.get('name')}({r.get('args', '')})")
            if r.get("output"):
                first = " ".join(str(r["output"]).split())[:300]
                out.append(f"           -> {first}")
        elif k == "news.held":
            out.append(f"{at}     news still held at the end: {r.get('count')}")
        else:
            rest = {key: v for key, v in r.items() if key not in ("t", "kind")}
            out.append(f"{at}     {k} {json.dumps(rest, default=str)}")
    return "\n".join(out)
