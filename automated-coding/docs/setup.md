# GCP Exception Dispatcher — Setup

This service receives **Google Cloud Monitoring** alerts from Slack (one or more alert channels, e.g. `C088BCBA294` and `C0B0FKMGU56`), enriches them from **GCP Error Reporting** (same data as the observability MCP `list_group_stats` / error group APIs), routes each event to a GitLab repository using **`ROUTING_MAP` JSON** (recommended) or optional **GitLab project topics** as a fallback, runs triage, then either an autonomous fix attempt (draft MR) or Slack/GitLab investigation.

**Default ingress** is **Slack Socket Mode** (same approach as `slack-cursor-bridge`): your machine connects **outbound** to Slack — no public URL, ngrok, or Cloudflare. The Cursor `agent` CLI runs **locally** against repos under `WORKSPACE_ROOT`.

Parsing of **View Error Details** links follows `slack-cursor-bridge` (`src/gcpLogEnrichment.ts`). Ingress is **Slack Socket Mode only** (no public HTTP endpoint).

## Project Setup Guide

### 1) Install dependencies

From the project root (`gcp-exception-dispatcher`):

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2) Configure environment variables

Save environment variables in the project root file:

- `gcp-exception-dispatcher/.env` (used by runtime)
- `gcp-exception-dispatcher/.env.example` (template for teammates)

The app now auto-loads `.env` through `python-dotenv` in `gcp_exception_dispatcher/config.py`.

Initialize your config file:

```powershell
copy .env.example .env
```

Then edit `.env` and set at least:

- `GITLAB_PRIVATE_TOKEN`
- `WORKSPACE_ROOT`
- **Slack Socket Mode:** `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_GCP_ALERT_CHANNEL_ID` and/or `SLACK_GCP_ALERT_CHANNEL_IDS` (see [Slack setup](#slack-setup))
- **GCP enrichment:** `GOOGLE_APPLICATION_CREDENTIALS` (or ADC on the host) and `GCP_OBSERVABILITY_ALLOWED_PROJECTS`
- **Either** `ROUTING_MAP` (JSON: exception `service` → GitLab project path) **or** `GITLAB_PROJECT_IDS` for topic-based fallback (you may use both)
- **Slack egress (optional but recommended):** `SLACK_WEBHOOK_URL` for `notify` / `investigate` alerts

### 3) Run locally

```powershell
python -m gcp_exception_dispatcher.slack_socket
```

Or:

```powershell
python -m gcp_exception_dispatcher.dispatcher
```

You should see: `starting Slack Socket Mode channels=C088BCBA294,C0B0FKMGU56 (no public URL required)` (your configured channel IDs).

### 4) Run tests

```powershell
$env:PYTHONPATH="C:/Users/fwlam/Documents/cursor-project/gcp-exception-dispatcher"
python -m unittest discover -s "C:/Users/fwlam/Documents/cursor-project/gcp-exception-dispatcher/gcp_exception_dispatcher/tests"
```

## Deployment Topology

See **[architecture-flow.md](./architecture-flow.md)** for Mermaid flowcharts and a per-step stack reference.

1. **Google Cloud Monitoring** posts to one or more Slack alert channels (configured via `SLACK_GCP_ALERT_CHANNEL_ID` and/or `SLACK_GCP_ALERT_CHANNEL_IDS`).
2. Your machine runs **`gcp_exception_dispatcher.slack_socket`** — **Socket Mode** WebSocket to Slack (outbound; works behind corporate firewall).
3. Dispatcher parses the alert (including **View Error Details** → `console.cloud.google.com/errors/detail/…?project=…`).
4. **GCP Error Reporting** API enriches message/stacktrace when `GCP_OBSERVABILITY_ENABLED=true` (ADC / service account).
5. Dispatcher resolves repository, then **triage** (rules → Cursor for ambiguous cases).
6. Posts a threaded Slack follow-up to the original alert (`chat.postMessage` + `thread_ts`) and then:
   - if triage is `code_fix`, runs **local** `agent -p` fix flow in `WORKSPACE_ROOT` and posts final status in the same thread
   - otherwise posts triage outcome immediately (`notify` / `investigate`)
7. Verification gate either creates a Draft MR or posts investigation comment only.
8. Hard failures are logged (`non_retryable_failure`, `processing_failure`, etc.).

## Required Environment Variables

- `GITLAB_PRIVATE_TOKEN`
- `WORKSPACE_ROOT` (ephemeral writable path)
- **Slack Socket Mode (default):** `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_GCP_ALERT_CHANNEL_ID` and/or `SLACK_GCP_ALERT_CHANNEL_IDS`
- **GCP enrichment:** ADC via `GOOGLE_APPLICATION_CREDENTIALS` (or metadata on GCE/Cloud Run)
- **Routing:** set `ROUTING_MAP` and/or `GITLAB_PROJECT_IDS` (see below)

## Optional Environment Variables

- `ROUTING_MAP` — JSON object mapping **`service`** (from the exception payload) → **GitLab project id or `path_with_namespace`**. Example (single line in `.env`):

  ```dotenv
  ROUTING_MAP={"hktv-koc-api":"hktv/tw/koc/hktv_koc","hktv-koc-frontend":"hktv/tw/koc/hktv_koc_frontend_v2","hktv-koc-cms":"hktv/tw/koc/hktv_koc_cms"}
  ```

  When a key matches `event.service`, resolution uses confidence **1.0** and skips topic scoring for that event.

- `ROUTING_MAP_CASE_INSENSITIVE` (default `true`) — match `service` to map keys without case differences.

- `GITLAB_PROJECT_IDS` (comma-separated project ids or paths) — used for **topic-based** fallback when `ROUTING_MAP` does not match or GitLab `GET /projects/:id` for the mapped path fails.

- `GITLAB_API_URL` (default `https://gitlab.com/api/v4`)
- `GITLAB_DEFAULT_BASE_BRANCH` (default `main`)
- `GITLAB_METADATA_SERVICE_KEY` (default `gcp_service`)
- `GITLAB_METADATA_PROJECT_KEY` (default `gcp_project`)
- `GITLAB_METADATA_ENV_KEY` (default `gcp_env`)
- `MIN_RESOLUTION_CONFIDENCE` (default `0.7`)
- `DEDUPE_WINDOW_SECONDS` (default `900`) — fingerprint tier
- `DEDUPE_ERROR_GROUP_WINDOW_SECONDS` (default `2592000`, 30 days) — GCP error group tier
- `DEDUPE_PERSIST_ENABLED` (default `true`) — persist handled-errors list to `WORKSPACE_ROOT/.handled_errors.json`
- `DEDUPE_STATE_PATH` (optional override for persist file)
- `MAX_RETRY_ATTEMPTS` (default `3`)
- `AGENT_COMMAND` (default `agent -p`)
- `CURSOR_EXECUTION_MODE` (`cli` or `sdk`; default `cli`)
- `CURSOR_SDK_RUNNER_COMMAND` (default `node ./cursor-session-runner/dist/runner.js`)
- `CURSOR_SDK_MODEL` (default `composer-2`)
- `CURSOR_SDK_API_KEY` (optional override; otherwise `CURSOR_API_KEY`)
- `AGENT_TIMEOUT_SECONDS` (default `1200`)
- `AGENT_RETRY_COUNT` (default `1`)
- `DEFAULT_TEST_COMMAND`
- `MAX_CHANGED_FILES` (default `20`)
- `MAX_CHANGED_LINES` (default `500`)
- `ALLOW_NO_TESTS` (default `true`)
- Repos under `WORKSPACE_ROOT/repos/` — cloned at startup from `ROUTING_MAP` + `GITLAB_PROJECT_IDS`, refreshed before each fix
- `FALLBACK_COMMENT_PROJECT_ID`
- `FALLBACK_COMMENT_ISSUE_IID`
- `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_GCP_ALERT_CHANNEL_ID`, `SLACK_GCP_ALERT_CHANNEL_IDS` — see [Slack setup](#slack-setup)
- `GCP_OBSERVABILITY_*` — Error Reporting enrichment (see [Slack setup](#slack-setup))
- `SLACK_WEBHOOK_URL`, `SLACK_DEFAULT_OWNER`, `RUNBOOK_URL` — outbound triage alerts (see [Slack setup](#slack-setup))

## Triage (code fix vs Slack)

After routing, each event is classified before any clone or agent run. See **[Triage details](./triage.md)** for actions, rules, Cursor behavior, and configuration.

## Slack setup

Same model as [`slack-cursor-bridge`](../slack-cursor-bridge): **Socket Mode** (outbound WebSocket). No Request URL, ngrok, or Cloudflare.

| Direction | Mechanism | Credentials |
|-----------|-----------|-------------|
| **Ingress** (default) | Socket Mode → `python -m gcp_exception_dispatcher.slack_socket` | `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `SLACK_SIGNING_SECRET` |
| **Egress** | Slack Web API (`chat.postMessage`) with webhook fallback | `SLACK_BOT_TOKEN` (preferred), `SLACK_WEBHOOK_URL` (fallback) |

### Part 1 — Socket Mode ingress

**Prerequisite:** GCP Monitoring posts to your alert channel(s). Configure channel IDs in `.env`:

| Variable | Purpose |
|----------|---------|
| `SLACK_GCP_ALERT_CHANNEL_ID` | Primary channel ID (backward compatible; default `C088BCBA294`) |
| `SLACK_GCP_ALERT_CHANNEL_IDS` | Comma-separated list of additional channel IDs (merged with primary, deduped) |

Example for two channels:

```dotenv
SLACK_GCP_ALERT_CHANNEL_ID=C088BCBA294
SLACK_GCP_ALERT_CHANNEL_IDS=C088BCBA294,C0B0FKMGU56
```

Invite the Slack app to **every** channel in the list (`/invite @YourApp`).

This dispatcher **listens for bot messages** from the Monitoring app (`SLACK_REQUIRE_BOT_MESSAGE=true`). `slack-cursor-bridge` ignores bots unless you opt into plain-message channels.

#### 1) Slack app (mirror slack-cursor-bridge)

1. [Slack API — Your Apps](https://api.slack.com/apps) → create or reuse an app.
2. **Socket Mode** → **Enable**.
3. **Basic Information** → **Signing Secret** → `SLACK_SIGNING_SECRET`.
4. **App-Level Tokens** → **Generate** with scope `connections:write` → `SLACK_APP_TOKEN` (`xapp-…`).
5. **OAuth & Permissions** → install to workspace → **Bot User OAuth Token** → `SLACK_BOT_TOKEN` (`xoxb-…`).  
   Scopes: `channels:history`, `groups:history` (if private alert channel).
6. **Event Subscriptions** → **Enable Events** — **do not** set a Request URL when using Socket Mode. Subscribe to:
   - `message.channels`
   - `message.groups` (private channels only)
7. `/invite @YourApp` in **each** alert channel listed in `SLACK_GCP_ALERT_CHANNEL_IDS`.

#### 2) `.env`

```dotenv
SLACK_BOT_TOKEN=xoxb-...
SLACK_APP_TOKEN=xapp-...
SLACK_SIGNING_SECRET=...
SLACK_GCP_ALERT_CHANNEL_ID=C088BCBA294
SLACK_GCP_ALERT_CHANNEL_IDS=C088BCBA294,C0B0FKMGU56
SLACK_REQUIRE_BOT_MESSAGE=true
WORKSPACE_ROOT=C:/Users/fwlam/Documents/cursor-project/gcp-exception-dispatcher/workspace
AGENT_COMMAND=agent -p
```

#### 3) Run

```powershell
pip install -r requirements.txt
python -m gcp_exception_dispatcher.slack_socket
```

Leave the process running on your PC. When a Monitoring alert lands in the channel, the pipeline runs locally (clone → `agent -p` → draft MR on `code_fix`).

#### 4) Parsed alert fields

```text
New error in hktvmall-koc-nonprod hktv-koc-backend-mongo hktv-koc-backend-mongo-deployment-7b4f9c978b-4sfdn
User H9372005ABC does not exist
View Error Details → console.cloud.google.com/errors/detail/…
```

| Field | Source |
|-------|--------|
| `service` | 2nd token after `New error in` → **ROUTING_MAP** key |
| `project_id` | 1st token or `project=` in URL |
| `stacktrace` | GCP Error Reporting enrichment |

#### 5) Socket Mode troubleshooting

| Symptom | Fix |
|---------|-----|
| Exits asking for tokens | Set `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `SLACK_SIGNING_SECRET` |
| No events | App not in channel; Event Subscriptions missing `message.channels` |
| Alerts ignored | Not a bot message; channel ID not in `SLACK_GCP_ALERT_CHANNEL_IDS`; not GCP Monitoring text |
| Human test post ignored | `LOG_LEVEL=DEBUG` shows `slack_message_skipped … no_bot_id`; or set `SLACK_REQUIRE_BOT_MESSAGE=false` |
| `[WinError 2]` on Windows | Cursor CLI is `agent.cmd` — fixed via PATH resolution in code; or set full path in `AGENT_COMMAND` |
| Agent fails | `agent` not on PATH; check `WORKSPACE_ROOT` |

### Part 2 — Egress: threaded triage notifications

The dispatcher now replies under the original Google Cloud Monitoring message thread:

- Preferred path: Slack Web API `chat.postMessage` with `channel=slack_channel` and `thread_ts=slack_thread_ts` (or `slack_ts`)
- Fallback path: Incoming Webhook when API posting is unavailable

This keeps all updates in the same thread for `notify`, `investigate`, and both `code_fix` start/final statuses.

#### 1) Enable webhook on the same (or another) Slack app

1. [Slack API — Your Apps](https://api.slack.com/apps) → your app.
2. **Incoming Webhooks** → **On** → **Add New Webhook to Workspace**.
3. Pick the channel for on-call triage output (for example `#gcp-exceptions-oncall`).
4. Copy the webhook URL:

   `https://hooks.slack.com/services/<team-id>/<channel-id>/<secret>`

#### 2) Configure egress in `.env`

```dotenv
SLACK_WEBHOOK_URL=<your-incoming-webhook-url>
SLACK_DEFAULT_OWNER=@oncall-platform
RUNBOOK_URL=https://wiki.yourcompany.com/runbooks/gcp-exceptions
```

| Variable | Purpose |
|----------|---------|
| `SLACK_BOT_TOKEN` | Preferred egress auth for threaded `chat.postMessage` replies in source channel |
| `SLACK_WEBHOOK_URL` | Optional fallback if API post fails/unavailable |
| `SLACK_DEFAULT_OWNER` | Footer text only — not a real Slack @mention API call |
| `RUNBOOK_URL` | Optional link in the alert footer |

Keep webhook URL and signing secret out of git (`.env` only).

#### 3) Per-service owner (optional)

From exception `labels` on the event (or future payload extensions):

```json
"labels": {
  "owner": "@oncall-checkout",
  "team": "checkout"
}
```

Precedence: `labels.owner` → `labels.team` → `SLACK_DEFAULT_OWNER`.

#### 4) When egress messages are sent

| Triage action | Threaded Slack update? | Other effects |
|---------------|-------------------------|---------------|
| `notify` | Yes (single reply) | None |
| `investigate` | Yes (single reply) | GitLab investigation comment (if `FALLBACK_COMMENT_*` set) |
| `code_fix` | Yes (start + final reply) | Agent → verification → draft MR or investigate fallback |

Duplicate fingerprints within `DEDUPE_WINDOW_SECONDS`, or the same GCP error group within `DEDUPE_ERROR_GROUP_WINDOW_SECONDS`, are not processed again. State survives dispatcher restarts when `DEDUPE_PERSIST_ENABLED=true`.

#### 5) Test the webhook

**PowerShell:**

```powershell
$body = '{"text":"gcp-exception-dispatcher webhook test"}'
Invoke-RestMethod -Uri "YOUR_SLACK_WEBHOOK_URL" -Method Post -ContentType "application/json" -Body $body
```

**curl:**

```bash
curl -X POST -H "Content-Type: application/json" \
  -d '{"text":"gcp-exception-dispatcher webhook test"}' \
  "YOUR_SLACK_WEBHOOK_URL"
```

Production egress messages include severity, service, triage action/status, run ID, fingerprint, GCP project/env, repo path, and a truncated exception message.
Every outcome message includes an error summary and a potential fix or next move.

#### 6) Multiple egress channels

If you rely on webhook fallback, one webhook URL = one channel. Options:

- One central on-call channel for all services, or
- Multiple dispatcher deployments with different `SLACK_WEBHOOK_URL` values, or
- Future code change: map `service` → webhook URL.

### GCP console link behavior

`View Error Details` links (`console.cloud.google.com/errors/detail/...`) are parsed and stored for context, but opening them in automation is not guaranteed because Google login/IAM is interactive.

- Use Error Reporting API enrichment (`GCP_OBSERVABILITY_*`) as the primary machine-readable source.
- Treat console links as operator references when manual investigation is needed.

## Example `.env`

```dotenv
SERVICE_NAME=gcp-exception-dispatcher
LOG_LEVEL=INFO
WORKSPACE_ROOT=C:/temp/gcp-exception-dispatcher-workspaces

GITLAB_API_URL=https://gitlab.com/api/v4
GITLAB_PRIVATE_TOKEN=glpat-xxxx
ROUTING_MAP={"checkout-api":"group/project-a","frontend":"group/project-b"}
ROUTING_MAP_CASE_INSENSITIVE=true
GITLAB_PROJECT_IDS=group/project-a,group/project-b
GITLAB_DEFAULT_BASE_BRANCH=main
GITLAB_MR_TARGET_BRANCH=

GITLAB_METADATA_SERVICE_KEY=gcp_service
GITLAB_METADATA_PROJECT_KEY=gcp_project
GITLAB_METADATA_ENV_KEY=gcp_env
MIN_RESOLUTION_CONFIDENCE=0.7

AGENT_COMMAND=agent -p
CURSOR_EXECUTION_MODE=cli
CURSOR_SDK_RUNNER_COMMAND=node ./cursor-session-runner/dist/runner.js
CURSOR_SDK_MODEL=composer-2
CURSOR_SDK_API_KEY=
AGENT_TIMEOUT_SECONDS=1200
AGENT_RETRY_COUNT=1
DEFAULT_TEST_COMMAND=pytest -q
MAX_CHANGED_FILES=20
MAX_CHANGED_LINES=500
ALLOW_NO_TESTS=true

DEDUPE_WINDOW_SECONDS=900
DEDUPE_ERROR_GROUP_WINDOW_SECONDS=2592000
DEDUPE_HANDLED_LOOKBACK_SECONDS=2592000
DEDUPE_WORKSPACE_LOOKBACK_SECONDS=2592000
DEDUPE_PERSIST_ENABLED=true
MAX_RETRY_ATTEMPTS=3
RUNBOOK_URL=

FALLBACK_COMMENT_PROJECT_ID=group/ops
FALLBACK_COMMENT_ISSUE_IID=123

SLACK_BOT_TOKEN=
SLACK_APP_TOKEN=
SLACK_SIGNING_SECRET=
SLACK_GCP_ALERT_CHANNEL_ID=C088BCBA294
SLACK_GCP_ALERT_CHANNEL_IDS=C088BCBA294,C0B0FKMGU56
SLACK_REQUIRE_BOT_MESSAGE=true

GCP_OBSERVABILITY_ENABLED=true
GCP_OBSERVABILITY_ALLOWED_PROJECTS=hktvmall-comm-nonprod,hktvmall-koc-nonprod,hktvmall-affiliate-nonprod
GCP_OBSERVABILITY_DEFAULT_PROJECT=hktvmall-koc-nonprod

TRIAGE_CURSOR_ENABLED=true
TRIAGE_AGENT_TIMEOUT_SECONDS=300
TRIAGE_AMBIGUOUS_DEFAULT=investigate
SLACK_WEBHOOK_URL=
SLACK_DEFAULT_OWNER=
```

## GitLab Metadata Convention (fallback)

If you do not use `ROUTING_MAP`, or a service is missing from the map, each candidate project in `GITLAB_PROJECT_IDS` may include topic tags:

- `gcp_service:<service-name>`
- `gcp_project:<gcp-project-id>`
- `gcp_env:<environment>`

The resolver scores matches by:

- service match: `0.55`
- project match: `0.35`
- environment match: `0.10`

Routing is rejected when score is below `MIN_RESOLUTION_CONFIDENCE`.

## Retry and error logging

Processing runs in a **background thread** per Slack message. Failures are written to the process log with stack traces (`exc_info=True`). Agent failures may raise `RetryableProcessingError` up to `MAX_RETRY_ATTEMPTS`.

## Runbook

1. Confirm the process log shows `starting Slack Socket Mode channels=…` with your configured channel IDs.
2. Tail service logs for `run_id` / `received run=…`.
3. **Slack ingress:** confirm Monitoring posts in a configured alert channel (`SLACK_GCP_ALERT_CHANNEL_ID` / `SLACK_GCP_ALERT_CHANNEL_IDS`), app is invited to each channel, Socket Mode is enabled, Event Subscriptions include `message.channels` (no Request URL).
4. **Slack egress:** test `SLACK_WEBHOOK_URL` with a manual POST (see [Slack setup](#slack-setup)).
5. On failures, search logs for `non_retryable_failure`, `processing_failure`, or `slack_parse_failure`.
6. If resolver confidence is low, update `ROUTING_MAP` or GitLab topic tags.
7. For agent failures, validate `AGENT_COMMAND` and repo permissions.
