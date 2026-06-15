from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from .models import AgentRunResult, VerificationResult
from .subprocess_util import run_argv


@dataclass(frozen=True)
class VerificationConfig:
    test_command: str
    max_changed_files: int
    max_changed_lines: int
    allow_no_tests: bool


class VerificationGate:
    def __init__(self, config: VerificationConfig) -> None:
        self._config = config

    def verify(self, run: AgentRunResult) -> VerificationResult:
        repo_dir = Path(run.workspace_path)
        files = self._changed_files(repo_dir)
        lines = self._changed_lines(repo_dir)
        if files == 0:
            return VerificationResult(
                accepted=False,
                reason="agent produced no code changes",
                test_command=self._config.test_command,
                test_exit_code=None,
                changed_files=files,
                changed_lines=lines,
            )
        if files > self._config.max_changed_files:
            return VerificationResult(
                accepted=False,
                reason=f"too many changed files ({files}>{self._config.max_changed_files})",
                test_command=self._config.test_command,
                test_exit_code=None,
                changed_files=files,
                changed_lines=lines,
            )
        if lines > self._config.max_changed_lines:
            return VerificationResult(
                accepted=False,
                reason=f"too many changed lines ({lines}>{self._config.max_changed_lines})",
                test_command=self._config.test_command,
                test_exit_code=None,
                changed_files=files,
                changed_lines=lines,
            )
        exit_code = self._run_tests(repo_dir)
        if exit_code is None and not self._config.allow_no_tests:
            return VerificationResult(
                accepted=False,
                reason="no test command configured",
                test_command=self._config.test_command,
                test_exit_code=None,
                changed_files=files,
                changed_lines=lines,
            )
        if exit_code not in (None, 0):
            return VerificationResult(
                accepted=False,
                reason=f"test command failed with exit code {exit_code}",
                test_command=self._config.test_command,
                test_exit_code=exit_code,
                changed_files=files,
                changed_lines=lines,
            )
        return VerificationResult(
            accepted=True,
            reason="verification passed",
            test_command=self._config.test_command,
            test_exit_code=exit_code,
            changed_files=files,
            changed_lines=lines,
        )

    def _run_tests(self, repo_dir: Path) -> int | None:
        if not self._config.test_command:
            return None
        process = subprocess.run(
            self._config.test_command,
            cwd=repo_dir,
            shell=True,
            capture_output=True,
            text=True,
            check=False,
        )
        return process.returncode

    @staticmethod
    def _changed_files(repo_dir: Path) -> int:
        process = run_argv(
            ["git", "status", "--porcelain"],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        return len([line for line in process.stdout.splitlines() if line.strip()])

    @staticmethod
    def _changed_lines(repo_dir: Path) -> int:
        process = run_argv(
            ["git", "diff", "--numstat"],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        total = 0
        for line in process.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            adds = 0 if parts[0] == "-" else int(parts[0])
            dels = 0 if parts[1] == "-" else int(parts[1])
            total += adds + dels
        return total
