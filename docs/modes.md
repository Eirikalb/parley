# Two modes: the desk and deep

Parley is always in one of two modes. It says so when it switches, and the call dock shows it.

**The desk** (the default) is for triaging and managing many agents: be brief, be brilliant, be gone. Parley says how many things need you, briefs the most urgent one, asks one question, and gets out of the way. Background news comes in on the budget described in [interruptions.md](interruptions.md).

**Deep** is a technical skip-level meeting about one session. Parley stays on that thread and works out the approach with you, from the session's real context: what it was asked, what it did, what it said, and its uncommitted changes. Everything about other sessions is held, urgent or not. News about the session you're discussing still comes in, and Parley works it into the discussion.

## Switching

| | by voice | on screen |
|---|---|---|
| go deep | "let's dig into the auth session", "go deep on the flaky test", "walk me through what billing is doing", or start a technical back-and-forth about one session | the chip reads **Deep · session title** |
| switch session | "now let's look at billing" | the title changes |
| step back | "step back", "back to the desk", "zoom out", "what else is there?" | click the chip |

Going deep, Parley says something like "Going deep on the auth session; I'll hold everything else." Stepping back, it says "Back at the desk", then briefs what came in meanwhile and what still needs you, the desk way. The chip shows how many items are held, so you can decide when to step back.

## How it works

- `go_deep(session)` fetches `GET /api/sessions/{id}/context`, the session's thread built by `sessions/thread.py`, and sets the news desk's focus to that session.
- `dig(what, path)` looks closer, for the model's understanding only: the whole diff, the transcript, or a file. Nothing goes on screen; `show_on_screen` still does that.
- `step_back()` clears the focus and returns what was held plus what still needs you.
- The voice agent publishes `parley.mode`, `parley.focus` and `parley.held` as LiveKit participant attributes. `web/src/components/ModeIndicator.tsx` reads them, and clicking the chip sends the `parley.mode` RPC to step back.
- This replaces the earlier `quiet_mode` tool, which the model was supposed to call silently when a technical discussion began. You couldn't see whether it had, and urgent news from other sessions still got through. The quiet button still works as before: it holds routine news and lets approvals and blockers through.
