# Jarvis

A personal assistant for your Mac that you talk to through Telegram, built on Claude.
Send text, voice notes, or files. It runs commands, opens apps, takes screenshots,
reads your eClass deadlines, sets reminders, remembers things, and can hand coding
tasks to Claude Code in one of your projects.

## Setup

```bash
uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt
```

```bash
cp .env.example .env
```

Fill in `.env`:

1. `ANTHROPIC_API_KEY` from https://console.anthropic.com
2. `TELEGRAM_BOT_TOKEN`: message @BotFather in Telegram, `/newbot`, copy the token.
3. `TELEGRAM_ALLOWED_USER_IDS`: start the bot, message it once, and it replies with your id. Paste it in and restart.
4. Optional: `DEEPGRAM_API_KEY` for voice notes, `ECLASS_ICAL_URL` for deadlines.

## Run

Telegram bot:

```bash
.venv/bin/python -m jarvis.bot
```

Terminal only, for testing without Telegram:

```bash
.venv/bin/python -m jarvis.cli
```

Telegram commands: `/new` fresh conversation, `/help` list tools.

## How it fits together

```
Telegram / CLI  ──▶  jarvis/agent.py  ──▶  Claude (thread per chat)
      ▲                    │
      │  ToolContext       ▼
      └────────────  jarvis/tools/*   (approve, send_file, send_photo, progress, reminders)
```

- `jarvis/config.py` – settings from `.env`.
- `jarvis/agent.py` – one Claude conversation per chat. Uses the SDK thread helper so
  each turn sends only new messages. Runs tools until Claude stops.
- `jarvis/tools/base.py` – the `Tool` dataclass and `ToolContext` protocol.
- `jarvis/tools/*.py` – tools, one module per area. Each exposes `TOOLS`.
- `jarvis/bot.py` – Telegram front-end. Approve/Deny inline buttons, voice notes,
  file inbox, reminders via the job queue.
- `jarvis/cli.py` – terminal front-end implementing the same `ToolContext`.
- `jarvis/voice.py` – Deepgram speech-to-text and text-to-speech.
- `jarvis/memory.py` – long-term memory in `data/memory.md`.

## Tools

| Tool | Does | Asks first |
|---|---|---|
| run_shell | Run a shell command | If it looks destructive |
| read_file, list_dir, list_inbox | Read the filesystem | No |
| write_file | Write a file | Yes |
| send_file | Send a file to the chat | No |
| open_app, open_url, notify | macOS actions | No |
| screenshot | Capture screen, send it, and look at it | No |
| remember, recall | Long-term memory | No |
| set_reminder | Message you after a delay | No |
| eclass_upcoming | Deadlines from the eClass calendar export | No |
| list_projects, run_claude_code | Delegate coding to Claude Code | Yes |

`JARVIS_APPROVAL=auto` turns the prompts off. Don't do that on a bot other people can reach.

## Adding a tool

Create a function `async def my_tool(args, ctx) -> str` in a module under `jarvis/tools/`,
wrap it in a `Tool(...)` with a name, description, and `schema(...)`, put it in that
module's `TOOLS` list, and add the module to `all_tools()` in `jarvis/tools/__init__.py`.
The description is what Claude reads to decide when to call it.

## Notes

- Screenshots need Screen Recording permission for whatever runs Python (Terminal, iTerm).
- `run_claude_code` runs `claude -p` with `--permission-mode acceptEdits`: it can edit files
  in the project but still needs approval for shell commands, so some tasks will stop early.
  Change the flag in `jarvis/tools/claude_code.py` if you want more autonomy.
- `ECLASS_TOKEN` is read but not used yet. The calendar export URL is enough for deadlines.
- Conversations live in memory. Restarting the bot or sending `/new` starts fresh;
  long-term facts persist in `data/memory.md`.

## Deploying to a server (Livops or any Docker host)

The repo has a `Dockerfile` (Python 3.11, runs `python bot.py`) and a `Procfile`
(`worker: python bot.py`). It is a polling worker and needs no web port; if the host sets
`PORT`, a small health endpoint answers `GET /health` with `200 ok`.

- Set secrets as environment variables on the host, never in the repo: `ANTHROPIC_API_KEY`,
  `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USER_IDS`, plus optional `DEEPGRAM_API_KEY`,
  `ECLASS_ICAL_URL`, `ECLASS_TOKEN` and the other settings in `.env.example`.
- State goes to `JARVIS_DATA_DIR`, else `DATA_DIR` (the Docker image sets `/data`; mount a
  persistent volume there). On Linux the inbox and projects folders default to
  `<data dir>/inbox` and `<data dir>/projects`.
- Mac-only tools (`screenshot`, `open_app`, `open_url`, `notify`) and `run_claude_code` reply
  "not available on the server" on Linux instead of failing.
- Only one instance can poll a bot token at a time. Stop the Mac copy, or give the server its
  own bot token, or both will keep hitting `Conflict: terminated by other getUpdates request`.

## Next steps

- Run it at login with a `launchd` plist so it is always on.
- Add Google Calendar or Gmail tools.
- Use `ECLASS_TOKEN` with the Moodle web service API for grades and announcements.
