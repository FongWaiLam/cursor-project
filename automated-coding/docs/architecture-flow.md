# Architecture flow & stack

End-to-end flow for **gcp-exception-dispatcher** (`gcp-exception-dispatcher`): from GCP/Slack alerts through enrichment, routing, triage, and optional autonomous fix (draft MR).

Default runtime: `python -m gcp_exception_dispatcher.slack_socket` (Slack Socket Mode). See [setup.md](./setup.md) for setup.

## End-to-end flowchart

```mermaid
flowchart TB
  subgraph sources["Alert sources"]
    GCP_MON["Google Cloud Monitoring\n(Error Reporting notifications)"]
    SLACK_IN["Slack alert channel(s)\nSLACK_GCP_ALERT_CHANNEL_IDS"]
    GCP_MON --> SLACK_IN
  end

  subgraph ingress["Ingress"]
    SOCK["Slack Socket Mode\nslack-bolt + WebSocket"]
    SLACK_IN --> SOCK
  end

  subgraph parse["Parse & enrich"]
    FILTER["should_process_slack_message\nchannel + bot filter + GCP text"]
    PARSE["gcp_slack_parse\nNew error in … / View Error Details"]
    ENRICH["GCP Error Reporting REST\nclouderrorreporting.googleapis.com"]
    ADC["google-auth + requests\nADC / GOOGLE_APPLICATION_CREDENTIALS"]
    FILTER --> PARSE --> ENRICH
    ADC --> ENRICH
  end

  subgraph core["Orchestrator core — Python 3 + python-dotenv"]
    DEDUPE["Handled errors list\n.handled_errors.json"]
    EVENT["ExceptionEvent\nrun_id / fingerprint"]
    SOCK --> FILTER
    PARSE --> DEDUPE --> EVENT
    ENRICH --> DEDUPE
  end

  subgraph route["Repository resolution"]
    RMAP["ROUTING_MAP JSON\nservice → GitLab path"]
    GL_API["GitLab REST API v4\nurllib + PRIVATE-TOKEN"]
    TOPICS["Fallback: project topics\ngcp_service / gcp_project / gcp_env"]
    EVENT --> RMAP
    RMAP --> GL_API
    RMAP -.miss.-> TOPICS --> GL_API
  end

  subgraph triage["Triage"]
    RULES["Regex rules\nTRIAGE_RULES_JSON / defaults"]
    CURSOR_T["Cursor CLI\nagent -p + triage SKILL.md"]
    DECIDE{"action?"}
    EVENT --> RULES --> DECIDE
    RULES -.ambiguous.-> CURSOR_T --> DECIDE
  end

  RLOW{"confidence ≥\nMIN_RESOLUTION_CONFIDENCE?"}
  GL_API --> RLOW
  RLOW -->|no| CMT_ONLY["GitLab issue note\nFALLBACK_COMMENT_*"]
  RLOW -->|yes| DECIDE

  DECIDE -->|notify| EGRESS_N["Slack chat.postMessage\nthread reply"]
  DECIDE -->|investigate| EGRESS_I["Slack thread reply +\nGitLab investigation comment"]
  DECIDE -->|code_fix| FIX

  subgraph fix["Autonomous fix path"]
    GIT["git pull / branch\nWORKSPACE_ROOT/repos"]
    AGENT["Cursor agent CLI\nAGENT_COMMAND e.g. agent -p"]
    WS["WORKSPACE_ROOT/<run_id>\nprompt + session only"]
    VERIFY["VerificationGate\ngit diff + optional test command"]
    MR["GitLab Draft MR API\ngit push + merge_requests"]
    FIX["run_fix_attempt"] --> GIT --> WS --> AGENT --> VERIFY
    VERIFY -->|pass| MR
    VERIFY -->|fail| CMT_ONLY
  end

  AGENT -.retries exhausted.-> CMT_ONLY
  MR --> EGRESS_N
  CMT_ONLY --> EGRESS_I
```

## Happy path (linear)

```mermaid
flowchart LR
  A["GCP Monitoring"] --> B["Slack channel"]
  B --> C["slack_socket\nPython + slack-bolt"]
  C --> D["Parse + GCP API\nenrich"]
  D --> E["ROUTING_MAP\n→ GitLab project"]
  E --> F["Rules + agent\ntriage"]
  F --> G["WORKSPACE_ROOT/repos\ngit pull + agent -p fix"]
  G --> H["verify\ngit diff"]
  H --> I["GitLab\ndraft MR"]
```

## Step-by-step stack reference

| Step | What happens | Tools / stack |
|------|----------------|---------------|
| **0. Alert** | GCP detects error; Monitoring bot posts to Slack | GCP Error Reporting, GCP Monitoring, Slack |
| **1. Ingress** | App receives message via outbound WebSocket | **slack-bolt** (Socket Mode), `python -m gcp_exception_dispatcher.slack_socket`, `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `SLACK_SIGNING_SECRET` |
| **2. Filter** | Channel ID allowlist, optional bot-only, GCP-shaped text | `SLACK_GCP_ALERT_CHANNEL_ID`, `SLACK_GCP_ALERT_CHANNEL_IDS`, `SLACK_REQUIRE_BOT_MESSAGE` |
| **3. Parse** | Extract project, service, pod, message, error group URL | `gcp_exception_dispatcher/gcp_slack_parse.py` (patterns aligned with slack-cursor-bridge) |
| **4. Enrich** | Pull stacktrace / counts from Error Reporting | **google-auth**, **requests**, Error Reporting **REST v1beta1**, `GCP_OBSERVABILITY_*` |
| **5. Normalize** | Build `ExceptionEvent`, dedupe (fingerprint + error group) | `gcp_exception_dispatcher/models.py`, `DedupeStore`, `DEDUPE_*` env |
| **6. Route repo** | Map `service` → GitLab project | **`ROUTING_MAP`** (preferred) or GitLab **topics** + `GITLAB_PRIVATE_TOKEN` |
| **7. Triage** | `code_fix` / `notify` / `investigate` | Regex **rules**; ambiguous → **Cursor CLI** `agent -p` + `.cursor/skills/triage/SKILL.md` |
| **8a. notify / investigate** | Human alert, no code run | **Slack Web API `chat.postMessage`** thread reply; investigate may add **GitLab issue note** |
| **8b. code_fix** | Clone, prompt agent, verify diff | **git**, **Cursor agent CLI**, `WORKSPACE_ROOT` |
| **9. Verify** | Limits on changed files/lines; optional tests | `git status` / `git diff`, `DEFAULT_TEST_COMMAND` |
| **10. MR** | Commit, push, open draft MR | **GitLab API** `POST /merge_requests` |
| **Failures** | Parse/process crash | Logged (`slack_parse_failure`, `processing_failure`, `non_retryable_failure`) |

## Triage outcomes

| Triage action | Threaded Slack update? | Code / GitLab |
|---------------|------------------------|---------------|
| `notify` | Yes | None |
| `investigate` | Yes | GitLab investigation comment if `FALLBACK_COMMENT_*` set |
| `code_fix` | Yes (start + final) | `git` + `agent -p` → verification → draft MR |

Incoming alerts are compared against `WORKSPACE_ROOT/.handled_errors.json`; duplicates are skipped for `DEDUPE_HANDLED_LOOKBACK_SECONDS` / `DEDUPE_ERROR_GROUP_WINDOW_SECONDS` (new errors are appended on first sight).

## Environment variables by area

| Area | Primary `.env` keys |
|------|---------------------|
| Slack ingress | `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_GCP_ALERT_CHANNEL_ID`, `SLACK_GCP_ALERT_CHANNEL_IDS` |
| GCP enrich | `GCP_OBSERVABILITY_ENABLED`, `GOOGLE_APPLICATION_CREDENTIALS`, `GCP_OBSERVABILITY_ALLOWED_PROJECTS`, `GOOGLE_CLOUD_PROJECT` |
| GitLab | `GITLAB_API_URL`, `GITLAB_PRIVATE_TOKEN`, `ROUTING_MAP`, `GITLAB_PROJECT_IDS`, `MIN_RESOLUTION_CONFIDENCE` |
| Agent | `AGENT_COMMAND`, `WORKSPACE_ROOT`, `TRIAGE_CURSOR_ENABLED`, `TRIAGE_SKILL_PATH` |
| Egress | `SLACK_BOT_TOKEN`, `SLACK_WEBHOOK_URL` (fallback), `FALLBACK_COMMENT_PROJECT_ID`, `FALLBACK_COMMENT_ISSUE_IID` |

## Console link note

`error_detail_url` values from Slack point to `console.cloud.google.com/errors/detail/...`.
These links may fail in automation/browser tools without interactive Google auth + IAM access.
The reliable automated source is Error Reporting API enrichment (`gcp_observability.py`).
| Retries | `MAX_RETRY_ATTEMPTS` |

## Code map (`gcp_exception_dispatcher` package)

| Module | Role |
|--------|------|
| `slack_socket.py` | Socket Mode entry (`slack-bolt`) |
| `dispatcher.py` | CLI entry (`python -m gcp_exception_dispatcher.dispatcher`) |
| `slack_ingress.py` | Slack message → `ExceptionEvent` |
| `gcp_slack_parse.py` | Monitoring message parsing |
| `gcp_observability.py` | Error Reporting API enrichment |
| `repo_resolver_gitlab.py` | `ROUTING_MAP` + topic scoring |
| `triage.py` / `cursor_triage.py` | Rules + Cursor CLI classification |
| `agent_runner.py` | Clone repo, run fix agent |
| `verification.py` | Diff/test gate before MR |
| `gitlab_client.py` | MR, comments, clone URL |
| `runtime.py` | `process_event` pipeline |
| `event_contract.py` | Fingerprint dedupe (`DedupeStore`) |
| `subprocess_util.py` | Windows-safe `agent`/`git` invocation (PATH + UTF-8) |

## Related docs

- [setup.md](./setup.md) — setup, Slack app, `.env`, troubleshooting
- [triage.md](./triage.md) — triage rules and Cursor skill contract
