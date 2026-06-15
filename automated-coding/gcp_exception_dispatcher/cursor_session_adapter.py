from __future__ import annotations

import json
import os
import shlex
from dataclasses import dataclass
from pathlib import Path

from .subprocess_util import run_argv


@dataclass(frozen=True)
class SessionRunnerResult:
    status: str
    stdout: str
    stderr: str
    exit_code: int
    agent_id: str
    run_id: str
    response_text: str
    output_json: dict[str, object]


def run_cursor_session(
    *,
    runner_command: str,
    workspace: Path,
    mode: str,
    run_id: str,
    cwd: Path,
    prompt: str,
    timeout_seconds: int,
) -> SessionRunnerResult:
    workspace.mkdir(parents=True, exist_ok=True)
    input_path = workspace / "session_input.json"
    output_path = workspace / "session_output.json"
    payload = {
        "contract_version": 1,
        "mode": mode,
        "run_id": run_id,
        "cwd": str(cwd),
        "prompt": prompt,
        "timeout_seconds": timeout_seconds,
        "output_path": str(output_path),
    }
    input_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    command_parts = shlex.split(runner_command) + [str(input_path)]
    process = run_argv(
        command_parts,
        cwd=Path.cwd(),
        capture_output=True,
        text=True,
        timeout=timeout_seconds + 30,
        check=False,
        env=os.environ.copy(),
    )
    stdout = process.stdout or ""
    stderr = process.stderr or ""
    response_json: dict[str, object] = {}
    if output_path.is_file():
        try:
            parsed = json.loads(output_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                response_json = parsed
        except json.JSONDecodeError:
            response_json = {}
    status = str(response_json.get("status", "error"))
    response_text = str(response_json.get("assistant_text", ""))
    return SessionRunnerResult(
        status=status,
        stdout=stdout,
        stderr=stderr,
        exit_code=process.returncode,
        agent_id=str(response_json.get("agent_id", "")),
        run_id=str(response_json.get("sdk_run_id", "")),
        response_text=response_text,
        output_json=response_json,
    )
