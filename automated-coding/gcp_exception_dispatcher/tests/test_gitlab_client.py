from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from gcp_exception_dispatcher.config import GitLabConfig
from gcp_exception_dispatcher.gitlab_client import GitLabClient
from gcp_exception_dispatcher.models import AgentRunResult, ExceptionEvent, RepoResolution, VerificationResult


def _cfg() -> GitLabConfig:
    return GitLabConfig(
        api_url="https://gitlab.example.com/api/v4",
        private_token="token",
        project_ids=(),
        default_base_branch="main",
        metadata_service_key="gcp_service",
        metadata_project_key="gcp_project",
        metadata_env_key="gcp_env",
        mr_target_branch="",
        fallback_comment_project_id="",
        fallback_comment_issue_iid="",
        routing_map={},
        routing_map_case_insensitive=True,
    )


class GitLabMergeRequestFormattingTests(unittest.TestCase):
    def test_create_merge_request_uses_requested_format(self) -> None:
        client = GitLabClient(_cfg())
        event = ExceptionEvent(
            run_id="run-1",
            fingerprint="f" * 64,
            occurred_at=datetime.now(timezone.utc),
            service="svc",
            project_id="hktvmall-koc-nonprod",
            environment="nonprod",
            severity="ERROR",
            message=(
                "Servlet.service() threw exception [Request processing failed; nested exception is "
                "java.lang.NullPointerException] with root cause\n"
                "java.lang.NullPointerException: null\n"
                "    at java.base/java.util.Objects.requireNonNull(Objects.java:209)"
            ),
            stacktrace="at java.base/...",
            labels={
                "error_detail_url": "https://console.cloud.google.com/errors/detail/xyz?project=hktvmall-koc-nonprod",
                "slack_channel": "C123456",
                "slack_thread_ts": "1747040000.123456",
            },
        )
        resolution = RepoResolution("10", "hktv/tw/koc/hktv_koc", "dev", 0.95, "routing_map")
        run = AgentRunResult(
            success=True,
            branch_name="bot/fix-123",
            workspace_path="C:/tmp/repo",
            changed_files=1,
            stdout="at java.base should not be included in MR body",
            stderr="",
            attempts=1,
            prompt_path="C:/tmp/prompt.txt",
        )
        verification = VerificationResult(
            accepted=True,
            reason="verification passed",
            test_command="pytest",
            test_exit_code=0,
            changed_files=2,
            changed_lines=18,
        )

        captured: dict[str, object] = {}

        def _fake_find_user_id(name: str, email: str) -> int | None:
            if "Brian" in name:
                return 222
            if name == "Adriane Lam":
                return 111
            return None

        with patch.object(client, "_commit_changes", return_value=("Adriane Lam", "adriane@example.com")), patch.object(
            client, "_push_branch", return_value=None
        ), patch.object(client, "_find_user_id", side_effect=_fake_find_user_id), patch.object(
            client, "_list_recent_changed_files", return_value=["src/A.java", "src/B.java"]
        ), patch.object(client, "_post", return_value={"web_url": "https://mr/1", "iid": 123}) as mock_post:
            client.create_draft_merge_request(event, resolution, run, verification)
            captured = mock_post.call_args.args[1]

        self.assertEqual(captured["title"], "Fix the Servlet.service() threw exception [Request processing failed; nested exception is java.lang.NullPointerException] with root cause")
        self.assertEqual(captured["labels"], "Fix")
        self.assertEqual(captured["assignee_id"], 111)
        self.assertEqual(captured["reviewer_ids"], [222])
        body = str(captured["description"])
        self.assertIn("## Root Cause", body)
        self.assertIn("## What Changed", body)
        self.assertIn("## Why This Change", body)
        self.assertIn("## Tests Performed", body)
        self.assertIn("## References", body)
        self.assertIn("GCP Error Group Link", body)
        self.assertIn("Slack Thread Link", body)
        self.assertIn("https://slack.com/archives/C123456/p1747040000123456", body)
        self.assertNotIn("at java.base", body)

    def test_build_body_without_reference_labels(self) -> None:
        client = GitLabClient(_cfg())
        event = ExceptionEvent(
            run_id="run-2",
            fingerprint="a" * 64,
            occurred_at=datetime.now(timezone.utc),
            service="svc",
            project_id="proj",
            environment="nonprod",
            severity="ERROR",
            message="NullPointerException in checkout",
            stacktrace="",
            labels={},
        )
        run = AgentRunResult(
            success=True,
            branch_name="bot/fix-abc",
            workspace_path="C:/tmp/repo",
            changed_files=1,
            stdout="",
            stderr="",
            attempts=1,
            prompt_path="C:/tmp/prompt.txt",
        )
        verification = VerificationResult(
            accepted=True,
            reason="ok",
            test_command="pytest",
            test_exit_code=0,
            changed_files=1,
            changed_lines=5,
        )
        resolution = RepoResolution("1", "group/repo", "main", 0.9, "routing_map")
        with tempfile.TemporaryDirectory() as td:
            body = client._build_mr_body(
                event,
                run,
                verification,
                resolution,
                "NullPointerException in checkout",
                Path(td),
            )
        self.assertIn("(not provided)", body)


if __name__ == "__main__":
    unittest.main()
