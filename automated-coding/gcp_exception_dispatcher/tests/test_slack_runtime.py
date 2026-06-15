from __future__ import annotations

import json
import logging
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from gcp_exception_dispatcher.gitlab_client import MergeRequestResult
from gcp_exception_dispatcher.event_contract import DedupeStore
from gcp_exception_dispatcher.models import AgentRunResult, ExceptionEvent, RepoResolution, VerificationResult
from gcp_exception_dispatcher.runtime import DispatcherRuntime, process_event
from gcp_exception_dispatcher.slack_notifier import SlackNotifier, SlackNotifierConfig
from gcp_exception_dispatcher.triage import TriageAction, TriageResult


class _FakeResponse:
    def __init__(self, payload: dict[str, object] | None = None) -> None:
        self._payload = payload or {}

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # type: ignore[no-untyped-def]
        return None

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")


def _event(labels: dict[str, str] | None = None) -> ExceptionEvent:
    return ExceptionEvent(
        run_id="run-1",
        fingerprint="a" * 64,
        occurred_at=datetime.now(timezone.utc),
        service="svc",
        project_id="proj",
        environment="nonprod",
        severity="ERROR",
        message="User H9492001 does not exist",
        stacktrace="",
        labels=labels or {},
    )


class SlackNotifierTests(unittest.TestCase):
    def test_chat_postmessage_uses_channel_and_thread(self) -> None:
        notifier = SlackNotifier(
            SlackNotifierConfig(
                webhook_url="https://hooks.slack.com/services/T/B/X",
                runbook_url="https://runbook",
                default_owner="@oncall",
                bot_token="xoxb-test",
            )
        )
        event = _event({"slack_channel": "C123", "slack_thread_ts": "1747040000.123456"})
        triage = TriageResult(TriageAction.NOTIFY, "operational", 0.9, "quota", "rules")
        calls: list[tuple[str, dict[str, object]]] = []

        def _urlopen(req, timeout=10):  # type: ignore[no-untyped-def]
            payload = json.loads(req.data.decode("utf-8"))
            calls.append((req.full_url, payload))
            return _FakeResponse({"ok": True, "ts": "1747040001.000001"})

        with patch("gcp_exception_dispatcher.slack_notifier.urllib.request.urlopen", side_effect=_urlopen):
            sent = notifier.notify(event, triage)

        self.assertTrue(sent)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "https://slack.com/api/chat.postMessage")
        self.assertEqual(calls[0][1]["channel"], "C123")
        self.assertEqual(calls[0][1]["thread_ts"], "1747040000.123456")

    def test_falls_back_to_webhook_when_api_not_ok(self) -> None:
        notifier = SlackNotifier(
            SlackNotifierConfig(
                webhook_url="https://hooks.slack.com/services/T/B/X",
                runbook_url="",
                default_owner="",
                bot_token="xoxb-test",
            )
        )
        event = _event({"slack_channel": "C123", "slack_ts": "1747040000.123456"})
        triage = TriageResult(TriageAction.NOTIFY, "operational", 0.9, "quota", "rules")
        calls: list[tuple[str, dict[str, object]]] = []

        def _urlopen(req, timeout=10):  # type: ignore[no-untyped-def]
            payload = json.loads(req.data.decode("utf-8"))
            calls.append((req.full_url, payload))
            if "chat.postMessage" in req.full_url:
                return _FakeResponse({"ok": False, "error": "not_in_channel"})
            return _FakeResponse()

        with patch("gcp_exception_dispatcher.slack_notifier.urllib.request.urlopen", side_effect=_urlopen):
            sent = notifier.notify(event, triage)

        self.assertTrue(sent)
        self.assertEqual(len(calls), 2)
        self.assertIn("chat.postMessage", calls[0][0])
        self.assertIn("hooks.slack.com", calls[1][0])
        self.assertEqual(calls[1][1]["thread_ts"], "1747040000.123456")


class RuntimeSlackStatusTests(unittest.TestCase):
    def test_routing_unresolved_posts_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = SimpleNamespace(min_resolution_confidence=0.7, max_retry_attempts=1, workspace_root=Path(td))
            event = _event({"slack_channel": "C123", "slack_thread_ts": "1747040000.123456"})
            resolver = MagicMock()
            resolver.resolve.return_value = None
            runner = MagicMock()
            verifier = MagicMock()
            gitlab = MagicMock()
            triager = MagicMock()
            slack = MagicMock()

            process_event(cfg, event, resolver, runner, verifier, gitlab, triager, slack, logging.getLogger("test"))

            slack.notify_status.assert_called_once()
            kwargs = slack.notify_status.call_args.kwargs
            self.assertEqual(kwargs["status"], "investigate")
            gitlab.post_investigation_comment.assert_called_once()
            summary = Path(td) / event.run_id / "summary.json"
            self.assertTrue(summary.is_file())
            payload = json.loads(summary.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "investigate")
            self.assertEqual(payload["outcome"]["type"], "routing_unresolved")

    def test_code_fix_success_posts_start_and_final_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = SimpleNamespace(
                min_resolution_confidence=0.7,
                max_retry_attempts=1,
                workspace_root=Path(td),
            )
            event = _event({"slack_channel": "C123", "slack_thread_ts": "1747040000.123456"})
            resolution = RepoResolution("10", "group/repo", "main", 0.95, "routing_map")
            resolver = MagicMock()
            resolver.resolve.return_value = resolution
            triager = MagicMock()
            triager.classify.return_value = TriageResult(
                action=TriageAction.CODE_FIX,
                category="app_bug",
                confidence=0.91,
                reason="rule match: typeerror",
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
            )
            verifier = MagicMock()
            verifier.verify.return_value = VerificationResult(
                accepted=True,
                reason="verification passed",
                test_command="pytest",
                test_exit_code=0,
                changed_files=1,
                changed_lines=3,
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

            self.assertEqual(slack.notify_status.call_count, 2)
            first = slack.notify_status.call_args_list[0].kwargs
            second = slack.notify_status.call_args_list[1].kwargs
            self.assertEqual(first["status"], "code_fix_started")
            self.assertEqual(second["status"], "code_fix_completed")
            summary = Path(td) / event.run_id / "summary.json"
            payload = json.loads(summary.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "code_fix_completed")
            self.assertEqual(payload["outcome"]["type"], "draft_mr_created")
            self.assertIn("repos", payload["outcome"]["workspace_repo_path"])

    def test_code_fix_uses_workspace_repo_under_workspace_root(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace_root = Path(td)
            cfg = SimpleNamespace(
                min_resolution_confidence=0.7,
                max_retry_attempts=1,
                workspace_root=workspace_root,
            )
            event = _event({"slack_channel": "C123", "slack_thread_ts": "1747040000.123456"})
            resolution = RepoResolution("10", "group/repo", "main", 0.95, "routing_map")
            resolver = MagicMock()
            resolver.resolve.return_value = resolution
            triager = MagicMock()
            triager.classify.return_value = TriageResult(
                action=TriageAction.CODE_FIX,
                category="app_bug",
                confidence=0.91,
                reason="rule match: typeerror",
                source="rules",
            )
            triager.should_run_agent.return_value = True
            runner = MagicMock()
            expected_repo = workspace_root / "repos" / "group__repo"
            runner.run_fix_attempt.return_value = AgentRunResult(
                success=True,
                branch_name="bot/fix-123",
                workspace_path=str(expected_repo),
                changed_files=1,
                stdout="ok",
                stderr="",
                attempts=1,
                prompt_path=str(workspace_root / event.run_id / "prompt.txt"),
                repo_prepare_source="workspace_repo",
                repo_prepare_reference=str(expected_repo),
            )
            verifier = MagicMock()
            verifier.verify.return_value = VerificationResult(
                accepted=True,
                reason="verification passed",
                test_command="pytest",
                test_exit_code=0,
                changed_files=1,
                changed_lines=3,
            )
            gitlab = MagicMock()
            gitlab.create_draft_merge_request.return_value = MergeRequestResult(
                url="https://gitlab.example/group/repo/-/merge_requests/1",
                iid=1,
            )
            slack = MagicMock()

            with patch("gcp_exception_dispatcher.runtime.ensure_workspace_repo"):
                process_event(cfg, event, resolver, runner, verifier, gitlab, triager, slack, logging.getLogger("test"))

            runner.run_fix_attempt.assert_called_once_with(event, resolution, expected_repo)
            summary = Path(td) / event.run_id / "summary.json"
            payload = json.loads(summary.read_text(encoding="utf-8"))
            self.assertEqual(payload["workspace_repo_path"], str(expected_repo))
            self.assertEqual(payload["session"]["repo_prepare_source"], "workspace_repo")
            self.assertEqual(payload["outcome"]["workspace_repo_path"], str(expected_repo))

    def test_duplicate_event_posts_deduped_thread_notice(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = SimpleNamespace(
                min_resolution_confidence=0.7,
                max_retry_attempts=1,
                workspace_root=Path(td),
                dedupe_window_seconds=900,
                dedupe_error_group_window_seconds=86400,
            )
            resolver = MagicMock()
            resolver.resolve.return_value = None
            runtime = DispatcherRuntime(
                cfg=cfg,
                dedupe=DedupeStore(900, error_group_window_seconds=86400),
                resolver=resolver,
                runner=MagicMock(),
                verifier=MagicMock(),
                gitlab=MagicMock(),
                triager=MagicMock(),
                slack=MagicMock(),
                logger=logging.getLogger("test"),
            )
            event_a = ExceptionEvent(
                run_id="run-a",
                fingerprint="fp-dup",
                occurred_at=datetime.now(timezone.utc),
                service="svc",
                project_id="proj",
                environment="nonprod",
                severity="ERROR",
                message="duplicate test",
                stacktrace="",
                labels={"slack_channel": "C123", "slack_thread_ts": "1747040000.123456"},
            )
            event_b = ExceptionEvent(
                run_id="run-b",
                fingerprint="fp-dup",
                occurred_at=datetime.now(timezone.utc),
                service="svc",
                project_id="proj",
                environment="nonprod",
                severity="ERROR",
                message="duplicate test",
                stacktrace="",
                labels={"slack_channel": "C123", "slack_thread_ts": "1747040000.123456"},
            )

            runtime.ingest_event(event_a)
            runtime.ingest_event(event_b)

            statuses = [call.kwargs.get("status") for call in runtime.slack.notify_status.call_args_list]
            self.assertIn("deduped", statuses)
            dedupe_call = next(call for call in runtime.slack.notify_status.call_args_list if call.kwargs.get("status") == "deduped")
            self.assertIn("prior_run_id=run-a", dedupe_call.kwargs.get("details", ""))
            summary = Path(td) / "run-b" / "summary.json"
            payload = json.loads(summary.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "deduped")
            self.assertEqual(payload["outcome"]["prior_run_id"], "run-a")
            self.assertEqual(payload["outcome"]["duplicate_count_in_window"], 1)
            self.assertIn("first_seen_at", payload["outcome"])


if __name__ == "__main__":
    unittest.main()
