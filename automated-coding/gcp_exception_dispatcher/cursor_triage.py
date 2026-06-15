from __future__ import annotations

import json
import logging
import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .cursor_session_adapter import run_cursor_session
from .models import ExceptionEvent
from .subprocess_util import run_argv
from .triage import TriageAction, TriageResult, parse_triage_response_json

logger = logging.getLogger(__name__)
_MAX_SKILL_CHARS = 4_000
_MAX_MESSAGE_CHARS = 1_500
_MAX_STACKTRACE_CHARS = 5_000
_MAX_LABELS_CHARS = 1_500
_MAX_PROMPT_CHARS = 12_000


@dataclass(frozen=True)
class CursorTriageConfig:
    workspace_root: Path
    agent_command: str
    cursor_execution_mode: str
    cursor_sdk_runner_command: str
    timeout_seconds: int
    skill_path: Path


class CursorTriageClient:
    """Classify ambiguous events via Cursor CLI (cloud or local per AGENT_COMMAND)."""

    def __init__(self, config: CursorTriageConfig) -> None:
        self._config = config

    def classify(self, event: ExceptionEvent) -> TriageResult | None:
        workspace = self._config.workspace_root / event.run_id / "triage"
        workspace.mkdir(parents=True, exist_ok=True)
        prompt = self._build_prompt(event)
        prompt_path = workspace / "prompt.txt"
        prompt_path.write_text(prompt, encoding="utf-8")
        if self._config.cursor_execution_mode == "sdk":
            command_text = f"{self._config.cursor_sdk_runner_command} {workspace / 'session' / 'session_input.json'}"
        else:
            command_text = " ".join(shlex.split(self._config.agent_command) + [prompt])
        (workspace / "agent_command.txt").write_text(command_text, encoding="utf-8")
        session_response_text = ""
        try:
            if self._config.cursor_execution_mode == "sdk":
                session = run_cursor_session(
                    runner_command=self._config.cursor_sdk_runner_command,
                    workspace=workspace / "session",
                    mode="triage",
                    run_id=event.run_id,
                    cwd=workspace,
                    prompt=prompt,
                    timeout_seconds=self._config.timeout_seconds,
                )
                stdout, stderr, code = session.stdout, session.stderr, session.exit_code
                session_response_text = session.response_text
                if session.agent_id:
                    event.labels["cursor_triage_agent_id"] = session.agent_id
                if session.run_id:
                    event.labels["cursor_triage_run_id"] = session.run_id
                if session.status != "finished":
                    failure_status, failure_reason = _classify_sdk_failure(session)
                    event.labels["cursor_triage_status"] = failure_status
                    event.labels["cursor_triage_reason"] = failure_reason
                    self._write_triage_meta(
                        workspace,
                        {
                            "status": failure_status,
                            "reason": failure_reason,
                            "exit_code": code,
                            "sdk_status": session.status,
                            "sdk_error": str(session.output_json.get("error", "")),
                            "stdout_chars": len(stdout or ""),
                            "stderr_chars": len(stderr or ""),
                            "prompt_chars": len(prompt),
                        },
                    )
                    return None
            else:
                stdout, stderr, code = self._invoke_agent(prompt, workspace)
        except Exception as exc:  # noqa: BLE001
            status = "agent_invocation_failed"
            if "command line is too long" in str(exc).lower():
                status = "command_line_too_long"
            self._write_triage_meta(
                workspace,
                {
                    "status": status,
                    "error": str(exc),
                    "prompt_chars": len(prompt),
                },
            )
            event.labels["cursor_triage_status"] = status
            logger.warning("cursor triage agent failed: %s", exc)
            return None
        (workspace / "agent_stdout.txt").write_text(stdout or "", encoding="utf-8")
        (workspace / "agent_stderr.txt").write_text(stderr or "", encoding="utf-8")
        result_path = workspace / "triage_result.json"
        if result_path.is_file():
            try:
                parsed = json.loads(result_path.read_text(encoding="utf-8"))
                result = _result_from_parsed(parsed, source="cursor")
                if result is not None:
                    event.labels["cursor_triage_status"] = "ok_from_result_file"
                    self._write_triage_meta(
                        workspace,
                        {
                            "status": "ok_from_result_file",
                            "exit_code": code,
                            "stdout_chars": len(stdout or ""),
                            "stderr_chars": len(stderr or ""),
                        },
                    )
                else:
                    event.labels["cursor_triage_status"] = "invalid_triage_result_json"
                    self._write_triage_meta(
                        workspace,
                        {
                            "status": "invalid_triage_result_json",
                            "exit_code": code,
                            "stdout_chars": len(stdout or ""),
                            "stderr_chars": len(stderr or ""),
                        },
                    )
                return result
            except (json.JSONDecodeError, TypeError, ValueError):
                event.labels["cursor_triage_status"] = "invalid_triage_result_json"
                self._write_triage_meta(
                    workspace,
                    {
                        "status": "invalid_triage_result_json",
                        "exit_code": code,
                        "stdout_chars": len(stdout or ""),
                        "stderr_chars": len(stderr or ""),
                    },
                )
        combined = "\n".join(part for part in (stdout, stderr, session_response_text) if part)
        parsed = parse_triage_response_json(combined)
        if parsed is None:
            status = "no_json_output"
            if "command line is too long" in (stderr or "").lower():
                status = "command_line_too_long"
            event.labels["cursor_triage_status"] = status
            self._write_triage_meta(
                workspace,
                {
                    "status": status,
                    "exit_code": code,
                    "stdout_chars": len(stdout or ""),
                    "stderr_chars": len(stderr or ""),
                    "prompt_chars": len(prompt),
                },
            )
            logger.info(
                "cursor triage: no JSON in agent output (exit=%s, stdout=%d chars, stderr=%d chars)",
                code,
                len(stdout or ""),
                len(stderr or ""),
            )
            return None
        result = _result_from_parsed(parsed, source="cursor")
        if result is None:
            event.labels["cursor_triage_status"] = "invalid_parsed_action"
            self._write_triage_meta(
                workspace,
                {
                    "status": "invalid_parsed_action",
                    "exit_code": code,
                    "stdout_chars": len(stdout or ""),
                    "stderr_chars": len(stderr or ""),
                },
            )
            return None
        event.labels["cursor_triage_status"] = "ok_from_output"
        self._write_triage_meta(
            workspace,
            {
                "status": "ok_from_output",
                "exit_code": code,
                "stdout_chars": len(stdout or ""),
                "stderr_chars": len(stderr or ""),
            },
        )
        if code != 0:
            return TriageResult(
                action=result.action,
                category=result.category,
                confidence=max(0.5, result.confidence - 0.1),
                reason=f"{result.reason} (agent exit {code})",
                source="cursor",
            )
        return result

    def _invoke_agent(self, prompt: str, cwd: Path) -> tuple[str, str, int]:
        command_parts = shlex.split(self._config.agent_command) + [prompt]
        process = run_argv(
            command_parts,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=self._config.timeout_seconds,
            env=os.environ.copy(),
        )
        return process.stdout, process.stderr, process.returncode

    def _write_triage_meta(self, workspace: Path, payload: dict[str, Any]) -> None:
        try:
            enriched = dict(payload)
            enriched.setdefault("execution_mode", self._config.cursor_execution_mode)
            (workspace / "triage_meta.json").write_text(json.dumps(enriched, indent=2, sort_keys=True), encoding="utf-8")
        except OSError:
            logger.warning("cursor triage: failed to write triage_meta.json")

    def _build_prompt(self, event: ExceptionEvent) -> str:
        skill_path = self._config.skill_path.resolve()
        skill_body = ""
        if skill_path.is_file():
            skill_body = _clip(skill_path.read_text(encoding="utf-8"), _MAX_SKILL_CHARS)
        labels_json = _clip(json.dumps(event.labels, sort_keys=True), _MAX_LABELS_CHARS)
        message = _clip(event.message or "", _MAX_MESSAGE_CHARS)
        stacktrace = _clip(event.stacktrace or "(none)", _MAX_STACKTRACE_CHARS)
        prompt = (
            "You are triaging a production exception. Classification only — do not edit files or run fixes.\n\n"
            f"Follow the triage skill (also pasted below). Skill file: {skill_path}\n\n"
            "--- TRIAGE SKILL ---\n"
            f"{skill_body}\n"
            "--- END SKILL ---\n\n"
            "Exception to classify:\n"
            f"- Run ID: {event.run_id}\n"
            f"- Service: {event.service}\n"
            f"- GCP Project: {event.project_id}\n"
            f"- Environment: {event.environment}\n"
            f"- Severity: {event.severity}\n"
            f"- Message: {message}\n"
            f"- Stacktrace:\n{stacktrace}\n"
            f"- Labels: {labels_json}\n\n"
            "If labels include `error_detail_url` for console.cloud.google.com, treat it as reference only. "
            "Do not rely on opening the console URL because automation may not have an authenticated Google session.\n\n"
            "Write your decision to `triage_result.json` in the current directory with keys: "
            "action, category, reason.\n"
            "Also print the same JSON object as the last line of your response.\n"
        )
        return _clip(prompt, _MAX_PROMPT_CHARS)


def _result_from_parsed(parsed: dict[str, object], source: str) -> TriageResult | None:
    action_raw = str(parsed.get("action", "")).strip().lower()
    if action_raw not in {a.value for a in TriageAction}:
        return None
    return TriageResult(
        action=TriageAction(action_raw),
        category=str(parsed.get("category", "cursor")),
        confidence=0.75,
        reason=str(parsed.get("reason", "cursor classification")),
        source=source,
    )


def _clip(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    keep = max(0, limit - len("\n...[truncated]"))
    return value[:keep] + "\n...[truncated]"


def _classify_sdk_failure(session: Any) -> tuple[str, str]:
    error_kind = str(session.output_json.get("error_kind", "") or "").strip().lower()
    if error_kind == "auth_invalid":
        return ("sdk_auth_invalid", "Cursor SDK auth/key invalid; verify CURSOR_SDK_API_KEY or CURSOR_API_KEY.")
    if error_kind == "timeout":
        return ("sdk_timeout", "Cursor SDK run timed out before classification completed.")
    if error_kind == "repo_inaccessible":
        return ("sdk_repo_inaccessible", "Cursor SDK local workspace/repo path is inaccessible for triage run.")
    if error_kind == "tool_permission_error":
        return ("sdk_tool_permission_error", "Cursor SDK tool or permission error blocked triage execution.")
    error_text = str(session.output_json.get("error", "") or "")
    combined = f"{error_text}\n{session.stderr or ''}\n{session.stdout or ''}".lower()
    if re.search(r"missing\s+cursor_sdk_api_key|unauthorized|401|invalid\s+api\s*key|authentication", combined):
        return ("sdk_auth_invalid", "Cursor SDK auth/key invalid; verify CURSOR_SDK_API_KEY or CURSOR_API_KEY.")
    if re.search(r"timeout|timed\s*out|deadline\s*exceeded", combined):
        return ("sdk_timeout", "Cursor SDK run timed out before classification completed.")
    if re.search(r"repo|cwd|directory|path|enoent|not\s+found|inaccessible", combined):
        return ("sdk_repo_inaccessible", "Cursor SDK local workspace/repo path is inaccessible for triage run.")
    if re.search(r"permission|denied|forbidden|tool|not\s+allowed|not\s+permitted", combined):
        return ("sdk_tool_permission_error", "Cursor SDK tool or permission error blocked triage execution.")
    return ("sdk_runner_failed", "Cursor SDK runner failed; inspect triage/session/session_output.json and stderr.")
