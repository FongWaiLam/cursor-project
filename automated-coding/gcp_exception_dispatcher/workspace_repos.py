from __future__ import annotations

import logging
from pathlib import Path

from .config import GitLabConfig
from .gitlab_client import GitLabClient
from .models import RepoResolution
from .subprocess_util import run_argv

REPOS_SUBDIR = "repos"


def repo_dir_name(project_path: str) -> str:
    """Filesystem-safe directory name for a GitLab path_with_namespace."""
    return project_path.strip().replace("/", "__")


def workspace_repo_path(workspace_root: Path, project_path: str) -> Path:
    return workspace_root / REPOS_SUBDIR / repo_dir_name(project_path)


def configured_project_paths(gitlab_cfg: GitLabConfig) -> tuple[str, ...]:
    paths: set[str] = set(gitlab_cfg.project_ids)
    paths.update(gitlab_cfg.routing_map.values())
    return tuple(sorted(p for p in paths if p.strip()))


def ensure_workspace_repo(
    repo_dir: Path,
    gitlab: GitLabClient,
    resolution: RepoResolution,
    logger: logging.Logger,
) -> None:
    """Clone into WORKSPACE_ROOT/repos on first use; refresh default branch before each fix."""
    clone_url = gitlab.build_clone_url(resolution)
    branch = resolution.default_branch
    git_dir = repo_dir / ".git"
    if git_dir.is_dir():
        _git(["checkout", branch], repo_dir, logger)
        _git(["pull", "--ff-only", "origin", branch], repo_dir, logger)
        logger.info("workspace_repo_refreshed path=%s branch=%s", repo_dir, branch)
        return
    repo_dir.parent.mkdir(parents=True, exist_ok=True)
    _git(["clone", "--branch", branch, clone_url, str(repo_dir)], cwd=None, logger=logger)
    logger.info("workspace_repo_cloned path=%s branch=%s", repo_dir, branch)


def sync_configured_workspace_repos(
    workspace_root: Path,
    gitlab: GitLabClient,
    gitlab_cfg: GitLabConfig,
    logger: logging.Logger,
) -> None:
    """Clone or refresh all repos listed in ROUTING_MAP and GITLAB_PROJECT_IDS at startup."""
    paths = configured_project_paths(gitlab_cfg)
    if not paths:
        logger.info("workspace_repo_sync_skipped reason=no_configured_projects")
        return
    (workspace_root / REPOS_SUBDIR).mkdir(parents=True, exist_ok=True)
    for project_path in paths:
        resolution = gitlab.resolve_project(project_path)
        if not resolution:
            logger.warning("workspace_repo_sync_skip path=%s reason=gitlab_lookup_failed", project_path)
            continue
        repo_dir = workspace_repo_path(workspace_root, resolution.project_path)
        try:
            ensure_workspace_repo(repo_dir, gitlab, resolution, logger)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "workspace_repo_sync_failed path=%s error=%s",
                project_path,
                exc,
            )


def _git(command: list[str], cwd: Path | None, logger: logging.Logger) -> None:
    argv = command if command and command[0] == "git" else ["git", *command]
    run_argv(argv, cwd=cwd, capture_output=True, text=True, check=True)
