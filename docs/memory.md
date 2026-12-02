# What Parley remembers

The voice model's context rolls, and every call starts empty, so Parley used to repeat itself: it re-briefed the same approval at the start of every call, and on long calls it gave news it had already given. Two layers now stop that.

**Within a call**, the news desk never says the same piece of news twice (see [interruptions.md](interruptions.md)).

**Across turns and calls**, the server keeps a small record per session in `~/.parley/memory.json`:

- **told**: what Parley told the human about the session. The voice agent records it when it passes on news, hands news over (`catch_up`, `step_back`), or looks a session up to brief it (`session_details`).
- **decided**: what the human decided about it. Approving or denying, sending an instruction, stopping a session and starting one are recorded by the server as they happen. Decisions only said out loud ("leave it till tomorrow", "go with option two", "drop it") are recorded by the new `remember` tool.

The record is fed back wherever Parley talks about a session:

- every brief (news, `session_details`, `GET /api/sessions/{id}`) ends with "You already told them: … (12 min ago)" and "They decided: … (Eirik, 1 h ago)";
- the desk agenda, which the greeting and `list_sessions` use, shows the same for each session that needs the human;
- news keys told on an earlier call aren't volunteered again on the next.

The persona has a short "Memory" section. It says not to repeat what the human has heard: say it's still waiting and what changed. It says to go by what they decided, and not to re-ask a question they settled. And it says to call `remember` for decisions no other tool records.

The record keeps 12 entries of each kind per session and the 200 most recently touched sessions. It is never a status: status still comes only from the session itself. Demo mode keeps it in memory only.
