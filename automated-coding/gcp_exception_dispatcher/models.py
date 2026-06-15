from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from typing import Any


@dataclass(frozen=True)
class ExceptionEvent:
    run_id: str
    fingerprint: str
    occurred_at: datetime
    service: str
    project_id: str
    environment: str
    severity: str
    message: str
    stacktrace: str
    labels: dict[str, str] = field(default_factory=dict)
    raw_payload: dict[str, Any] = field(default_factory=dict)
    retry_attempt: int = 0
    source_event_id: str = ""

    def to_summary(self) -> str:
        return (
            f"run={self.run_id} fingerprint={self.fingerprint[:12]} "
            f"service={self.service or '-'} project={self.project_id or '-'} env={self.environment or '-'}"
        )


@dataclass(frozen=True)
class RepoResolution:
    project_id: str
    project_path: str
    default_branch: str
    confidence: float
    reason: str
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentRunResult:
    success: bool
    branch_name: str
    workspace_path: str
    changed_files: int
    stdout: str
    stderr: str
    attempts: int
    prompt_path: str
    session_agent_id: str = ""
    session_run_id: str = ""
    repo_prepare_source: str = ""
    repo_prepare_reference: str = ""


@dataclass(frozen=True)
class VerificationResult:
    accepted: bool
    reason: str
    test_command: str
    test_exit_code: int | None
    changed_files: int
    changed_lines: int


def deterministic_run_id(source_event_id: str, fingerprint: str, occurred_at: datetime) -> str:
    seed = f"{source_event_id}|{fingerprint}|{int(occurred_at.timestamp())}"
    digest = sha256(seed.encode("utf-8")).hexdigest()
    return f"run-{digest[:16]}"


def parse_datetime(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    v = value.strip()
    if v.endswith("Z"):
        v = v[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def build_error_group_dedupe_key(project_id: str, error_group_id: str) -> str:
    """Stable dedupe key for GCP Error Reporting group + project."""
    if not error_group_id:
        return ""
    from .gcp_slack_parse import normalize_error_group_id

    group_id = normalize_error_group_id(error_group_id)
    if not group_id:
        return ""
    project = (project_id or "unknown").strip().lower()
    return f"group:{project}:{group_id.lower()}"


def build_fingerprint(service: str, message: str, stacktrace: str, error_group_id: str = "") -> str:
    msg_head = (message or "").splitlines()[0:3]
    stack_head = (stacktrace or "").splitlines()[0:8]
    normalized_msg = "|".join(line.strip() for line in msg_head if line.strip()).lower()
    normalized_stack = "|".join(line.strip() for line in stack_head if line.strip()).lower()
    normalized_group = error_group_id.strip().lower()
    seed = f"{service.strip().lower()}|msg:{normalized_msg}|stack:{normalized_stack}|group:{normalized_group}"
    return sha256(seed.encode("utf-8")).hexdigest()
