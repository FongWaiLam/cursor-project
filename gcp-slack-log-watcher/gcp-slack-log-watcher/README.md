# Slack -> GCP Log Watcher

This program watches `#it_koc_gcperr_nonprod` in Slack.  
When a message looks like a Google Cloud Monitoring alert, it automatically:

1. Builds a Cloud Logging query around the alert time and alert text
2. Searches matching logs via Google Cloud Logging API
3. Prints matching logs and a Google Cloud Console query URL

Two runtime modes are included:

- `watcher.py`: polling mode (checks Slack every X seconds)
- `webhook_server.py`: event-driven mode (Slack webhook triggers only when new messages arrive)
- `main.py`: unified entrypoint (**defaults to webhook mode**)

## 1) Prerequisites

- Python 3.10+
- A Slack bot token with access to the target channel
- Google Cloud credentials that can read logs (`logging.viewer` is usually enough)

Suggested Slack scopes:

- `channels:history` (public channels)
- `groups:history` (private channels)
- `channels:read` and `groups:read` (to resolve channel name to ID)
- `chat:write` (reply result back to Slack thread)

## 2) Setup

### macOS / Linux

```bash
cd /gcp-slack-log-watcher
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### Windows (PowerShell)

```powershell
cd C:\path\to\gcp-slack-log-watcher
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

If PowerShell blocks activation, run this in the same terminal, then activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

Edit `.env`:

- `SLACK_BOT_TOKEN`: your Slack bot token
- `SLACK_SIGNING_SECRET`: from Slack App > Basic Information
- `SLACK_CHANNEL_NAME`: default is `#it_koc_gcperr_nonprod`
- `GCP_PROJECT_ID`: default project to query when alert text does not include project ID
- Optional `GOOGLE_APPLICATION_CREDENTIALS`: path to service account key JSON
- Optional reply controls:
  - `THREAD_REPLY_MAX_ENTRIES`
  - `THREAD_REPLY_MAX_PAYLOAD_CHARS`
  - `REPLY_WHEN_NO_LOGS`

## 3) Run

### Default (webhook mode)

macOS / Linux:

```bash
cd /gcp-slack-log-watcher
source .venv/bin/activate
python main.py
```

Windows (PowerShell):

```powershell
cd C:\path\to\gcp-slack-log-watcher
.\.venv\Scripts\Activate.ps1
python .\main.py
```

`main.py` uses `RUN_MODE=webhook` by default.

### A. Event-driven webhook mode (recommended)

```bash
cd /gcp-slack-log-watcher
source .venv/bin/activate
python webhook_server.py
```

Then expose your local server to internet (example using ngrok):

```bash
ngrok http 3000
```

Use the HTTPS URL in Slack App settings:

- **Event Subscriptions**: Enable Events
- **Request URL**: `https://<your-ngrok-domain>/slack/events`
- Subscribe bot events: `message.channels` (and `message.groups` for private channel)
- Reinstall app if scopes/events changed

### B. Polling mode

```bash
cd /gcp-slack-log-watcher
source .venv/bin/activate
RUN_MODE=polling python main.py
```

Windows (PowerShell):

```powershell
cd C:\path\to\gcp-slack-log-watcher
.\.venv\Scripts\Activate.ps1
$env:RUN_MODE="polling"
python .\main.py
```

This mode keeps polling Slack every 10 seconds by default.

## 4) Notes

- The detector uses message text heuristics to identify Google Cloud Monitoring alerts.
- The generated query is best effort. Tune `LOOKBACK_MINUTES` and keywords if needed.
- Set `OPEN_CONSOLE_URL=true` to auto-open the Cloud Console query URL in browser.
- For webhook mode, Slack requires a public HTTPS endpoint for the event callback URL.
- In webhook mode, results are posted back to the original Slack message thread automatically.
