---
name: triage
description: Classify GCP production exceptions for automated remediation. Use when deciding code_fix vs notify vs investigate before any repo edits.
---

# Exception triage

You classify production exceptions for an automated dispatcher. **Do not edit code, create branches, or open merge requests.** Output classification only.

Events may include GCP Error Reporting enrichment in `labels` (`error_group_id`, `error_group_count`) and a stacktrace from the representative event. Use that context when deciding patchability.

## Actions

| action | When to use |
|--------|-------------|
| `code_fix` | Reproducible defect in **application-owned** logic; a small, testable patch can fix it |
| `notify` | Infra, config, IAM, quota, transient upstream, or already-handled noise — humans need awareness |
| `investigate` | Unclear root cause, security-sensitive, or missing information — human triage before code |

## Gates (all must pass for `code_fix`)

1. **Ownership** — failure is in application code you own, not purely IAM/env/quota/upstream 5xx
2. **Reproducibility** — same signature would recur for the same input/state
3. **Patchability** — fix is one sentence and verifiable with a test

If any gate fails → not `code_fix`.

## Examples

| Signal | action |
|--------|--------|
| Null pointer / parse crash in app code | `code_fix` |
| GCP secret or IAM permission denied | `notify` |
| Payment provider timeout 2 minutes | `notify` |
| CPU quota exceeded | `notify` |
| Malformed webhook crashes parser | `code_fix` |
| Auth drift, 401/403, token expired | `investigate` |
| First-seen error, vague message, no stack | `investigate` |
| Performance / latency spike | `notify` |

## Conflict rule

When signals mix (e.g. null pointer **and** quota message), prefer **`notify`** over `code_fix`.

## Output format

Respond with **only** a single JSON object (no markdown fences):

```json
{"action":"code_fix|notify|investigate","category":"short_snake_case","reason":"one sentence"}
```
