from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from gcp_exception_dispatcher.cursor_triage import CursorTriageClient, CursorTriageConfig
from gcp_exception_dispatcher.cursor_session_adapter import SessionRunnerResult
from gcp_exception_dispatcher.models import ExceptionEvent


def _event(message: str = "", stacktrace: str = "") -> ExceptionEvent:
    return ExceptionEvent(
        run_id="run-triage",
        fingerprint="fp-triage",
        occurred_at=datetime.now(timezone.utc),
        service="svc",
        project_id="proj",
        environment="nonprod",
        severity="ERROR",
        message=message,
        stacktrace=stacktrace,
        labels={},
    )


class CursorTriageTests(unittest.TestCase):
    def test_build_prompt_truncates_large_payload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = CursorTriageConfig(
                workspace_root=Path(td),
                agent_command="agent -p",
                cursor_execution_mode="cli",
                cursor_sdk_runner_command="node ./cursor-session-runner/dist/runner.js",
                timeout_seconds=30,
                skill_path=Path(td) / "missing-skill.md",
            )
            client = CursorTriageClient(cfg)
            event = _event(message="m" * 10_000, stacktrace="s" * 20_000)
            prompt = client._build_prompt(event)  # type: ignore[attr-defined]
            self.assertLessEqual(len(prompt), 12_000)
            self.assertIn("[truncated]", prompt)

    def test_command_line_too_long_sets_explicit_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = CursorTriageConfig(
                workspace_root=Path(td),
                agent_command="agent -p",
                cursor_execution_mode="cli",
                cursor_sdk_runner_command="node ./cursor-session-runner/dist/runner.js",
                timeout_seconds=30,
                skill_path=Path(td) / "missing-skill.md",
            )
            client = CursorTriageClient(cfg)
            event = _event(message="something ambiguous", stacktrace="trace")

            def _fake_invoke(prompt: str, cwd: Path) -> tuple[str, str, int]:
                return ("", "The command line is too long.", 1)

            client._invoke_agent = _fake_invoke  # type: ignore[method-assign]
            result = client.classify(event)
            self.assertIsNone(result)
            self.assertEqual(event.labels.get("cursor_triage_status"), "command_line_too_long")
            meta = Path(td) / event.run_id / "triage" / "triage_meta.json"
            payload = json.loads(meta.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "command_line_too_long")

    def test_sdk_error_is_classified_for_auth_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = CursorTriageConfig(
                workspace_root=Path(td),
                agent_command="agent -p",
                cursor_execution_mode="sdk",
                cursor_sdk_runner_command="node ./cursor-session-runner/dist/runner.js",
                timeout_seconds=30,
                skill_path=Path(td) / "missing-skill.md",
            )
            client = CursorTriageClient(cfg)
            event = _event(message="ambiguous", stacktrace="trace")

            fake = SessionRunnerResult(
                status="error",
                stdout="",
                stderr="401 unauthorized",
                exit_code=1,
                agent_id="",
                run_id="",
                response_text="",
                output_json={"status": "error", "error": "CursorAgentError: invalid api key"},
            )

            with patch("gcp_exception_dispatcher.cursor_triage.run_cursor_session", return_value=fake):
                result = client.classify(event)

            self.assertIsNone(result)
            self.assertEqual(event.labels.get("cursor_triage_status"), "sdk_auth_invalid")
            self.assertIn("auth/key invalid", event.labels.get("cursor_triage_reason", ""))
            meta = Path(td) / event.run_id / "triage" / "triage_meta.json"
            payload = json.loads(meta.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "sdk_auth_invalid")
            self.assertEqual(payload["execution_mode"], "sdk")


if __name__ == "__main__":
    unittest.main()
