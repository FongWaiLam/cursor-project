# Run inspection quick guide

Use this when inspecting a single run under `WORKSPACE_ROOT/<run_id>/`.

## Folder layout

- `summary.json`: top-level lifecycle status, triage decision, outcome, and local repo path metadata.
- `prompt.txt`: code-fix prompt sent to Cursor (code-fix path only).
- `WORKSPACE_ROOT/repos/<gitlab-path>/`: shared git clone for the routed project (checkout base branch, `git pull`, then `fix/fix-<root-cause-slug>`). Per-run artifacts stay under `WORKSPACE_ROOT/<run_id>/` (prompt, session).
- `triage/`: triage-only artifacts for ambiguous cases.
- `triage/prompt.txt`: triage prompt.
- `triage/agent_stdout.txt` and `triage/agent_stderr.txt`: runner/CLI process output.
- `triage/triage_result.json`: explicit triage response file (when written by agent).
- `triage/triage_meta.json`: triage execution status and diagnostics.
- `triage/session/session_input.json`: SDK runner contract input.
- `triage/session/session_output.json`: SDK runner output (status/error/assistant_text/ids).
- `triage/session/session_transcript.json`: conversation history (when SDK run exposes conversation).

## Quick diagnosis by status

- `summary.status=deduped`: duplicate in dedupe window; inspect `summary.outcome.prior_run_id`, `match_kind` (`fingerprint` or `error_group`), and open the prior run.
- `summary.status=investigate` with `outcome.type=routing_unresolved`: update `ROUTING_MAP` or GitLab metadata tags.
- `summary.status=notify`: operational/transient issue; confirm runbook and owner labels.
- `summary.status=code_fix_started` stuck/no follow-up: check runner process logs and repository accessibility.
- `summary.status=code_fix_not_merged`: verification failed; inspect `summary.outcome.reason` and test output.
- `summary.status=code_fix_failed`: runner failed after retries; review stderr and triage/session artifacts.
- `summary.status=code_fix_completed`: draft MR created; validate MR diff and test evidence.

## Triage meta status hints

- `ok_from_result_file` / `ok_from_output`: triage succeeded.
- `no_json_output` / `invalid_triage_result_json`: model output format issue.
- `command_line_too_long`: CLI prompt too large (CLI mode).
- `sdk_auth_invalid`: API key/auth issue (`CURSOR_SDK_API_KEY` or `CURSOR_API_KEY`).
- `sdk_timeout`: increase timeout or reduce prompt size.
- `sdk_repo_inaccessible`: fix cwd/path availability for runner.
- `sdk_tool_permission_error`: tool access denied in run.
- `sdk_runner_failed`: general SDK failure, inspect `triage/session/session_output.json` `error`.
