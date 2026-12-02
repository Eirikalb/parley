"""Every request ends in something to review, on screen, within minutes.

When the human asks Parley to get something done, the coding session it lands
in is held to a contract: finish, or stop, inside a few minutes, and hand back
either a pull request that can be merged or a file someone can review. The
session hands it over with the `deliver` tool and Parley puts it on everyone's
screen. A session that ends its turn or runs out of time without delivering
still leaves something reviewable: Parley shows its changes itself.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

DELIVER_TOOL = "mcp__parley__deliver"

# How long a request may run before Parley asks for whatever exists, and before it shows that itself.
NUDGE_S = 4 * 60
DEADLINE_S = 5 * 60


def brief(deadline_s: int = DEADLINE_S) -> str:
    """Appended to Claude Code's system prompt in every session Parley drives."""
    minutes = max(1, round(deadline_s / 60))
    return f"""
# Delivering through Parley

A human asked for this through Parley, a voice line to their coding sessions. Every request must end in a deliverable on their screen within {minutes} minutes of the request:

- A pull request that can be merged, when the request changes code. Work on a branch (create one if you are on the default branch), commit, push, open the pull request with `gh pr create`, then call `deliver` with kind "pr" and its number. First run the project's tests or checks that are quick enough, and say in the pull request what you ran.
- A file to review, when the answer is a plan, an analysis, a diagram (an .svg file) or a document. Write it in the repository (for example under docs/), then call `deliver` with kind "file" and its path.

Call `deliver` (MCP server parley) as soon as the deliverable exists; Parley puts it on screen for everyone on the call. Keep the scope to what fits in {minutes} minutes. If the work is bigger, deliver a first slice that works, or a draft pull request, and say what is left. If you are told time is up, stop and deliver what you have right away. A question to the human is fine when you truly cannot go on, but it is not a deliverable.
""".strip()


def nudge(deadline_s: int = DEADLINE_S, nudge_s: int = NUDGE_S) -> str:
    left = max(1, round((deadline_s - nudge_s) / 60))
    return (
        f"Parley: about {left} minute{'' if left == 1 else 's'} left. Wrap up now: commit what works, open a draft "
        "pull request (or write up where things stand in a file), and call deliver. Say what is left in it."
    )


def deliver_tool(on_deliver: Callable[[dict[str, Any]], Awaitable[str]]) -> Any:
    """The tool a session hands its result over with. `on_deliver` shows it and returns what to tell the session."""
    from claude_agent_sdk import tool

    @tool(
        "deliver",
        "Hand the result of this request to the human: Parley puts it on everyone's screen right away. Call it once "
        "the pull request is open (kind 'pr' with its number) or the file to review is written (kind 'file' with "
        "its path relative to the working directory). Call it again when you deliver something newer.",
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["pr", "file"]},
                "number": {"type": "integer", "description": "The pull request number, for kind 'pr'."},
                "path": {"type": "string", "description": "The file's path, for kind 'file'."},
                "summary": {
                    "type": "string",
                    "description": "One plain sentence on what it is and what is left, said to the human.",
                },
            },
            "required": ["kind", "summary"],
        },
    )
    async def deliver(args: dict[str, Any]) -> dict[str, Any]:
        try:
            text = await on_deliver(args)
        except (KeyError, ValueError) as e:
            return {"content": [{"type": "text", "text": f"Not delivered: {e}"}], "is_error": True}
        return {"content": [{"type": "text", "text": text}]}

    return deliver
