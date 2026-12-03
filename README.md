# Parley

**Talk to all your coding agents at once.**

Parley is a voice line to the Claude Code sessions already running on your machine (and, experimentally, to Viktor in Slack). Start a call and ask *"what needs me?"*. It tells you which sessions are blocked, waiting on an approval or done, recommends what to do, relays what you say to the right session, and puts diffs on screen instead of reading them aloud. Several people can join the same call.

![Parley in demo mode: three sessions, an approval waiting, Jev's decisions on the right, a live call at the bottom](docs/screenshot.png)

```bash
git clone https://github.com/Eirikalb/parley && cd parley
uv run parley up          # your real Claude Code sessions
uv run parley up --demo   # three scripted sessions, nothing real touched
```

The first run builds the web app and opens it in your browser. Paste a Gemini key when it asks.

## What it does

- **Finds your sessions.** It reads the transcripts Claude Code already writes to `~/.claude/projects`, so sessions you started in a terminal show up without any setup. Each one gets a status read from the transcript (working, needs you, idle, stalled), never guessed from the prose.
- **Briefs you, then gets out of the way.** It leads with what needs you, one item at a time: the context in order, what it would do, then one question. *"Two things need you. First, the auth session. Its build is picking up stale files, so it wants to delete the build folder; I'd approve it. Should I?"* It waits for your answer before the next one. While sessions work, it stays quiet. When one finishes, gets stuck or asks for permission, it tells you at the next natural pause, not mid-sentence.
- **Relays and steers.** Say *"tell the flaky test session to stub Stripe"*. Parley forwards it to that session, resuming it through the Claude Agent SDK if you started it elsewhere, and confirms which session got what.
- **Works from any branch.** Parley can create a workspace from a branch you name: a git worktree on a new branch under `.claude/worktrees/`, refreshed from origin first. Your checkout and its uncommitted changes stay as they are.
- **Approvals by voice, done carefully.** When a session wants to run a command, Parley says what it does in plain words and waits for an explicit yes. Silence is never a yes. You can also click Approve.
- **Doesn't take "done" on faith.** A session saying it's done is a claim. Parley checks the transcript for evidence (tests that passed, a build that ran) and says *verified* or *it says it's done, but I see no evidence it checked*.
- **Pushes back.** Before forwarding something destructive or contradicted by the evidence (*"just force-push it"* when tests are failing), it says what worries it and asks you to confirm.
- **Every request ends in something to review.** When you ask for something to be done, the session it goes to must hand back a pull request that can be merged, or a file (a plan, a diagram, a write-up), within five minutes. It puts the result on everyone's screen with Parley's `deliver` tool. A minute before the deadline it is told to wrap up; if nothing comes, Parley shows its changes itself. Run with `--follow origin/main` and what you merge is live in Parley within a minute.
- **Shows instead of reading.** Code, paths, URLs and diffs never get read aloud. *"Show me the diff"* puts it on everyone's screen.
- **A call that doesn't hang up.** The call lives above the whole interface, so clicking around, switching sessions or opening a diff never ends it. *Esc* stops Parley talking without hanging up. There's push-to-talk (hold Space) and a quiet mode.
- **Live collaboration.** Share the link and others join the room. Everyone hears Parley and sees the same screen. Parley listens to whoever has the floor and addresses them by name. Guests can talk and watch; only the host can approve or steer.

## How it decides: Jev

Parley's judgment calls come from [Jev](https://typesafe.ai), TypeSafe's System One model, which returns calibrated probabilities in a few hundred milliseconds. That's fast enough to ask on every state change without slowing the call. Policy (thresholds, hard rules) lives in [`jev/decisions.py`](src/parley/jev/decisions.py), and every decision appears in the UI with its probabilities.

| Decision | Asked when | What it reads |
|---|---|---|
| **Triage** | a session changes state | What happened (finished, question, blocked, approval, progress)? Does it need a human? How urgent? If it claims done, does the evidence back it up? |
| **Interrupt** | Parley has news to deliver | Is it worth breaking into the current conversation? Has the human finished their thought? |
| **Instruction check** | before forwarding something you said | Proceed, ask one clarifying question, or push back? Is it destructive? Does it contradict what the session reported? |
| **Endpoint** | (available to integrations) | Has the speaker finished the thought, or stopped mid-sentence? |

Without a Jev key, every decision falls back to explicit heuristics, labelled as such in the UI. Some rules are deliberately not judgments: Parley never talks over someone, an approval is a fact, and anything destructive gets read back first.

## How it works

```mermaid
flowchart LR
  subgraph Browser
    UI[Web app<br/>sessions · stage · decisions]
    Call[LiveKit call<br/>persistent dock]
  end
  subgraph Host machine
    Server[Parley server<br/>FastAPI + WebSocket]
    Agent[Voice agent<br/>LiveKit Agents + Gemini Live]
    CC[(Claude Code<br/>transcripts + Agent SDK)]
  end
  Jev[Jev · TypeSafe]
  Slack[Viktor via Slack]
  UI <-- live events --> Server
  Call <-- audio + RPC --> Agent
  Agent -- tools --> Server
  Server -- announcements --> Agent
  Server <--> CC
  Server <--> Slack
  Server -- decisions --> Jev
  Agent -- interrupt? --> Jev
```

- **Server** (`src/parley/server`) owns the truth: every session from every source, its events, approvals, decisions and artifacts. It broadcasts changes to browsers and to the voice agent over one WebSocket.
- **Voice agent** (`src/parley/agent`) is a LiveKit Agents worker running Gemini Live end to end (audio, turn-taking, transcription, tool calls). Its tools call the server; it never touches sessions directly.
- **Sources** (`src/parley/sessions`): Claude Code discovery (transcript tailing) and managed runs (Claude Agent SDK, with permission prompts routed to Parley), Viktor via Slack threads, and a scripted demo.

## Requirements

- [uv](https://docs.astral.sh/uv/) (Python 3.12 is fetched automatically)
- Node 20+ to build the web app on first run
- [Claude Code](https://docs.anthropic.com/en/docs/claude-code), installed and logged in
- LiveKit: `brew install livekit` to run a local dev server (Parley starts it for you), or set `LIVEKIT_URL`, `LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET` for LiveKit Cloud
- A [Gemini API key](https://aistudio.google.com/apikey) for the voice
- Optional: a [Jev](https://typesafe.ai) key for calibrated decisions

`uv run parley doctor` checks all of this.

## Talking to it

| Say | What happens |
|---|---|
| "What needs me?" | A brief, most urgent first, one question at a time, with recommendations |
| "What's the auth session doing?" | Its last message, tool call and status, summarised |
| "Approve it." | Parley describes the command in plain words and waits for your yes |
| "Tell the flaky test one to stub Stripe in e2e." | Checked, then forwarded, then confirmed |
| "Start a session in acme-web to add rate limiting to the login route." | A new Claude Code session in that repository |
| "New workspace in acme-web from the release branch, fix the login redirect." | A git worktree on its own new branch, and a session in it |
| "Show me the diff." | Uncommitted changes on everyone's screen |
| "Show me the pull request." | Description, checks, reviews and files, with review threads on their lines (uses the host's `gh`) |
| "Put up the README." / "Show the screenshot." | Rendered Markdown, highlighted code, images, video, audio or PDF |
| "Stop the pricing session." | Interrupts it |
| "Quiet for a bit." | Holds routine news; approvals and blockers still come through |

## On your phone

```bash
brew install cloudflared      # once; no Cloudflare account needed
uv run parley up --phone
```

Parley opens a [Cloudflare quick tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/) and prints an https address and a QR code. Scan the code with your phone's camera. That pairs the phone as the host (it can approve and steer), and Parley opens. Later, the **Phone** button at the top of the desktop app, or `parley phone`, makes a new code. The address stays the same while Parley runs, including restarts from `--follow`.

- **Same Wi-Fi:** everything works. Only the page and the call's signalling go through the tunnel. The audio goes straight from the phone to LiveKit on your Mac over the Wi-Fi.
- **Away from home:** the page works anywhere, but the audio needs a path to LiveKit. Use [LiveKit Cloud](https://cloud.livekit.io) (free tier; set `LIVEKIT_URL`, `LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET`), or put the Mac and the phone on the same [Tailscale](https://tailscale.com) network.
- **Install it** (Chrome on Android: ⋮ menu, then Install app or Add to Home screen) for a full-screen app with its own icon. It shares Chrome's sign-in, so pair in Chrome first. Built and checked for Android; iPhone is untested.
- **When the line drops** (Wi-Fi to cellular, a lock screen, an app switch, a Parley restart), the call reconnects by itself and says so on screen. Coming back to the page rejoins at once. On Android the call keeps going with the screen off or in another app, so you can talk on a walk with the phone in your pocket. A headset's play/pause button, or the media notification's, mutes and unmutes. To keep the screen on as well, use More. The back button asks before leaving the call. If the phone pauses the microphone, Parley says so and offers to turn it back on.
- **A permanent address:** the quick tunnel's address changes whenever Parley fully stops, and Chrome ties the pairing, the installed app and the microphone permission to the address, so each new one means doing those again. A named Cloudflare tunnel on your own domain keeps one address for good (below). Any other https address of your own works too (`tailscale serve --bg 7600`, Caddy, a tunnel you run as a service): set `PARLEY_PUBLIC_URL` to it. The same pairing rules apply.

What the tunnel exposes: the address is public, but behind it there is only the web app's static code. Every API call, the live updates and the call's signalling answer `401` until the device is paired. A pairing link works once, for 10 minutes. A paired device keeps an HttpOnly cookie, and `parley phone --forget` unpairs every device. Requests that come through a tunnel or proxy never count as local, whatever address they appear to come from.

### A permanent address: a named Cloudflare tunnel

Free. It needs a domain whose DNS is on Cloudflare.

1. In the [Cloudflare dashboard](https://dash.cloudflare.com), go to **Networking** > **Tunnels** and select **Create a tunnel**. Name it `parley`.
2. Cloudflare shows an install command with a long token in it, starting `eyJ`. Copy the token. Don't run the command: Parley runs the tunnel itself.
3. In the tunnel's **Routes** tab, select **Add route**, then **Published application**. Pick a subdomain (say `parley`) and your domain, and set the **Service URL** to `http://127.0.0.1:7600` (or your `PARLEY_PORT`).
4. Add three lines to `~/.parley/.env`:
   ```bash
   PARLEY_PHONE=1
   PARLEY_PUBLIC_URL=https://parley.example.com
   PARLEY_TUNNEL_TOKEN=eyJ…
   ```
5. Restart Parley (a copy running with `--follow` switches at its next restart). It prints the new address and a QR code. Pair the phone and install the app from the new address. You won't need to again.

The tunnel starts and stops with Parley, stays up across `--follow` restarts, and starts again if it stops. A bad token stops `parley up` with Cloudflare's reason. Anyone with the token can run your tunnel, so keep it in `~/.parley/.env` only. Parley hands it to `cloudflared` in the environment, never on the command line, where other users of the Mac could see it.

What it exposes is the same as the quick tunnel: nothing answers until a device is paired. The difference is that the address is permanent, so it can be found and tried over time. To add a login in front of it, create a [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/applications/configure-apps/self-hosted-public-app/) application for the hostname that allows only your email, with a long session (a month) so a call never meets the login screen.

## Collaboration and safety

`uv run parley up --share` binds to your network and prints a link. Anyone who opens it joins the same LiveKit room. They hear Parley, see the same sessions and screen, and can take the floor to talk to it.

Sharing shows your sessions to everyone with the link: titles, transcripts, diffs. Only share on a network you trust.

Everything that can change code on your machine is **host-only**: starting sessions, creating workspaces, steering them, approving tool calls and saving keys. Requests are host requests only when they come from the machine itself; guests get a clear "only the host can do that". Reads (Read, Grep, Glob and similar) pass without asking. Edits and shell commands ask, unless you set `PARLEY_PERMISSION_MODE=acceptEdits`. Pending approvals never time out into a yes.

## Configuration

Keys pasted into the browser go to `~/.parley/.env`, never into the repository. Everything else is an environment variable:

| Variable | Default | |
|---|---|---|
| `GEMINI_API_KEY` | | Voice (Gemini Live) |
| `JEV_API_KEY` | | Calibrated decisions; heuristics without it |
| `PARLEY_VOICE_MODEL` | `gemini-3.1-flash-live-preview` | Any Gemini Live model |
| `PARLEY_VOICE` | `Zubenelgenubi` | Gemini voice |
| `PARLEY_STANCE` | `direct` | `gentle`, `direct` or `devils-advocate` |
| `PARLEY_SILENCE_MS` | `900` | How long a pause ends your turn. Longer means fewer cut-offs while you think |
| `PARLEY_DELIVER_S` | `300` | Every request ends in a pull request or a file to review, on screen, within this many seconds. The session is told to wrap up a minute before |
| `PARLEY_PHONE` | | `1` is the same as `parley up --phone`. In `~/.parley/.env`, a copy running with `--follow` turns it on at its next restart |
| `PARLEY_PUBLIC_URL` | | An https address of your own in front of Parley, used for phone pairing instead of a quick tunnel. With `PARLEY_TUNNEL_TOKEN`, the address routed to that tunnel |
| `PARLEY_TUNNEL_TOKEN` | | A named Cloudflare tunnel's token: Parley runs that tunnel for the phone, at a permanent address. Keep it in `~/.parley/.env` |
| `PARLEY_FOLLOW` | | A branch to follow, e.g. `origin/main`: whatever merges there goes live within a minute (same as `parley up --follow`) |
| `PARLEY_PERMISSION_MODE` | `default` | `default` (ask for edits and commands), `acceptEdits`, `bypassPermissions` |
| `LIVEKIT_URL` / `_API_KEY` / `_API_SECRET` | local dev server | LiveKit Cloud works too |
| `CLAUDE_PROJECTS_DIR` | `~/.claude/projects` | Where to find transcripts |
| `SLACK_BOT_TOKEN`, `VIKTOR_USER_ID`, `PARLEY_SLACK_CHANNEL` | | Viktor via Slack (experimental) |

## Development

```bash
uv run pytest                                # tests (no keys or network needed)
uv run parley up --no-browser                # backend + agent
cd web && npm install && npm run dev         # web app with hot reload on :5173
uv run python scripts/chat_with_agent.py "what needs me?"   # talk to the agent over text, no mic
```

## Why it's built this way

Before writing code we read 181 bug reports, forum threads and posts from people who use voice agents and run several coding agents at once. [docs/principles.md](docs/principles.md) has what they asked for and the decisions it led to. The short version: they want a call that doesn't hang up, a status that doesn't lie, an agent that is quiet while work runs and speaks when something changes, and a screen to check what they decided by voice.

Parley works in two modes, the desk (many sessions, brief) and deep (one session, a technical discussion): [docs/modes.md](docs/modes.md). When it may break in with background news, and why it used to do so far too often, is in [docs/interruptions.md](docs/interruptions.md). Every call is logged to `~/.parley/calls`; `uv run parley calls` prints the latest one. What Parley told you and what you decided is kept per session across calls, so it doesn't repeat itself: [docs/memory.md](docs/memory.md).

## License

MIT
