# Why Parley broke in so often, and the rules now

Measured with a scripted 20-minute call (`uv run python -m parley.simulate --compare --seeds 3`): four Claude Code sessions in terminals doing ordinary work, two sessions Parley drives delivering pull requests, and a human talking with Parley. In each call, 15 or 16 things happened that are worth hearing (a turn that really ended, a deliverable, a permission prompt).

| | before | after |
|---|---|---|
| announcements the server published | 51–57 | 15–18 |
| times Parley broke in | 35–40 | 8–10 |
| repeats of news already given | 19–23 | 0 |
| most interruptions in any five minutes | 15–19 | 3–5 |

After the change, almost every interruption is something that needs the human: a question, a possible permission prompt, or a deliverable.

Jev was off in the simulation, so triage and "say it now?" used their fallbacks. With Jev on, the details differ, but the main causes below happen before Jev is asked or override its answer.

## What caused it

1. **A pause read as "finished".** A session in a terminal is only seen through its transcript. When the last line was assistant text and the file was 5 seconds old, the session was marked idle, triaged and announced as finished. But Claude Code writes "Now I'll fix the test." and then nothing until the next tool call is complete, which for a large edit or long thinking takes 10 to 40 seconds. Every such pause became a "finished" announcement, and the session went back to working a moment later. In the last 40 transcripts on this machine, 435 text lines were said mid-turn and 121 ended a turn.
2. **A long command read as "waiting for approval".** A tool call with no result for 20 seconds was marked waiting. Test suites and builds often take longer than that. This happened even in sessions running with `bypassPermissions`, where no prompt can ever appear.
3. **Every settled transition was announced.** Triage announced every category except "progress", so each of those flaps became news.
4. **Repeats got through.** The announcer's dedupe key included the first 60 characters of the summary, which changes every time the session says something new. The same session finishing the same request three times was three different keys. The same key arriving twice before it was spoken was queued twice.
5. **One completion, two announcements.** A session Parley drives that delivered a pull request produced a "delivered" announcement, and then a "finished" one when its turn ended.
6. **The 45-second override.** When Jev said "not now", the announcer delivered the news anyway once it had waited 45 seconds, at the first 3-second gap in the human's speech. In a real conversation that gap comes within seconds, so Jev's "hold" lasted at most 45 seconds.
7. **No budget.** After each piece of news the next one went out as soon as Parley stopped talking, so a queue of five was five interruptions in a row.

## The rules now

On the server (`sessions/claude_code.py`, `sessions/manager.py`):

- Text with `stop_reason: "tool_use"` is mid-turn: the session is working. Only `end_turn` (or an old transcript that doesn't record a stop reason) can end a turn.
- A tool call that hasn't come back only counts as "waiting on you" where a prompt can happen: not under `bypassPermissions`, not for read-only tools, not for edits under `acceptEdits`, and under `auto` only after five minutes.
- A quiet transcript must stay quiet for a while before it is triaged: 15 seconds for idle, 60 for waiting. Facts from sessions Parley drives (an SDK result, an approval request) are news at once.
- Each piece of news has a key: session, request number, and what it is about. A turn's outcome ("finished" or a deliverable) is one piece of news per request. A new question or blocker is new news when its text differs. A new request makes the session's next news new again.

In the voice agent (`agent/news.py`, the news desk):

- One item per session: newer news replaces what was queued.
- Never twice: once a key is told, or covered by a `session_details` call, it is not queued again on this call.
- Urgent news (approval, blocker, question) may break in at a pause Jev judges open, but at least 30 seconds after the last interruption. When several sessions need the human, that is one interruption: Parley says how many and briefs them one at a time.
- Routine news (finished, delivered) waits for a lull: the human quiet for 6 seconds and Parley silent. It goes out at most once every 150 seconds, and at most 3 times per 15 minutes. It comes as a single digest of everything routine that is waiting.
- No override. Held news stays held until a lull, or until the human asks: the new `catch_up` tool returns it.
- Before saying it, the agent checks the session hasn't gone back to work. If it has, the news is stale and is dropped.
- Routine news older than 20 minutes is not volunteered; `catch_up` still has it.

## Reviewing a call

Every call is now logged to `~/.parley/calls/<started>-<room>.jsonl`. The log holds both sides' words, the tools called, and every piece of news: offered, said, dropped, or still held at the end. `parley calls` prints the latest call as a transcript.
