# Mission Control

A localhost page that replays what a Claude Code session is doing, as it happens. It tails the session logs in `~/.claude/projects` and types each edit into a code pane the way a person would: lines that get replaced flash red and disappear, then the new lines type in one at a time. It keeps a file tree and a timeline of every step (edits, commands, file reads, searches) you can scrub. Bevo, a longhorn in the corner, explains each step in two plain sentences: what Claude just did and why, written so someone who doesn't code could follow it.

There is also a nudge box: type a message and a hook delivers it to the session before its next step (or at the end of its turn). Nudges always arrive, but a session may treat one as untrusted and ignore it, subagents especially. Once a turn has ended, a nudge comes back as idle instead of queued (type in the chat then), so a late one can't land in some later, unrelated turn.

The **Projects** button lists every git repo in your code folder and lets you read any file in it, read-only. It only shows files git tracks, so ignored files like `.env` never appear, and file contents go through the same secret masking.

![Mission Control on a demo session: chapters in the timeline, Bevo explaining line 13, and the Story panel with each step explained](docs/screenshots/mission-control.png)

## Learning from a session

**Pick a session.** The picker in the header lists today's and yesterday's sessions, with their helpers, and filters by title or folder (`Cmd+K` or `/`). With **Follow active** on, the page moves to whichever session is editing or running commands. Picking one yourself holds it for a while, and a chip offers **stay here**.

**Read it in chapters.** The **Story** button lists every step, grouped under what you asked and into chapters: Explore, Build, Test, Fix, Run. Test runs show ✓ or ✗, and a failed one shows the error line. Each finished chapter gets a one-sentence summary. Click a step to jump to it, or copy the whole story as text, so you can answer "what did it actually do?" in a meeting yourself.

**Ask when you're stuck.** Press **Explain** on any step that has no explanation yet. The box at the bottom asks Bevo about the session, and **Nudge Claude** switches it to the nudge box. To ask about code, hover a line (or select a few) and press **? ask**. From the keyboard, arrow to a line and press Enter. Asking Bevo never sends anything to the session.

**Set your level.** **Beginner** (the default) uses everyday words and no code. **Learner** names the concept and why it's done that way. **Dev** is terse and talks patterns and trade-offs. New explanations follow the level; ones already written stay as they are.

**Words you've seen.** Terms Bevo explains collect under the file tree. Click one to see its meaning again.

**Recap.** One page on what got built, how it went (including what failed and how it was fixed), the files touched, words to know and the questions you asked. Download it as Markdown or copy it. If you keep notes in a folder, **Save to vault** writes it to `mission-control/` inside that folder. The button shows only when the folder exists: `~/code/second-brain/raw`, or whatever `MC_VAULT` points to.

Ask Bevo and Recap use the `claude` CLI with your own login, so run `claude` once and sign in first. They count toward your Claude plan, run with no tools and aren't saved as sessions. This is true even when Ollama does the narrating. Bevo's words are saved under `MC_HOME`, so they're still there after a reload.

## Install

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run mission-control install-hook
```

`install-hook` adds a PostToolUse and a Stop hook to `~/.claude/settings.json`. It shows you the exact diff and asks before writing anything. `uv run mission-control uninstall-hook` removes it. The page still shows edits without the hook, but nudges sit at queued and then expire, since nothing picks them up.

The hook command is an absolute path into this repo's `.venv`. Run `uv run mission-control uninstall-hook` before you move or delete the repo or its `.venv`, or every Claude Code session will try to run a file that isn't there.

## Run

```
uv run mission-control
```

It prints a URL with a local access key. The key is saved in `MC_HOME` and reused on every start, so treat that URL like a password. Open it once; after that a cookie keeps you in. The default port is 7788.

To keep it running from login, and have it open itself when Claude starts editing:

```
uv run mission-control install-agent     # LaunchAgent: starts now and at login, logs to ~/Library/Logs/mission-control/
uv run mission-control uninstall-agent
```

When a session starts editing and no page is open, it opens the page behind your current window, straight to that session. It waits 60 s after any page connects or disconnects (so restarts and reloads don't count as closed), opens at most once every 30 minutes, and won't open another until you've actually looked at a Mission Control page. Set `MC_AUTO_OPEN=off` to turn it off. The agent doesn't see your shell's environment variables, so `MC_NARRATOR=haiku` and `ANTHROPIC_API_KEY` don't reach it.

| Variable | Default | What it does |
|---|---|---|
| `MC_PORT` | `7788` | Port to listen on (always on 127.0.0.1). |
| `MC_HOME` | `~/.claude/mission-control` | Where the key, the nudge inbox and saved explanations live. |
| `MC_PROJECTS` | `~/.claude/projects` | Where Claude Code session logs are read from. |
| `MC_AUTO_OPEN` | `on` | `off` stops it opening the page when a session starts editing. |
| `MC_CODE_ROOT` | `~/code` | Folder whose git repos the Projects button lists. |
| `MC_NARRATOR` | `auto` | `auto` uses Ollama if it's running, otherwise the `claude` CLI. Or force `ollama`, `claude` or `haiku` (API key). |
| `MC_NARRATOR_MODEL` | `qwen3-coder:30b` (Ollama), `haiku` (claude CLI), `claude-haiku-5-5` (haiku) | Model Bevo uses. |
| `MC_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama endpoint. |
| `MC_ASK_MODEL` | `sonnet` | `claude` CLI model for Ask Bevo and Recap. |
| `MC_VAULT` | `~/code/second-brain/raw` | Folder that Save to vault writes into. |
| `ANTHROPIC_API_KEY` | none | Only read when `MC_NARRATOR=haiku`. |

No Ollama? Nothing to set up: with the default `auto`, Bevo uses the `claude` CLI you're already logged into (Haiku, safe mode, no tools, nothing saved as a session). That takes about 4 s a step and counts toward your Claude plan. If no model answers, Bevo falls back to Claude's own note for that step.

## Measured

- Ask Bevo: p50 7.2 s, p95 9.0 s over 10 real questions (`sonnet`, 0 errors).
- Chapter summaries for a 132-step session with the local Ollama narrator: the first in 0.8 s, all 20 in 8.1 s.
- Steps left without a chapter label: 11.8% across the 5 latest sessions.
- axe is clean with the picker, ask card and recap open, at 390 and 1280 px and at 200% text.

## Numbers

Measured on an M5 Max, Chromium via Playwright, synthetic Edit events appended to a temp log:

- Hook overhead: 17.6 ms p95 (16.1 ms p50) over 200 runs with an empty inbox. Most of that is Python starting up.
- Log append to the edit showing in the page: 231 ms p95 (105 ms p50) over 20 trials. The watcher polls every 250 ms, so that is most of the gap.
- Bevo's bubble from edit result to bubble on screen: 639 ms median over 12 edits on `qwen3-coder:30b`. The first one took 6.5 s because the model had to load; the other eleven ranged from 604 to 770 ms.

- Explanations, on 12 real steps from my own sessions (4 edits, 4 commands, 4 reads/searches) with `qwen3-coder:30b`: the old prompt explained only the 4 edits, at 33 words on average. The current one explains all 12, at 21 words on average.
- Typing: an edit types at 20 ms a character, sped up so no single edit takes more than 10 s (2.5 s when several edits are queued behind it).

Method and raw numbers are in the [design spec](docs/superpowers/specs/2026-11-24-mission-control-design.md).

## Security

- The server binds to 127.0.0.1 only.
- Every request needs the random key, passed once in the URL and then held in an HttpOnly, SameSite=Strict cookie.
- POSTs are rejected unless their Origin matches, and nudges are capped at 2,000 characters.
- Secrets are masked before anything leaves the server, and Bevo's model only sees masked text and has no tools. Masking is best-effort: it catches common key formats, secret-looking assignments and high-entropy strings, not everything.

## Vendored

highlight.js 11.12.0, copied into `static/vendor/`. There is no build step.

## Later

- Timelapse export of a session
- Phone access through `tailscale serve`
