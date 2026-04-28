# Slack → local PC → Cursor CLI bridge

A small [Socket Mode](https://slack.dev/bolt-js/concepts#socket-mode) app that listens for **app mentions** in Slack, validates a local workspace path or alias, then runs the Cursor [`agent` CLI](https://www.cursor.com/docs/cli/overview) in **print** mode and posts the result (trimmed) back in the same thread.

**This is not an official Cursor product.** Run it only on a machine you control, with strict allowlists.

## Prerequisites

- **Node.js 18+** on the PC that will run the bridge (must stay on for Slack to work).
- **Slack** workspace permission to create/install an app (or an admin to approve it).
- **Cursor CLI** installed and authenticated for your user, for example:

  ```powershell
  irm 'https://cursor.com/install?win32=true' | iex
  agent login
  ```

  Ensure the CLI works for the same Windows user that runs the bridge. The installer often puts the binary under `%USERPROFILE%\.local\bin`. If `agent` is not on your system `PATH` for non-interactive processes, set **`CURSOR_AGENT_CMD` in `.env` to the full path** to `agent.exe`, for example:

  `C:\Users\You\.local\bin\agent.exe`

  The bridge prepends `.local\bin` to the child `PATH` when that folder exists, but a full path in `CURSOR_AGENT_CMD` is the most reliable. If the CLI is only installed inside **WSL**, the bridge (running in Node on Windows) cannot use it; install the Windows native script above or point `CURSOR_AGENT_CMD` at a wrapper you control.

## Slack app (dashboard)

1. Open [https://api.slack.com/apps](https://api.slack.com/create) and create an app (from scratch is fine for development).
2. **Socket Mode**: enable it and create an **App-Level Token** with the `connections:write` scope. Put it in `SLACK_APP_TOKEN` (`xapp-...`).
3. **OAuth & Permissions** — **Bot Token Scopes** (suggested):
   - `app_mentions:read`
   - `chat:write`
   - `reactions:write` (adds a happy / sad reaction on the prompt @mention when the run finishes)
   - `channels:history` (if the bot must read prior thread context; optional for this bridge)
   - `im:read` / `im:write` (only if you use DMs)
4. **Event Subscriptions**: enable **app_mention** in **Subscribe to bot events**.
5. **Install the app** to the workspace, copy the **Bot User OAuth Token** into `SLACK_BOT_TOKEN` (`xoxb-...`).
6. In **Basic Information** → **App Credentials**, copy **Signing Secret** to `SLACK_SIGNING_SECRET`.
7. In Slack, **invite the bot** to a channel: `/invite @YourBotName`.

## Configuration

1. Copy `.env.example` to `.env` in this folder and fill in tokens and allowlists.
2. `ALLOWED_SLACK_USER_IDS` is **required** and must list your Slack user ID (Profile → … → **Copy member ID**). If empty, the bridge **denies everyone**.
3. `ALLOWED_SLACK_CHANNEL_IDS` is optional. If set, the bot only responds in those channel IDs; leave unset to allow any channel where the bot is present.
4. `ALLOWLIST_ROOTS`: absolute paths. Any resolved workspace (relative path, alias, or allowed absolute) must end up under one of these roots after `realpath` matching.
5. **Aliases (optional, legacy):** copy [config/workspaces.example.json](config/workspaces.example.json) to `config/workspaces.json`, edit mappings, and set `WORKSPACES_JSON=config/workspaces.json` in `.env`.
6. **`BRIDGE_DEFAULT_WORKSPACE`:** optional. Used when the message has **no** `@` path (see below), for example a general question with no file or folder in mind. The folder must still sit under `ALLOWLIST_ROOTS`.

## Message format (in the mention text)

`WORKSPACE:` and `WORKSPACE_ALIAS:` are **optional**. The usual form is: write your question in natural language, and point at a file or folder with a **single** `@` immediately before an **absolute** path. Everything else in the message is the prompt to the agent.

**With a file or project path (Windows or Unix):**

```text
@YourBot
Describe the following file in the project @C:\Users\You\Project\src\main\java\Example.java
```

The bridge turns the `agent` **workspace** into the folder that contains that file (or the folder itself if you @-reference a directory). The full path is also passed in the prompt for context.

**General question, no file in the message:** set `BRIDGE_DEFAULT_WORKSPACE` in `.env` to an allowed project folder, then:

```text
@YourBot
Tell me about what Cursor can do in simple words.
```

**Optional legacy form** (still supported): if the text looks like both a `WORKSPACE` / `WORKSPACE_ALIAS` line and a `PROMPT:` block, the old parser is used. Example: `WORKSPACE: myrepo\api` and `PROMPT:` on separate lines, as before.

**Replies and reactions:** the bot includes a few **emoji** in its thread replies. When the run finishes, it adds a **reaction** on **your** message (the @mention that contains the prompt), not on the bot’s “Got it” or result posts: default `grinning` on success (exit code 0) and `disappointed` on failure. Override with `SLACK_REACTION_OK` and `SLACK_REACTION_ERR` in `.env` (Slack short names, without colons).

The bridge only strips Slack user mentions of the form `<@U…>`; a literal `@C:\` path is left intact.

## Build and run

```powershell
cd slack-cursor-bridge
npm install
npm run build
npm start
```

Keep this process running (a terminal, `nssm`, a scheduled “at logon” job, or similar) while you use the bridge from Slack.

- **PORT**: the Bolt app still starts a small HTTP server; default `0` (OS-assigned) is enough for Socket Mode. Change if your environment needs a fixed port.
- **AGENT_TIMEOUT_MS**: optional; `0` means no kill timeout.
- **`AGENT_MODEL`**: passed to the CLI as `--model`. Defaults to **`auto`**, which lets Cursor pick a cost-efficient model. Run `agent --list-models` locally; you can set a **smaller** id for Q&A. Set to `none` or `-` to leave the default entirely to the CLI (no flag).

## Security

- Treat all Slack text as **untrusted**. The bridge enforces `ALLOWLIST_ROOTS`, rejects `..` in relative paths, and logs a **SHA-256 (short) hash** of the prompt, not the full text, to `audit.log` by default.
- **Concurrent runs**: a single **in-process lock** per resolved workspace path prevents two overlapping `agent` runs in the same folder. A second request gets a “Skipped” message.
- For teams, add per-user and per-channel restrictions and only install the app where needed.

## Development

```powershell
npm test
```

## Troubleshooting (Windows)

- If `agent` is not found, add it to `PATH` or set `CURSOR_AGENT_CMD` to a full path.
- The bridge spawns the CLI with your user environment. Run `agent status` in the same account before relying on the bridge.
- `shell: true` is used on Windows when spawning the CLI to improve PATH resolution for `agent.cmd`‐style shims. Prefer explicit `CURSOR_AGENT_CMD` if you want a fixed binary.

## License

The bridge code in this directory is part of the repository that contains it; use and modify it under the same terms as the parent project, or add a license of your choice.
