"""
Cross-platform subprocess helpers.

On Windows, CreateProcess does not resolve PATHEXT (.cmd, .bat) for bare names like
`agent`; use shutil.which so `agent -p` works when Cursor CLI is on PATH.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path


def resolve_command_argv(command: Sequence[str]) -> list[str]:
    """Resolve argv[0] through PATH (including PATHEXT on Windows)."""
    if not command:
        return list(command)
    parts = list(command)
    resolved = shutil.which(parts[0])
    if resolved:
        parts[0] = resolved
    return parts


def run_argv(
    command: Sequence[str],
    *,
    cwd: Path | str | None = None,
    check: bool = False,
    capture_output: bool = False,
    text: bool = False,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    kwargs: dict = {
        "cwd": cwd,
        "check": check,
        "capture_output": capture_output,
        "text": text,
        "timeout": timeout,
        "env": env,
    }
    if text:
        # Windows defaults to cp1252; agent/git often emit UTF-8.
        kwargs["encoding"] = "utf-8"
        kwargs["errors"] = "replace"
    return subprocess.run(resolve_command_argv(command), **kwargs)
