# gcp-exception-dispatcher

Receives **Google Cloud Monitoring** alerts from Slack, enriches them from **GCP Error Reporting**, routes to GitLab, triages (`code_fix` / `notify` / `investigate`), and optionally runs a **Cursor** fix flow ending in a draft merge request.

## Quick start

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
# Edit .env (Slack, GitLab, GCP, ROUTING_MAP, WORKSPACE_ROOT)
python -m gcp_exception_dispatcher.slack_socket
```

## Documentation

| Doc | Purpose |
|-----|---------|
| [docs/setup.md](docs/setup.md) | Full setup, Slack app, `.env`, troubleshooting |
| [docs/architecture-flow.md](docs/architecture-flow.md) | End-to-end flow and code map |
| [docs/triage.md](docs/triage.md) | Triage rules and dedupe policy |
| [docs/run-debugging.md](docs/run-debugging.md) | Inspect `WORKSPACE_ROOT/run-*` artifacts |

## Layout

```text
gcp-exception-dispatcher/
  gcp_exception_dispatcher/   # Python package
  cursor-session-runner/      # Optional Cursor SDK runner (npm build)
  docs/
  .cursor/skills/triage/
  workspace/                  # Runtime output (gitignored)
```
