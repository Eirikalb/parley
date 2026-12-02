"""What the chat shows about a tool call.

The event every browser gets carries a label and whether it worked. What went in and what came out can
hold file contents and secrets, so it stays in the transcript until the host opens the row.
"""

from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any

from .models import SessionEvent, now_ms

MAX_DETAIL = 20_000
MAX_STEPS = 60
EDITS = {"Edit", "MultiEdit", "Write", "NotebookEdit"}


def _lines(a: str, b: str) -> tuple[int, int]:
    adds = dels = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a.splitlines(), b.splitlines()).get_opcodes():
        if op != "equal":
            dels += i2 - i1
            adds += j2 - j1
    return adds, dels


def tool_data(tool_id: str, name: str, inp: Any) -> dict[str, Any]:
    inp = inp if isinstance(inp, dict) else {}
    data: dict[str, Any] = {"tool_id": tool_id, "tool": name, "state": "running"}
    if inp.get("description"):
        data["label"] = str(inp["description"])[:140]
    path = inp.get("file_path") or inp.get("notebook_path")
    if name in EDITS and path:
        edits = inp.get("edits") if isinstance(inp.get("edits"), list) else [inp]
        counts = [
            _lines(str(e.get("old_string") or ""), str(e.get("new_string") or e.get("content") or ""))
            for e in edits
            if isinstance(e, dict)
        ]
        data |= {"file": str(path), "adds": sum(c[0] for c in counts), "dels": sum(c[1] for c in counts)}
    return data


def tool_event(session_id: str, tool_id: str, name: str, inp: Any, text: str, ts: int | None = None) -> SessionEvent:
    ev = SessionEvent(
        session_id=session_id, kind="tool", text=text, ts=ts or now_ms(), data=tool_data(tool_id, name, inp)
    )
    if tool_id:
        ev.id = f"ev_{tool_id}"  # the same call is the same event however often the transcript is read
    return ev


def finish(ev: SessionEvent, error: bool, ts: int | None = None) -> None:
    ev.data = {**ev.data, "state": "error" if error else "ok", "ms": max(0, (ts or now_ms()) - ev.ts)}


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for b in content if isinstance(content, list) else []:
        if isinstance(b, dict):
            parts.append(b.get("text") or f"[{b.get('type', 'content')}]")
    return "\n".join(parts)


def _cut(s: str) -> str:
    if len(s) <= MAX_DETAIL:
        return s
    half = MAX_DETAIL // 2
    return f"{s[:half]}\n… {len(s) - MAX_DETAIL:,} characters not shown …\n{s[-half:]}"


def _messages(path: Path, needle: str = ""):
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if needle and needle not in line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(d, dict) or d.get("type") not in ("user", "assistant"):
                continue
            content = (d.get("message") or {}).get("content")
            for b in content if isinstance(content, list) else []:
                if isinstance(b, dict):
                    yield b


def tool_detail(projects_dir: Path, session_id: str, tool_id: str) -> dict[str, Any] | None:
    """Input and output of one call, and the steps of the subagent it started. None if it isn't on disk."""
    path = next(projects_dir.glob(f"*/{session_id}.jsonl"), None)
    if path is None:
        return None
    out: dict[str, Any] = {"input": {}, "output": None, "error": False, "steps": []}
    found = False
    for b in _messages(path, tool_id):
        if b.get("type") == "tool_use" and b.get("id") == tool_id:
            found = True
            out["tool"] = b.get("name", "")
            inp = b.get("input") if isinstance(b.get("input"), dict) else {}
            out["input"] = {k: _cut(v if isinstance(v, str) else json.dumps(v, indent=2)) for k, v in inp.items()}
        elif b.get("type") == "tool_result" and b.get("tool_use_id") == tool_id:
            out["output"] = _cut(_text(b.get("content")))
            out["error"] = bool(b.get("is_error"))
    if not found:
        return None
    for meta in (path.parent / session_id / "subagents").glob("*.meta.json"):
        try:
            if json.loads(meta.read_text()).get("toolUseId") == tool_id:
                out["steps"] = _steps(meta.with_name(meta.name.replace(".meta.json", ".jsonl")))
                break
        except (OSError, ValueError, AttributeError):
            continue
    return out


def _steps(path: Path) -> list[dict[str, Any]]:
    from .claude_code import _tool_summary

    if not path.exists():
        return []
    steps: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for b in _messages(path):
        if b.get("type") == "tool_use":
            step = {
                **tool_data(b.get("id", ""), b.get("name", "tool"), b.get("input")),
                "text": _tool_summary(b.get("name", "tool"), b.get("input", {})),
            }
            by_id[b.get("id", "")] = step
            steps.append(step)
        elif b.get("type") == "tool_result" and (step := by_id.get(b.get("tool_use_id", ""))):
            step["state"] = "error" if b.get("is_error") else "ok"
    return steps[-MAX_STEPS:]
