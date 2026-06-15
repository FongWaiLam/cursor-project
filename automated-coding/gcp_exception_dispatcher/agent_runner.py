from __future__ import annotations

import os
import shlex
from dataclasses import dataclass
from pathlib import Path

from .cursor_session_adapter import run_cursor_session
from .models import AgentRunResult, ExceptionEvent, RepoResolution
from .repo_text import fix_branch_name
from .subprocess_util import run_argv


@dataclass(frozen=True)
class AgentRunnerConfig:
    workspace_root: Path
    agent_command: str
    cursor_execution_mode: str
    cursor_sdk_runner_command: str
    timeout_seconds: int
    retry_count: int


class AgentRunner:
    def __init__(self, config: AgentRunnerConfig) -> None:
        self._config = config

    def run_fix_attempt(
        self,
        event: ExceptionEvent,
        resolution: RepoResolution,
        repo_dir: Path,
    ) -> AgentRunResult:
        workspace = self._config.workspace_root / event.run_id
        workspace.mkdir(parents=True, exist_ok=True)
        branch = fix_branch_name(event.message, event.fingerprint)
        repo_dir = repo_dir.resolve()
        repo_source, repo_reference = self._prepare_workspace_repo(repo_dir, resolution.default_branch)
        self._run(["git", "checkout", "-b", branch], cwd=repo_dir)
        prompt_path = workspace / "prompt.txt"
        prompt_path.write_text(self._build_prompt(event, resolution), encoding="utf-8")
        attempts = max(1, self._config.retry_count + 1)
        last_stdout = ""
        last_stderr = ""
        for idx in range(1, attempts + 1):
            stdout, stderr, code, session_agent_id, session_run_id = self._invoke_agent(
                event.run_id,
                prompt_path,
                repo_dir,
            )
            last_stdout, last_stderr = stdout, stderr
            if code == 0:
                break
        changed_files = self._count_changed_files(repo_dir)
        success = changed_files > 0
        return AgentRunResult(
            success=success,
            branch_name=branch,
            workspace_path=str(repo_dir),
            changed_files=changed_files,
            stdout=last_stdout,
            stderr=last_stderr,
            attempts=attempts,
            prompt_path=str(prompt_path),
            session_agent_id=session_agent_id,
            session_run_id=session_run_id,
            repo_prepare_source=repo_source,
            repo_prepare_reference=repo_reference,
        )

    def _invoke_agent(self, run_id: str, prompt_path: Path, repo_dir: Path) -> tuple[str, str, int, str, str]:
        if self._config.cursor_execution_mode == "sdk":
            session = run_cursor_session(
                runner_command=self._config.cursor_sdk_runner_command,
                workspace=prompt_path.parent / "session",
                mode="code_fix",
                run_id=run_id,
                cwd=repo_dir,
                prompt=prompt_path.read_text(encoding="utf-8"),
                timeout_seconds=self._config.timeout_seconds,
            )
            code = 0 if session.status == "finished" else (session.exit_code or 1)
            return session.stdout, session.stderr, code, session.agent_id, session.run_id
        command_parts = shlex.split(self._config.agent_command) + [prompt_path.read_text(encoding="utf-8")]
        process = run_argv(
            command_parts,
            cwd=repo_dir,
            capture_output=True,
            text=True,
            timeout=self._config.timeout_seconds,
            env=os.environ.copy(),
        )
        return process.stdout, process.stderr, process.returncode, "", ""

    def _prepare_workspace_repo(self, repo_dir: Path, base_branch: str) -> tuple[str, str]:
        if not (repo_dir / ".git").is_dir():
            raise FileNotFoundError(f"workspace repo missing or not a git directory: {repo_dir}")
        self._run(["git", "checkout", base_branch], cwd=repo_dir)
        self._run(["git", "pull", "--ff-only", "origin", base_branch], cwd=repo_dir)
        return ("workspace_repo", str(repo_dir))

    @staticmethod
    def _count_changed_files(repo_dir: Path) -> int:
        result = run_argv(
            ["git", "status", "--porcelain"],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        return len([line for line in result.stdout.splitlines() if line.strip()])

    @staticmethod
    def _run(command: list[str], cwd: Path | None = None) -> None:
        run_argv(command, cwd=cwd, capture_output=True, text=True, check=True)

    @staticmethod
    def _build_prompt(event: ExceptionEvent, resolution: RepoResolution) -> str:
        return (
            "You are fixing a production exception. Make the minimal safe code change and validate with tests.\n\n"
            f"Run ID: {event.run_id}\n"
            f"Service: {event.service}\n"
            f"GCP Project: {event.project_id}\n"
            f"Environment: {event.environment}\n"
            f"Severity: {event.severity}\n"
            f"Repository: {resolution.project_path}\n"
            f"Exception message: {event.message}\n\n"
            "Stacktrace:\n"
            f"{event.stacktrace}\n\n"
            "Rules:\n"
            "- Keep changes focused and reversible.\n"
            "- Do not touch unrelated files.\n"
            "- Do not remove tests.\n"
            "- If root cause is infra, config, IAM, quota, or a transient upstream failure, stop with no file changes.\n"
            "- Do not add new dependencies unless the fix cannot be done otherwise.\n"
            "- Explain root cause and fix in commit body suggestion.\n"
        )
