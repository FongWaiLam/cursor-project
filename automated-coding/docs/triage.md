# Triage: code fix vs Slack vs investigate

Triage runs **after** repository routing and **before** any git clone or Cursor agent invocation. It decides whether an exception should trigger automated remediation (`code_fix`) or human-oriented handling (`notify` / `investigate`).

Implementation: `gcp_exception_dispatcher/triage.py`, `gcp_exception_dispatcher/cursor_triage.py`, `gcp_exception_dispatcher/slack_notifier.py`, wired in `gcp_exception_dispatcher/runtime.py`.

Triage skill (for Cursor): `.cursor/skills/triage/SKILL.md`

---

## Pipeline placement

```text
Slack Socket Mode — GCP Monitoring alert in configured channel
  → parse event (+ GCP Error Reporting enrichment when enabled)
  → dedupe (fingerprint window)
  → resolve GitLab repo
  → TRIAGE  ← this document
  → [code_fix only] clone → agent → verification → draft MR
  → [notify / investigate] Slack alert (+ GitLab comment for investigate)
```

---

## Actions and outcomes

| Action | Meaning | Agent / MR | Slack | GitLab investigation comment |
|--------|---------|------------|-------|------------------------------|
| `code_fix` | Reproducible app defect; safe to attempt a small tested patch | Yes | No (by default) | Only if verification fails |
| `notify` | Operational / transient / config; humans need awareness, not auto-edit | No | Yes | No |
| `investigate` | Unclear or security-sensitive; needs human triage before code | No | Yes | Yes |

### Default policy

**No code change unless triage returns `code_fix`.**

A strong operational default (also reflected in the agent prompt):

> The fix should be explainable in one sentence and verifiable by tests.

---

## Dedupe policy (on-call quick reference)

**Handled-errors list** (`WORKSPACE_ROOT/.handled_errors.json`, see `gcp_exception_dispatcher/event_contract.py`):

1. **Compare** incoming alert fingerprint + GCP error group against non-expired entries in the list.
2. **If matched** → `status=deduped` (no triage / code-fix).
3. **If new** → append to the list **immediately** (before triage/agent), then process. The next duplicate alert is blocked even after a dispatcher restart.

| Match key | Window env | Purpose |
|-----------|------------|---------|
| `fp:{fingerprint}` | `DEDUPE_HANDLED_LOOKBACK_SECONDS` (default 2592000 / 30 days) | Same exception shape (message/stack hash) |
| `group:{project}:{error_group_id}` | `DEDUPE_ERROR_GROUP_WINDOW_SECONDS` (default 2592000 / 30 days) | Same GCP Error Reporting group |

- `DEDUPE_WINDOW_SECONDS` (default 900) is legacy/burst-only when lookback env vars are unset; with defaults, fingerprint entries use the 30-day handled list.
- On startup, recent `run-*/summary.json` files seed the list (`DEDUPE_WORKSPACE_LOOKBACK_SECONDS`) so pre-upgrade runs still dedupe.
- Legacy `.dedupe_state.json` is migrated into `.handled_errors.json` on first load.
- Override path with `DEDUPE_STATE_PATH` if needed.
- First alert in window is processed normally; later alerts matching either tier return `status=deduped`.
- `status=deduped` Slack reply means no second triage/code-fix run was started; it points to the prior run for artifacts.
- Deduped thread reply includes `match_kind` (`fingerprint` or `error_group`), prior run id, first-seen timestamp (UTC), and duplicate count.
- Lower `DEDUPE_WINDOW_SECONDS` when recurring incidents should be re-processed sooner (for example during active mitigation or quickly changing failure modes).
- Lower `DEDUPE_ERROR_GROUP_WINDOW_SECONDS` only if you want the same GCP error group to trigger another `code_fix` sooner than 30 days.

---

## Classification order

`TriageGate.classify()` applies steps in this order:

| Step | Source | Returns when | Skips Cursor? |
|------|--------|--------------|---------------|
| 1 | Event labels | `labels.action`, `force_code_fix`, `force_notify` | Yes — always final |
| 2 | Regex rules | Single category matches message + stacktrace | Yes — confidence 0.9 |
| 2b | Rule conflict | Multiple categories match | No — treated as ambiguous |
| 3 | Cursor CLI | Step 2 ambiguous and `TRIAGE_CURSOR_ENABLED=true` | — |
| 4 | Default | No rule match and Cursor off/failed | Yes — uses `TRIAGE_AMBIGUOUS_DEFAULT` |

### Ambiguous cases (Cursor eligible)

- No regex category matched.
- Multiple categories matched (`source=rules_conflict`, confidence 0.65).

When Cursor triage is disabled or fails, conflict resolution falls back to rule priority: **notify → investigate → code_fix**, then `TRIAGE_AMBIGUOUS_DEFAULT`.

---

## Rule-based classification

### Text scanned

Rules run against the concatenation of:

- `event.message`
- `event.stacktrace`

Matching is case-insensitive (Python `re.IGNORECASE`).

### Built-in patterns

Used when `TRIAGE_RULES_JSON` is empty.

**`notify`** (operational / infra / transient):

| Pattern (regex) | Typical scenario |
|-----------------|------------------|
| `quota\s+exceeded`, `cpu\s+quota`, `rate\s+limit` | Capacity / quota |
| `permissiondenied`, `permission\s+denied`, `access\s+denied`, `\biam\b`, `\bsecret\b` | IAM / secrets |
| `\b503\b`, `\b502\b`, `\b504\b`, `service\s+unavailable` | Upstream / GCP |
| `connection\s+reset`, `connection\s+timed\s+out`, `deadline\s+exceeded`, `network\s+timeout`, `upstream\s+connect\s+error`, `temporarily\s+unavailable` | Transient network |

**`code_fix`** (application logic defects):

| Pattern (regex) | Typical scenario |
|-----------------|------------------|
| `nullpointer`, `null\s+pointer`, `nonetype`, `cannot\s+read\s+propert(?:y\|ies)\s+of\s+null` | Null handling |
| `typeerror`, `valueerror`, `indexerror`, `keyerror`, `attributeerror` | Logic / typing |
| `jsondecodeerror`, `parse\s+error`, `malformed`, `invalid\s+syntax` | Parsing |
| `unhandled\s+exception`, `panic:`, `segmentation\s+fault` | Crashes |

**`investigate`** (needs human judgment):

| Pattern (regex) | Typical scenario |
|-----------------|------------------|
| `\b401\b`, `\b403\b`, `unauthorized`, `forbidden`, `auth(?:entication\|orization)\s+failed`, `token\s+expired` | Auth / security |
| `latency\s+spike`, `slow\s+query`, `performance\s+degradation` | Performance |

### Custom rules (`TRIAGE_RULES_JSON`)

JSON object with three optional lists of regex strings:

```json
{
  "notify": ["quota exceeded", "permission denied"],
  "code_fix": ["nullpointer", "jsondecodeerror"],
  "investigate": ["unauthorized"]
}
```

- If a key is **omitted** or **empty list**, built-in defaults for that key are used.
- If a key includes custom patterns, they are evaluated first and then built-in defaults remain as fallback.
- If the env var is **unset/empty**, the full built-in rule set is used.
- Invalid JSON fails at startup with a clear error.

### Conflict priority

When message/stacktrace matches more than one category:

1. `notify`
2. `investigate`
3. `code_fix`

Rationale: prefer alerting humans over automated edits when signals disagree.

---

## Event label overrides

Set on the exception payload under `labels` (see `gcp_exception_dispatcher/models.py` — `ExceptionEvent.labels`).

| Label | Values | Effect |
|-------|--------|--------|
| `action` | `code_fix`, `notify`, `investigate` | Hard override; `source=label`, confidence 1.0 |
| `force_code_fix` | `true`, `1`, `yes`, `on` | Force `code_fix` even if rules say notify |
| `force_notify` | `true`, `1`, `yes`, `on` | Force `notify` |
| `category` | any string | Attached to result (e.g. `iam`, `transient`) |
| `owner` / `team` | Slack handle or team name | Shown in Slack context |

Example payload fragment:

```json
{
  "service": "checkout-api",
  "message": "Permission denied accessing secret",
  "labels": {
    "action": "notify",
    "category": "iam",
    "owner": "@oncall-checkout"
  }
}
```

---

## Cursor triage (ambiguous events)

Uses the **same Cursor CLI** as code fixes (`AGENT_COMMAND`, e.g. `agent -p` against Cursor Cloud). No separate LLM API.

Enabled by default: `TRIAGE_CURSOR_ENABLED=true`.

### When it runs

Only for **ambiguous** rule outcomes. It does **not** override label overrides or a confident single-category rule match.

Runs in a small workspace (`{WORKSPACE_ROOT}/{run_id}/triage/`) with **no repo clone** — classification only.

### Triage skill

Policy lives in `.cursor/skills/triage/SKILL.md` (override with `TRIAGE_SKILL_PATH`). The skill is pasted into the triage prompt so Cursor applies your code-fix vs notify vs investigate rules.

Edit that file to tune behavior; no code deploy required for policy changes.

### Expected response

Cursor writes `triage_result.json` in the triage workspace (and should print the same JSON on the last line of stdout):

```json
{
  "action": "code_fix",
  "category": "app_bug",
  "reason": "Null pointer in checkout when cart is empty; localized stack frame in app code."
}
```

On CLI failure, timeout, or invalid JSON, triage falls back to rule conflict result or `TRIAGE_AMBIGUOUS_DEFAULT`.

When running `CURSOR_EXECUTION_MODE=sdk`, common `triage_meta.status` values include:

- `sdk_auth_invalid` (invalid/missing SDK key)
- `sdk_timeout` (runner timed out)
- `sdk_repo_inaccessible` (cwd/path not accessible)
- `sdk_tool_permission_error` (tool/permission restrictions)
- `sdk_runner_failed` (generic SDK failure; inspect `triage/session/session_output.json`)

### Separate command / timeout (optional)

```dotenv
TRIAGE_AGENT_COMMAND=agent -p
TRIAGE_AGENT_TIMEOUT_SECONDS=300
```

If `TRIAGE_AGENT_COMMAND` is empty, `AGENT_COMMAND` is used.

---

## Slack

| Role | When | Config |
|------|------|--------|
| **Ingress** | Every GCP Monitoring alert in a configured alert channel | `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_GCP_ALERT_CHANNEL_ID`, `SLACK_GCP_ALERT_CHANNEL_IDS` — see **[Slack setup](./setup.md#slack-setup)** |
| **Egress** | All triage outcomes (`notify`, `investigate`, `code_fix` start/final) | `SLACK_BOT_TOKEN` (`chat.postMessage` thread reply); `SLACK_WEBHOOK_URL` optional fallback |

Egress replies in the **same thread** as the original Monitoring message (`thread_ts`). Ingress uses Socket Mode (not a public Events API Request URL).

### Outgoing notification content

Sent for every outcome (threaded under the alert). Preferred path is `chat.postMessage` when `SLACK_BOT_TOKEN` is set; webhook fallback uses `SLACK_WEBHOOK_URL` if API post fails.

For `notify` / `investigate`, a single reply is posted. For `code_fix`, start and final status replies are posted.
For deduped events, a single status reply includes prior run context and skips re-processing.

Message includes:

- Severity, service, action, category, confidence, source, reason
- `run_id`, fingerprint (first 12 chars)
- GCP project, environment, resolved repo path
- Truncated exception message
- `owner` from labels, else `SLACK_DEFAULT_OWNER`
- `RUNBOOK_URL`

```dotenv
SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...
SLACK_DEFAULT_OWNER=@oncall-platform
RUNBOOK_URL=https://wiki.example.com/runbooks/gcp-exceptions
```

---

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `TRIAGE_RULES_JSON` | *(built-in)* | Custom regex rules JSON |
| `TRIAGE_CURSOR_ENABLED` | `true` | Run Cursor CLI for ambiguous events |
| `TRIAGE_AGENT_COMMAND` | `AGENT_COMMAND` | CLI for triage-only (no repo clone) |
| `TRIAGE_AGENT_TIMEOUT_SECONDS` | `300` | Subprocess timeout for triage |
| `TRIAGE_SKILL_PATH` | `.cursor/skills/triage/SKILL.md` | Classification policy skill |
| `TRIAGE_AMBIGUOUS_DEFAULT` | `investigate` | Action when rules + Cursor do not decide |
| `CURSOR_EXECUTION_MODE` | `cli` | `cli` uses subprocess `agent -p`; `sdk` uses session runner contract |
| `CURSOR_SDK_RUNNER_COMMAND` | `node ./cursor-session-runner/dist/runner.js` | Command used when `CURSOR_EXECUTION_MODE=sdk` |
| `SLACK_WEBHOOK_URL` | empty | Incoming webhook; no Slack if empty |
| `SLACK_DEFAULT_OWNER` | empty | Fallback `@mention` in Slack |
| `RUNBOOK_URL` | empty | Linked in Slack context |

Session runner input/output JSON contract: [session-runner-contract.md](./session-runner-contract.md)

---

## Example classifications

| Exception | Expected action | Why |
|-----------|-----------------|-----|
| `NullPointerException` in checkout when cart is empty | `code_fix` | App logic defect |
| `Permission denied` on GCP secret after IAM change | `notify` | Operational / access |
| Payment provider timeout 2 minutes | `notify` | Transient upstream |
| Parser crash on malformed webhook JSON | `code_fix` | Defensive parsing + test |
| CPU quota exceeded during traffic spike | `notify` | Capacity; no immediate code |
| Vague log: `Something failed in module X` (no rule match) | `investigate` (or Cursor) | Unknown root cause |
| `NullPointer` + `quota exceeded` in same blob | `notify` | Conflict → safer path |

---

## `TriageResult` fields (logging / debugging)

| Field | Example | Notes |
|-------|---------|-------|
| `action` | `code_fix` | Drives dispatcher branch |
| `category` | `app_bug`, `operational`, `iam` | Human-readable bucket |
| `confidence` | `0.9` | Rules: 0.9 single match, 0.65 conflict; Cursor: 0.75; default: 0.5 |
| `reason` | `rule match: nullpointer` | One-line explanation |
| `source` | `rules`, `label`, `cursor`, `rules_conflict`, `default` | Which step decided |

Dispatcher logs: `triage_skip action=... category=... source=... reason=...`

---

## Relationship to verification gate

Triage and verification are separate gates:

| Gate | Question |
|------|----------|
| **Triage** | Should we attempt an automated fix at all? |
| **Verification** | Did the agent produce a small, test-passing diff worth an MR? |

Even when triage returns `code_fix`, the agent may produce no changes or failing tests — then the flow posts a GitLab investigation comment instead of opening an MR.

Recommended production settings:

- `TRIAGE_AMBIGUOUS_DEFAULT=investigate`
- `TRIAGE_CURSOR_ENABLED=true` (ensure `AGENT_COMMAND` works against Cursor Cloud)
- `ALLOW_NO_TESTS=false` (require tests before MR)

---

## Extending triage

1. **Add regex** — extend `TRIAGE_RULES_JSON` or edit defaults in `gcp_exception_dispatcher/triage.py`.
2. **Force from logs** — emit `labels.action` from your log transformer for known patterns.
3. **Custom classifier** — implement `AmbiguousTriageClient` and inject into `TriageGate` (see `build_triage_gate` in `gcp_exception_dispatcher/config.py`).
4. **Edit triage skill** — update `.cursor/skills/triage/SKILL.md` for policy changes without code deploy.
5. **Tune ambiguous default** — `notify` for high-noise environments; `investigate` for safer automation.

---

## Related docs

- [GCP Exception Dispatcher — Setup](./setup.md) — full dispatcher setup, routing, deployment
- [Run debugging](./run-debugging.md) — inspect `summary.json`, triage session artifacts, and status diagnosis
- `.env.example` — copy-paste configuration template
