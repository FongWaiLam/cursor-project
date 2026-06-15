from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock
from unittest.mock import patch

from gcp_exception_dispatcher.config import GitLabConfig
from gcp_exception_dispatcher.models import RepoResolution
from gcp_exception_dispatcher.workspace_repos import (
    _git,
    configured_project_paths,
    ensure_workspace_repo,
    repo_dir_name,
    workspace_repo_path,
)


class WorkspaceReposTests(unittest.TestCase):
    def test_repo_dir_name_sanitizes_slashes(self) -> None:
        self.assertEqual(repo_dir_name("hktv/tw/koc/hktv_koc"), "hktv__tw__koc__hktv_koc")

    def test_workspace_repo_path_under_repos_subdir(self) -> None:
        root = Path("C:/work")
        self.assertEqual(
            workspace_repo_path(root, "group/repo"),
            Path("C:/work/repos/group__repo"),
        )

    def test_configured_project_paths_merges_routing_and_ids(self) -> None:
        cfg = GitLabConfig(
            api_url="https://gitlab.com/api/v4",
            private_token="",
            project_ids=("b/proj",),
            default_base_branch="main",
            metadata_service_key="gcp_service",
            metadata_project_key="gcp_project",
            metadata_env_key="gcp_env",
            mr_target_branch="",
            fallback_comment_project_id="",
            fallback_comment_issue_iid="",
            routing_map={"svc-a": "a/proj", "svc-b": "b/proj"},
            routing_map_case_insensitive=True,
        )
        self.assertEqual(configured_project_paths(cfg), ("a/proj", "b/proj"))

    def test_git_refresh_prepends_git_executable(self) -> None:
        with patch("gcp_exception_dispatcher.workspace_repos.run_argv") as run_argv:
            _git(["checkout", "dev"], Path("/repo"), mock.Mock())
            _git(["pull", "--ff-only", "origin", "dev"], Path("/repo"), mock.Mock())
        self.assertEqual(run_argv.call_args_list[0][0][0], ["git", "checkout", "dev"])
        self.assertEqual(
            run_argv.call_args_list[1][0][0],
            ["git", "pull", "--ff-only", "origin", "dev"],
        )

    def test_ensure_workspace_repo_refresh_uses_git(self) -> None:
        with patch("gcp_exception_dispatcher.workspace_repos.run_argv") as run_argv:
            with patch("pathlib.Path.is_dir", return_value=True):
                ensure_workspace_repo(
                    Path("/work/repos/group__repo"),
                    mock.Mock(build_clone_url=lambda _r: "https://example/repo.git"),
                    RepoResolution(
                        project_id="1",
                        project_path="group/repo",
                        default_branch="dev",
                        confidence=1.0,
                        reason="test",
                    ),
                    mock.Mock(),
                )
        commands = [call[0][0] for call in run_argv.call_args_list]
        self.assertEqual(commands[0], ["git", "checkout", "dev"])
        self.assertEqual(commands[1], ["git", "pull", "--ff-only", "origin", "dev"])


if __name__ == "__main__":
    unittest.main()
