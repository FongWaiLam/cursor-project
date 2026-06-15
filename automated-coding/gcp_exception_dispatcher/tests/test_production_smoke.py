from __future__ import annotations

import json
import logging
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from gcp_exception_dispatcher.event_contract import DedupeStore
from gcp_exception_dispatcher.gitlab_client import MergeRequestResult
from gcp_exception_dispatcher.models import AgentRunResult, ExceptionEvent, RepoResolution, VerificationResult
from gcp_exception_dispatcher.runtime import DispatcherRuntime, process_event
from gcp_exception_dispatcher.triage import TriageAction, TriageResult


def _event(run_id: str, message: str = "synthetic alert", fingerprint: str | None = None) -> ExceptionEvent:
    return ExceptionEvent(
        run_id=run_id,
        fingerprint=fingerprint or f"fp-{run_id}",
        occurred_at=datetime.now(timezone.utc),
        service="checkout-api",
        project_id="proj",
        environment="nonprod",
        severity="ERROR",
        message=message,
        stacktrace="",
        labels={"slack_channel": "C123", "slack_thread_ts": "1747040000.123456"},
    )


class ProductionWorkflowSmokeTests(unittest.TestCase):
    def test_investigate_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = SimpleNamespace(min_resolution_confidence=0.7, max_retry_attempts=1, workspace_root=Path(td))
            event = _event("run-investigate")
            resolver = MagicMock()
            resolver.resolve.return_value = None
            runner = MagicMock()
            verifier = MagicMock()
            gitlab = MagicMock()
            triager = MagicMock()
            slack = MagicMock()

            process_event(cfg, event, resolver, runner, verifier, gitlab, triager, slack, logging.getLogger("test"))

            slack.notify_status.assert_called_once()
            self.assertEqual(slack.notify_status.call_args.kwargs["status"], "investigate")
            payload = json.loads((Path(td) / event.run_id / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "investigate")

    def test_notify_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = SimpleNamespace(min_resolution_confidence=0.7, max_retry_attempts=1, workspace_root=Path(td))
            event = _event("run-notify", "Gateway timeout while calling upstream")
            resolution = RepoResolution("10", "group/repo", "main", 0.95, "routing_map")
            resolver = MagicMock()
            resolver.resolve.return_value = resolution
            triager = MagicMock()
            triager.classify.return_value = TriageResult(
                action=TriageAction.NOTIFY,
                category="operational",
                confidence=0.9,
                reason="gateway timeout",
                source="rules",
            )
            triager.should_run_agent.return_value = False
            runner = MagicMock()
            verifier = MagicMock()
            gitlab = MagicMock()
            slack = MagicMock()

            process_event(cfg, event, resolver, runner, verifier, gitlab, triager, slack, logging.getLogger("test"))

            slack.notify.assert_called_once()
            payload = json.loads((Path(td) / event.run_id / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "notify")

    def test_code_fix_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = SimpleNamespace(min_resolution_confidence=0.7, max_retry_attempts=1, workspace_root=Path(td))
            event = _event("run-code-fix", "NullPointerException in checkout")
            resolution = RepoResolution("10", "group/repo", "main", 0.95, "routing_map")
            resolver = MagicMock()
            resolver.resolve.return_value = resolution
            triager = MagicMock()
            triager.classify.return_value = TriageResult(
                action=TriageAction.CODE_FIX,
                category="app_bug",
                confidence=0.91,
                reason="nullpointer",
                source="rules",
            )
            triager.should_run_agent.return_value = True
            runner = MagicMock()
            runner.run_fix_attempt.return_value = AgentRunResult(
                success=True,
                branch_name="bot/fix-123",
                workspace_path="C:/tmp/repo",
                changed_files=1,
                stdout="ok",
                stderr="",
                attempts=1,
                prompt_path="C:/tmp/prompt.txt",
                repo_prepare_source="workspace_repo",
                repo_prepare_reference="C:/work/repos/group__repo",
            )
            verifier = MagicMock()
            verifier.verify.return_value = VerificationResult(
                accepted=True,
                reason="verification passed",
                test_command="pytest",
                test_exit_code=0,
                changed_files=1,
                changed_lines=4,
            )
            gitlab = MagicMock()
            gitlab.build_clone_url.return_value = "https://gitlab.example/group/repo.git"
            gitlab.create_draft_merge_request.return_value = MergeRequestResult(
                url="https://gitlab.example/group/repo/-/merge_requests/1",
                iid=1,
            )
            slack = MagicMock()

            with patch("gcp_exception_dispatcher.runtime.ensure_workspace_repo"):
                process_event(cfg, event, resolver, runner, verifier, gitlab, triager, slack, logging.getLogger("test"))

            statuses = [call.kwargs["status"] for call in slack.notify_status.call_args_list]
            self.assertEqual(statuses, ["code_fix_started", "code_fix_completed"])
            payload = json.loads((Path(td) / event.run_id / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "code_fix_completed")

    def test_dedupe_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = SimpleNamespace(
                min_resolution_confidence=0.7,
                max_retry_attempts=1,
                workspace_root=Path(td),
                dedupe_window_seconds=900,
                dedupe_error_group_window_seconds=86400,
            )
            runtime = DispatcherRuntime(
                cfg=cfg,
                dedupe=DedupeStore(900, error_group_window_seconds=86400),
                resolver=MagicMock(),
                runner=MagicMock(),
                verifier=MagicMock(),
                gitlab=MagicMock(),
                triager=MagicMock(),
                slack=MagicMock(),
                logger=logging.getLogger("test"),
            )
            runtime.resolver.resolve.return_value = None
            event_a = _event("run-dup-a", fingerprint="fp-dup")
            event_b = _event("run-dup-b", fingerprint="fp-dup")

            runtime.ingest_event(event_a)
            runtime.ingest_event(event_b)

            statuses = [call.kwargs.get("status") for call in runtime.slack.notify_status.call_args_list]
            self.assertIn("deduped", statuses)
            payload = json.loads((Path(td) / event_b.run_id / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "deduped")
            self.assertEqual(payload["outcome"]["prior_run_id"], "run-dup-a")


if __name__ == "__main__":
    unittest.main()
