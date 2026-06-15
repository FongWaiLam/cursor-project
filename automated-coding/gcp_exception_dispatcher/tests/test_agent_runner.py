from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from gcp_exception_dispatcher.agent_runner import AgentRunner, AgentRunnerConfig
from gcp_exception_dispatcher.models import ExceptionEvent, RepoResolution
from gcp_exception_dispatcher.repo_text import fix_branch_name, fix_branch_slug


def _event(message: str = "java.lang.NullPointerException in checkout flow") -> ExceptionEvent:
    return ExceptionEvent(
        run_id="run-local",
        fingerprint="f" * 64,
        occurred_at=datetime.now(timezone.utc),
        service="hktv-koc-backend-mongo",
        project_id="proj",
        environment="nonprod",
        severity="ERROR",
        message=message,
        stacktrace="at java.base/java.util.Objects.requireNonNull(Objects.java:209)",
        labels={},
    )


class RepoTextTests(unittest.TestCase):
    def test_fix_branch_slug_from_exception_message(self) -> None:
        slug = fix_branch_slug(
            "Servlet.service() threw exception [nested exception is java.lang.NullPointerException]"
        )
        self.assertIn("null", slug)
        self.assertIn("pointer", slug)

    def test_fix_branch_name_uses_fix_prefix(self) -> None:
        self.assertTrue(fix_branch_name("NullPointerException in checkout").startswith("fix/fix-"))


class AgentRunnerWorkspaceRepoTests(unittest.TestCase):
    def test_workspace_repo_uses_shared_clone_without_per_run_copy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace_repo = Path(td) / "repos" / "group__repo"
            workspace_repo.mkdir(parents=True)
            (workspace_repo / ".git").mkdir()
            workspace_root = Path(td) / "workspace"
            runner = AgentRunner(
                AgentRunnerConfig(
                    workspace_root=workspace_root,
                    agent_command="agent -p",
                    cursor_execution_mode="cli",
                    cursor_sdk_runner_command="node runner.js",
                    timeout_seconds=30,
                    retry_count=0,
                )
            )
            event = _event()
            resolution = RepoResolution("318", "hktv/tw/koc/hktv_koc", "dev", 1.0, "routing_map")
            commands: list[tuple[list[str], Path]] = []

            def _fake_run(command: list[str], cwd: Path | None = None) -> None:
                commands.append((command, cwd or Path(".")))

            with patch.object(runner, "_invoke_agent", return_value=("", "", 0, "", "")), patch.object(
                runner, "_count_changed_files", return_value=0
            ), patch.object(runner, "_run", side_effect=_fake_run):
                result = runner.run_fix_attempt(event, resolution, workspace_repo)

            self.assertEqual(result.repo_prepare_source, "workspace_repo")
            self.assertEqual(Path(result.workspace_path), workspace_repo.resolve())
            self.assertTrue((workspace_root / event.run_id / "prompt.txt").exists())
            git_cmds = [cmd for cmd, _ in commands]
            self.assertEqual(git_cmds[0], ["git", "checkout", "dev"])
            self.assertEqual(git_cmds[1], ["git", "pull", "--ff-only", "origin", "dev"])
            self.assertTrue(git_cmds[2][0:3] == ["git", "checkout", "-b"])
            self.assertTrue(git_cmds[2][3].startswith("fix/fix-"))


if __name__ == "__main__":
    unittest.main()
