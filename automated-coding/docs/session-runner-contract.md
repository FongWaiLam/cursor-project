# Cursor Session Runner Contract

## Input JSON

Path is passed as first CLI arg to the session runner command.

```json
{
  "contract_version": 1,
  "mode": "triage",
  "run_id": "run-1234",
  "cwd": "C:/path/to/repo",
  "prompt": "Prompt text for Cursor",
  "timeout_seconds": 300,
  "output_path": "C:/path/to/session_output.json"
}
```

## Output JSON

The runner must write JSON to `output_path`.

```json
{
  "status": "finished",
  "agent_id": "agent-id",
  "sdk_run_id": "run-id",
  "assistant_text": "Text response from the run",
  "error_kind": "",
  "error": "",
  "transcript_path": "C:/path/to/session_transcript.json"
}
```

## Status Semantics

- `finished`: run completed successfully.
- `error`: run failed, inspect `error`, process stderr, and transcript artifacts.

`error_kind` is a machine-readable classifier for common failures:

- `auth_invalid`
- `timeout`
- `repo_inaccessible`
- `tool_permission_error`
- `runner_error`
