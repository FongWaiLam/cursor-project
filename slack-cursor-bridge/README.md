# Slack → local PC → Cursor bridge

A small [Socket Mode](https://slack.dev/bolt-js/concepts#socket-mode) app that listens for **app mentions** in channels (and **plain messages** in 1:1 and group DMs, plus **opt-in** plain messages in specific public/private channels via `BRIDGE_PLAIN_MESSAGE_CHANNEL_IDS`), validates a local workspace path or alias, then runs a **Cursor agent** against that folder and posts the result (trimmed) back in the same thread.

**Default runtime:** [`@cursor/sdk`](https://cursor.com/docs/api/sdk/typescript) **local** agents (`CURSOR_API_KEY` required). Set **`BRIDGE_AGENT_BACKEND=cli`** to use only the Cursor [`agent` CLI](https://www.cursor.com/docs/cli/overview) in **print** mode (`agent -p`) with no API key.

**This is not an official Cursor product.** Run it only on a machine you control, with strict allowlists.

## Prerequisites

- **Node.js 18+** on the PC that will run the bridge (must stay on for Slack to work).
- **Slack** workspace permission to create/install an app (or an admin to approve it).
- **Cursor API key** (default backend): create a key at [Cursor Cloud Agents / API keys](https://cursor.com/dashboard/cloud-agents) and set **`CURSOR_API_KEY`** in `.env`. The SDK runs **local** agents with `cwd` set to your resolved workspace (same machine as the bridge).
- **Cursor CLI** (optional, for `BRIDGE_AGENT_BACKEND=cli` or for `agent login` / local tooling), for example:

  ```powershell
  irm 'https://cursor.com/install?win32=true' | iex
  agent login
  ```

  Ensure the CLI works for the same Windows user that runs the bridge when you use **cli** mode. The installer often puts the binary under `%USERPROFILE%\.local\bin`. If `agent` is not on your system `PATH` for non-interactive processes, set **`CURSOR_AGENT_CMD` in `.env` to the full path** to `agent.exe`, for example:

  `C:\Users\You\.local\bin\agent.exe`

  The bridge prepends `.local\bin` to the child `PATH` when that folder exists, but a full path in `CURSOR_AGENT_CMD` is the most reliable. If the CLI is only installed inside **WSL**, the bridge (running in Node on Windows) cannot use it; install the Windows native script above or point `CURSOR_AGENT_CMD` at a wrapper you control.

## Slack app (dashboard)

1. Open [https://api.slack.com/apps](https://api.slack.com/create) and create an app (from scratch is fine for development).
2. **Socket Mode**: enable it and create an **App-Level Token** with the `connections:write` scope. Put it in `SLACK_APP_TOKEN` (`xapp-...`).
3. **OAuth & Permissions** — **Bot Token Scopes** (suggested minimum):
   - `app_mentions:read`
   - `chat:write`
   - `reactions:write` (adds a happy / sad reaction on the user’s prompt message when the run finishes)
   - **History** (required whenever the bridge reads prior messages for context via `conversations.history` / `conversations.replies`):
     - `channels:history` — public channels
     - `groups:history` — private channels (`G…` IDs)
     - `im:history` — 1:1 DMs with the bot (`D…` IDs)
     - `mpim:history` — group DMs / multiparty IMs (subscribe to `message.mpim`; conversation id is often `G…` with `channel_type: mpim`)
   - Optional: `im:read` / `im:write` — listing or opening IMs; **they do not replace** `im:history` for reading message bodies.
   - Optional: `users:read` — resolves **member display names** in fetched Slack history (otherwise lines show raw `U…` ids, including your app’s bot user when it posts with a `user` field).
   - Optional: `bots:read` — resolves **`bot_id`** to an app name when a bot message has no `username` / `bot_profile.name` (otherwise the bridge labels those lines `Bot`).
4. **Event Subscriptions** — under **Subscribe to bot events**, add:
   - **`app_mention`** — required for @mentions in channels (and DMs when the user @mentions the bot).
   - **`message.im`** — plain messages in **1:1 DMs** (no `@` needed).
   - **`message.mpim`** — plain messages in **group DMs**.
   - **`message.channels`** — if you set **`BRIDGE_PLAIN_MESSAGE_CHANNEL_IDS`** for **public** channels: plain messages there (no `@` needed).
   - **`message.groups`** — same for **private** channels (`G…` ids that are workspace channels, not mpims).

   After adding scopes or events, **reinstall / re-authorize** the app to the workspace so the bot token picks up the new grants.

   **Duplicate handling:** if someone @mentions the bot in a DM or channel, Slack may deliver both `app_mention` and `message`. The bridge skips the `message` handler when the text contains a mention of the bot user so the request is handled once.
5. **Install the app** to the workspace, copy the **Bot User OAuth Token** into `SLACK_BOT_TOKEN` (`xoxb-...`).
6. In **Basic Information** → **App Credentials**, copy **Signing Secret** to `SLACK_SIGNING_SECRET`.
7. In Slack, **invite the bot** to a channel: `/invite @YourBotName`.

## Configuration

1. Copy `.env.example` to `.env` in this folder and fill in tokens and allowlists.
2. **`CURSOR_API_KEY`**: required for the default **SDK** backend. Optional if you set **`BRIDGE_AGENT_BACKEND=cli`**.
3. `ALLOWED_SLACK_USER_IDS` is **required** and must list your Slack user ID (Profile → … → **Copy member ID**). If empty, the bridge **denies everyone**.
4. `ALLOWED_SLACK_CHANNEL_IDS` is optional. If set, the bot only responds in those channel IDs (include **`C…` / `G…` / `D…`** IDs if you restrict public channels, private channels, or DMs); leave unset to allow any channel or DM where the bot is present.
5. **`BRIDGE_PLAIN_MESSAGE_CHANNEL_IDS`** (optional): comma-separated **`C…` / `G…`** channel ids where **every** qualifying plain message (no `@bot`) starts a bridge run—**opt-in only**; leave unset so channel traffic never triggers the agent except via `@mention`. Must still pass `ALLOWED_SLACK_USER_IDS` and (if set) `ALLOWED_SLACK_CHANNEL_IDS`. Subscribe to **`message.channels`** / **`message.groups`** in Slack when you use this.
6. `ALLOWLIST_ROOTS`: absolute paths. Any resolved workspace (relative path, alias, or allowed absolute) must end up under one of these roots after `realpath` matching.
7. **Aliases (optional, legacy):** copy [config/workspaces.example.json](config/workspaces.example.json) to `config/workspaces.json`, edit mappings, and set `WORKSPACES_JSON=config/workspaces.json` in `.env`.
8. **`BRIDGE_DEFAULT_WORKSPACE`:** optional. Used when the message has **no** `@` path (see below), for example a general question with no file or folder in mind. The folder must still sit under `ALLOWLIST_ROOTS`.

## Message format (in the mention text)

`WORKSPACE:` and `WORKSPACE_ALIAS:` are **optional**. The usual form is: write your question in natural language, and point at a file or folder with a **single** `@` immediately before an **absolute** path. Everything else in the message is the prompt to the agent.

**With a file or project path (Windows or Unix):**

```text
@YourBot
Describe the following file in the project @C:\Users\You\Project\src\main\java\Example.java
```

The bridge turns the resolved **workspace** folder into the folder that contains that file (or the folder itself if you @-reference a directory). The full path is also passed in the prompt for context.

**General question, no file in the message:** set `BRIDGE_DEFAULT_WORKSPACE` in `.env` to an allowed project folder, then:

```text
@YourBot
Tell me about what Cursor can do in simple words.
```

**Optional legacy form** (still supported): if the text looks like both a `WORKSPACE` / `WORKSPACE_ALIAS` line and a `PROMPT:` block, the old parser is used. Example: `WORKSPACE: myrepo\api` and `PROMPT:` on separate lines, as before.

**Replies and reactions:** the bot includes a few **emoji** in its thread replies. When the run finishes, it adds a **reaction** on **your** prompt message (the channel @mention line, the DM / group-DM line, or a **plain channel** line when that channel is listed in `BRIDGE_PLAIN_MESSAGE_CHANNEL_IDS`), not on the bot’s “Got it” or result posts: default `grinning` on success and `disappointed` on failure. Override with `SLACK_REACTION_OK` and `SLACK_REACTION_ERR` in `.env` (Slack short names, without colons). The **result** message is the agent’s answer text only (no exit-code / stdout labels).

**DMs and group DMs:** with `message.im` / `message.mpim` enabled, you can send a **plain** message (no `@YourBot`) in a 1:1 DM or group DM; the same path rules and `BRIDGE_DEFAULT_WORKSPACE` apply as for mentions.

**Opt-in channel plain messages:** set **`BRIDGE_PLAIN_MESSAGE_CHANNEL_IDS`** to one or more **`C…` / `G…`** ids (invite the bot to those channels). Plain messages there invoke the bridge like a DM—still subject to `ALLOWED_SLACK_USER_IDS` and optional `ALLOWED_SLACK_CHANNEL_IDS`. Add **`message.channels`** and/or **`message.groups`** bot events in Slack. There is **no** built-in rate limit; every human message in those channels can start an agent run—use a dedicated low-traffic channel if needed.

The bridge only strips Slack user mentions of the form `<@U…>`; a literal `@C:\` path is left intact.

### Recent channel / DM context (heuristic)

For incoming **mentions, DMs, and opt-in plain channel messages**, the bridge can fetch recent messages from the same channel or DM thread and append them to the agent prompt **only when needed** (for example follow-ups like "continue", "as discussed", replies in an existing thread, or explicit time ranges).

- Default lookback: up to the last 7 days
- Message budget: up to 20 context messages (fetched in pages of 20; it keeps paging older messages only if filtering leaves too few)
- Sources: **`conversations.history`** (channel timeline) and **`conversations.replies`** (for the message’s `thread_ts`), merged and deduped by `ts`, then the **20 most recent** qualifying lines are appended (channel activity can crowd out older thread lines when the cap is hit). **Thread replies:** when your prompt is posted **inside a thread** (`thread_ts` ≠ message `ts`), the bridge fetches **`conversations.replies` for that thread only**—it does **not** merge the main channel timeline, so GCP/alerts spam in the channel does not crowd out the thread you are answering in.
- Exclusions: Slack join/leave system messages are ignored
- **Speaker labels:** member messages use **display name** via `users.info` when the token has `users:read` (otherwise the raw `U…` id). Bot messages without a member `user` use `bot_profile.name`, then **`username`**, then `bots.info` if you add `bots:read` (else the literal `Bot`). Messages from your **Slack app bot user** still have a `user` field, so they get the same name resolution as people.
- The prompt sent to the agent places the **Slack transcript first**, then your question, with explicit instructions so the model treats the block as Slack API data—not “this Cursor thread only.”

### Follow-up questions and provisional answers

The bridge adds short **behavior requirements** to the agent prompt so a single Slack reply can include a clearly labeled **Provisional** answer plus **1–3 follow-up questions** when:

- the user is in a **plain DM / group-DM** thread, or an **opt-in plain channel** (`channel_plain`), or
- the prompt looks **underspecified** (for example very short), or
- **Slack history** was requested by heuristics but could not be read or had no matches.

## Build and run

```powershell
cd slack-cursor-bridge
npm install
npm run build
npm start
```

Keep this process running (a terminal, `nssm`, a scheduled “at logon” job, or similar) while you use the bridge from Slack.

- **PORT**: the Bolt app still starts a small HTTP server; default `0` (OS-assigned) is enough for Socket Mode. Change if your environment needs a fixed port.
- **AGENT_TIMEOUT_MS**: optional; `0` means no kill timeout (SDK runs are cancelled with `run.cancel()` when supported).
- **`BRIDGE_AGENT_BACKEND`**: `sdk` (default) or `cli`.
- **`AGENT_MODEL`**: passed to **`agent --model`** in CLI mode (default **`auto`** is valid there). For **SDK** mode, `auto` and empty are mapped to **`default`** (the local SDK does not accept `auto`). Use any id from the SDK error list or `Cursor.models.list()` — for example `composer-2`, `gpt-5.4-mini`. Set to `none` or `-` in **CLI** mode only to omit `--model` entirely.

## Workflow webhooks (optional)

When **`BRIDGE_WEBHOOK_URL`** is set, the bridge **POSTs JSON** (fire-and-forget, non-blocking for Slack) for lifecycle events so you can drive Zapier, internal automation, or log pipelines. Failures are logged at **warn** level and do not affect the Slack reply path.

| `type` | When |
|--------|------|
| `inbound` | After allowlist checks pass; agent not started yet. |
| `parse_error` | Message did not parse (includes `error`). |
| `path_error` | Workspace path failed validation (includes `error`). |
| `context_error` | Prior Slack context was requested but **Slack API read failed** (includes `context_read_failed_reason` / `error`, `workspace` when known). |
| `agent_ok` | Agent finished with exit code `0` (`exit_code`, `log_file`, `workspace`). |
| `agent_fail` | Workspace lock **skipped** the run (`blocked`, `error`) **or** agent exited non-zero (`exit_code`, `log_file`, `error`). |

Each body includes **`schema`: `slack-cursor-bridge.workflow/v1`**, **`ts`** (ISO 8601), **`channel`**, **`user`**, **`thread_ts`**, **`prompt_message_ts`**, **`surface`** (`channel_mention` \| `channel_plain` \| `dm_plain`), and optional **`agent_backend`**. Prompt text is **not** included (same privacy stance as `audit.log`).

Optional **`BRIDGE_WEBHOOK_SECRET`**: sent as `Authorization: Bearer <secret>`. **`BRIDGE_WEBHOOK_TIMEOUT_MS`**: per-request timeout (default `10000`).

## Channel-wide triggers without @mention (opt-in)

By default, **public and private workspace channels** only run the bridge on **`app_mention`**. To allow **plain** messages (no `@bot`) in specific channels, set **`BRIDGE_PLAIN_MESSAGE_CHANNEL_IDS`** to those **`C…` / `G…`** ids and subscribe to **`message.channels`** / **`message.groups`** in **Event Subscriptions** (see the Slack app section above). Messages that include an `@` mention of the bot are still handled once via **`app_mention`** (the `message` path skips when the bot user id appears in the text).

**Not implemented:** keyword-only triggers, global “all channels” plain mode without an explicit id list, and in-process rate limiting—use a dedicated channel and `ALLOWED_SLACK_CHANNEL_IDS` / `ALLOWED_SLACK_USER_IDS` to limit blast radius.

## Security

- Treat all Slack text as **untrusted**. The bridge enforces `ALLOWLIST_ROOTS`, rejects `..` in relative paths, and logs a **SHA-256 (short) hash** of the prompt, not the full text, to `audit.log` by default. **`BRIDGE_PLAIN_MESSAGE_CHANNEL_IDS`** turns every human message in those channels into a potential agent run—only enable on channels you control.
- **Concurrent runs**: a single **in-process lock** per resolved workspace path prevents two overlapping agent runs in the same folder. A second request gets a “Skipped” message.
- For teams, add per-user and per-channel restrictions and only install the app where needed.

## Development

```powershell
npm test
```

## Troubleshooting (Windows)

- **Plain channel (no `@bot`) never runs:** On startup, confirm the log line lists your channel id (e.g. `C0B0FKMGU56`). If it is missing, fix **`BRIDGE_PLAIN_MESSAGE_CHANNEL_IDS`**. In the Slack app, add **`message.channels`** (public) and/or **`message.groups`** (private), reinstall the app, and **`/invite` the bot** into that channel—Slack usually does not deliver channel `message` events to the bot until it is a member. If **`ALLOWED_SLACK_CHANNEL_IDS`** is set, include that channel’s id there too.
- **Prompt / Slack context debugging:** set `BRIDGE_DEBUG_PROMPT=1` in `.env` and restart. The bridge logs (1) filtered **`SlackMessage[]`** from channel history and thread replies **before** dedupe, (2) the **merged** list after the cap, and (3) the **full string** sent to the agent (may include secrets—turn off after debugging). If the “no matching messages” ℹ️ post never appears in Slack, check the console for `[slack-bridge] chat.postMessage … failed`.
- If you use **cli** mode and `agent` is not found, add it to `PATH` or set `CURSOR_AGENT_CMD` to a full path.
- **SDK** mode: confirm `CURSOR_API_KEY` is set; startup fails fast if it is missing while `BRIDGE_AGENT_BACKEND` is `sdk`.
- The bridge spawns the CLI with your user environment when using **cli** mode. Run `agent status` in the same account before relying on that path.
- `shell: true` is used on Windows when spawning the CLI to improve PATH resolution for `agent.cmd`‐style shims. Prefer explicit `CURSOR_AGENT_CMD` if you want a fixed binary.

## License

The bridge code in this directory is part of the repository that contains it; use and modify it under the same terms as the parent project, or add a license of your choice.
