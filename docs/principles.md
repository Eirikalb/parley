# Design principles, and where they came from

Before building Parley we read 181 public bug reports, forum threads, reviews and posts (2025–2026) from people who talk to coding agents by voice, or run several agents at once. These are the patterns, the evidence, and the decision each one led to.

## 1. The call must not hang up

**Heard:** Voice sessions end when the screen locks, when a floating window closes, when a fullscreen preview opens, or when the first of several agents finishes. Hanging up can stop work that was just accepted.

- [Voice ends when the first agent finishes](https://github.com/openai/codex/issues/61265)
- [Closing the floating voice helper ends voice](https://github.com/openai/codex/issues/52999)
- [User hangs up; task stops before completion](https://github.com/openai/codex/issues/55376)

**So:** the call lives above the whole interface and nothing you click unmounts it. Leaving the call never stops a session. *Esc* stops Parley talking without hanging up.

## 2. Status comes from facts, and "done" is a claim

**Heard:** Voice agents say "done" or "posted now" before acting, acknowledge a cancellation while the work keeps running, and drop spoken steering silently. One heavy user stopped steering altogether.

- [Voice said "Done" and "Posted now" before acting](https://github.com/openai/codex/issues/54404)
- [Voice said it was pausing; the work kept running](https://github.com/openai/codex/issues/56976)
- [After steering, summaries omit requirements; "I now avoid steering"](https://github.com/openai/codex/issues/45077)

**So:** a status only changes when a source says so: a transcript line, an SDK message, a Slack reply. Jev checks every "done" against the evidence in the transcript and labels it *verified* or *unverified*. The voice agent may only report status a tool just returned. Steering is confirmed per session ("sent to the flaky test session").

## 3. Never talk over the human; speak when something changes

**Heard:** Assistants cut in when you pause for breath, can't be interrupted without ending the call, and keep saying "mm-hmm" or "still here" after being asked for quiet. At the same time, people want a signal when something is done or needs them.

- [Push-to-talk request, open since May 2025](https://community.openai.com/t/urgent-voice-mode-needs-push-to-talk-feature-to-prevent-interruptions/1266130)
- [Can't interrupt replies; stop ends the whole call](https://github.com/openai/codex/issues/56881)
- [Filler continues after a request for silence](https://github.com/openai/codex/issues/60259)
- ["Play a sound when Codex finishes", 224 reactions](https://github.com/openai/codex/issues/3962)

**So:** background news is queued and delivered at a pause Jev judges open ("has the human finished their thought?"). Never while someone is talking: that's a hard rule, not a judgment. Push-to-talk on Space, a quiet mode, and small earcons (a click when work starts, a rising chime when done, two pings when something needs you) instead of spoken filler.

## 4. Talk to decide, look to check

**Heard:** Everyone keeps a screen somewhere. People want visuals and text during the call, not after it. One voice agent read a percent-encoded URL aloud for ten minutes.

- [Diagrams only appear after ending the call](https://github.com/openai/codex/issues/48503)
- [Voice read a 4,000-character URL aloud](https://github.com/anthropics/claude-code/issues/110193)

**So:** code, paths, URLs, IDs and diffs are marked as for-understanding-only in everything the voice agent sees, and it describes them in plain words. The exact text goes on the shared screen.

## 5. Approvals: explicit in both directions

**Heard:** Silence and background noise treated as "OK, confirmed". Voice approvals rejected where typed ones pass. Agents auto-answering their own questions after 60 seconds.

- [Voice treats silence as confirmation](https://github.com/openai/codex/issues/59226)
- [Disable the 60-second auto-resolve, 227 reactions](https://github.com/openai/codex/issues/28969)

**So:** Parley describes what will run and requires an explicit yes. The approve tool refuses without one. Pending approvals never time out into a yes.

## 6. Supervision is the bottleneck, so brief, don't narrate

**Heard:** People who run agents in parallel settle at two to four, and describe supervising more as exhausting.

- [Simon Willison on parallel coding agents](https://simonwillison.net/2025/Oct/5/parallel-coding-agents/)
- [Addy Osmani on the cognitive load of parallel agents](https://addyosmani.com/blog/cognitive-parallel-agents/)

**So:** Parley leads with what needs you, one item at a time: context in order, its recommendation, then a single question. It waits for your answer before moving on, and stays quiet about routine progress. The rail sorts by attention, not by recency.

## 7. Opinionated, not argumentative

**Heard:** "You're absolutely right!" sycophancy is hated in text too ([1,374 reactions](https://github.com/anthropics/claude-code/issues/3382)). But people also complain about agents that override their decisions and voices that sound condescending.

**So:** Parley has a point of view and states its confidence ("I'd stub it, about 70 percent sure"), then lets you decide. It pushes back only when Jev flags an instruction as destructive or contradicted by the evidence. The stance is a setting: `gentle`, `direct` (default) or `devils-advocate`.

## 8. One assistant, wherever you're looking

**Heard:** Voice sessions are a different, poorer assistant than text: missing context, starting "projectless".

- [Voice loses chat context; dictation keeps it](https://github.com/openai/codex/issues/62855)

**So:** the voice agent and the web app read the same server state. What's on screen is what Parley knows.

## Open questions we haven't answered

- Do people who aren't engineers (founders, operators) want voice delegation, and for what? Almost all the evidence comes from engineers.
- Is a chime, a haptic, or one spoken line the best "done" signal? People want control, so Parley makes earcons optional.
- How much of this belongs on a phone, away from the desk? Parley is desk-first today.
