from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from .gcp_observability import GcpObservabilityConfig, load_observability_config
from .slack_ingress import SlackIngressConfig
from .triage import TriageAction, TriageConfig, TriageRuleSet, build_default_rule_set, parse_triage_rules_json

load_dotenv()

# 30-day month for dedupe lookback defaults (30 * 24 * 60 * 60)
DEDUPE_LOOKBACK_MONTH_SECONDS = 30 * 86400


def _apply_gcp_project_env_default() -> None:
    """ADC warns when GOOGLE_CLOUD_PROJECT is unset; prefer observability default."""
    if os.environ.get("GOOGLE_CLOUD_PROJECT"):
        return
    project = os.getenv("GCP_OBSERVABILITY_DEFAULT_PROJECT", "").strip()
    if project:
        os.environ["GOOGLE_CLOUD_PROJECT"] = project


_apply_gcp_project_env_default()

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_TRIAGE_SKILL = _PROJECT_ROOT / ".cursor" / "skills" / "triage" / "SKILL.md"


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name, default)
    return value.strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name, str(default))
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = _env(name, str(default))
    try:
        return float(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name, "true" if default else "false").lower()
    return raw in {"1", "true", "yes", "on"}


def _parse_routing_map(raw: str) -> dict[str, str]:
    """
    JSON object mapping exception `service` string -> GitLab project id or path_with_namespace.
    Example: {"checkout-api":"hktv/tw/koc/hktv_koc"}
    """
    text = raw.strip()
    if not text:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("ROUTING_MAP must be a JSON object with string keys and string values")
    out: dict[str, str] = {}
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValueError("ROUTING_MAP keys and values must be strings")
        k, v = key.strip(), value.strip()
        if k and v:
            out[k] = v
    return out


def _parse_slack_alert_channel_ids(single: str, csv_raw: str) -> tuple[str, ...]:
    values: list[str] = []
    if single.strip():
        values.append(single.strip())
    for token in csv_raw.split(","):
        channel = token.strip()
        if channel:
            values.append(channel)
    deduped: list[str] = []
    seen: set[str] = set()
    for channel in values:
        if channel not in seen:
            seen.add(channel)
            deduped.append(channel)
    return tuple(deduped)


@dataclass(frozen=True)
class GitLabConfig:
    api_url: str
    private_token: str
    project_ids: tuple[str, ...]
    default_base_branch: str
    metadata_service_key: str
    metadata_project_key: str
    metadata_env_key: str
    mr_target_branch: str
    fallback_comment_project_id: str
    fallback_comment_issue_iid: str
    routing_map: dict[str, str]
    routing_map_case_insensitive: bool


@dataclass(frozen=True)
class DispatcherConfig:
    service_name: str
    slack_bot_token: str
    slack_app_token: str
    slack_ingress: SlackIngressConfig
    dedupe_window_seconds: int
    dedupe_error_group_window_seconds: int
    dedupe_workspace_lookback_seconds: int
    dedupe_handled_lookback_seconds: int
    dedupe_persist_enabled: bool
    dedupe_state_path: Path | None
    max_retry_attempts: int
    slack_webhook_url: str
    slack_default_owner: str
    min_resolution_confidence: float
    workspace_root: Path
    agent_command: str
    cursor_execution_mode: str
    cursor_sdk_runner_command: str
    cursor_sdk_model: str
    cursor_sdk_api_key: str
    agent_timeout_seconds: int
    agent_retry_count: int
    test_command: str
    max_changed_files: int
    max_changed_lines: int
    allow_no_tests: bool
    runbook_url: str
    log_level: str
    triage: TriageConfig
    gitlab: GitLabConfig


def _parse_triage_default_action(raw: str) -> TriageAction:
    value = raw.strip().lower() or "investigate"
    try:
        return TriageAction(value)
    except ValueError:
        return TriageAction.INVESTIGATE


def build_triage_gate(config: DispatcherConfig) -> "TriageGate":
    from .cursor_triage import CursorTriageClient, CursorTriageConfig
    from .triage import TriageGate

    cursor: CursorTriageClient | None = None
    if config.triage.cursor_enabled:
        cursor = CursorTriageClient(
            CursorTriageConfig(
                workspace_root=config.workspace_root,
                agent_command=config.triage.agent_command,
                cursor_execution_mode=config.cursor_execution_mode,
                cursor_sdk_runner_command=config.cursor_sdk_runner_command,
                timeout_seconds=config.triage.agent_timeout_seconds,
                skill_path=config.triage.skill_path,
            )
        )
    return TriageGate(config.triage, cursor=cursor)


def build_slack_notifier(config: DispatcherConfig) -> "SlackNotifier":
    from .slack_notifier import SlackNotifier, SlackNotifierConfig

    return SlackNotifier(
        SlackNotifierConfig(
            webhook_url=config.slack_webhook_url,
            runbook_url=config.runbook_url,
            default_owner=config.slack_default_owner,
            bot_token=config.slack_bot_token,
        )
    )


def load_config() -> DispatcherConfig:
    project_ids = tuple(
        token.strip() for token in _env("GITLAB_PROJECT_IDS", "").split(",") if token.strip()
    )
    routing_map = _parse_routing_map(_env("ROUTING_MAP", ""))
    agent_command = _env("AGENT_COMMAND", "agent -p")
    execution_mode = _env("CURSOR_EXECUTION_MODE", "cli").lower() or "cli"
    if execution_mode not in {"cli", "sdk"}:
        execution_mode = "cli"
    sdk_runner_command = _env("CURSOR_SDK_RUNNER_COMMAND", "node ./cursor-session-runner/dist/runner.js")
    sdk_model = _env("CURSOR_SDK_MODEL", "composer-2")
    sdk_api_key = _env("CURSOR_SDK_API_KEY", "")
    triage_agent_command = _env("TRIAGE_AGENT_COMMAND", "") or agent_command
    triage_skill_raw = _env("TRIAGE_SKILL_PATH", "")
    triage_skill_path = Path(triage_skill_raw) if triage_skill_raw else _DEFAULT_TRIAGE_SKILL
    triage_rules_raw = _env("TRIAGE_RULES_JSON", "")
    try:
        triage_rule_set: TriageRuleSet = (
            parse_triage_rules_json(triage_rules_raw) if triage_rules_raw else build_default_rule_set()
        )
    except (json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"invalid TRIAGE_RULES_JSON: {exc}") from exc
    default_alert_channel = _env("SLACK_GCP_ALERT_CHANNEL_ID", "C088BCBA294")
    alert_channel_ids = _parse_slack_alert_channel_ids(default_alert_channel, _env("SLACK_GCP_ALERT_CHANNEL_IDS", ""))
    slack_ingress = SlackIngressConfig(
        signing_secret=_env("SLACK_SIGNING_SECRET", ""),
        alert_channel_ids=alert_channel_ids,
        require_bot_message=_env_bool("SLACK_REQUIRE_BOT_MESSAGE", True),
        observability=load_observability_config(
            enabled=_env_bool("GCP_OBSERVABILITY_ENABLED", True),
            allowed_projects=_env("GCP_OBSERVABILITY_ALLOWED_PROJECTS", ""),
            default_project=_env("GCP_OBSERVABILITY_DEFAULT_PROJECT", ""),
            time_range_period=_env("GCP_OBSERVABILITY_TIME_RANGE_PERIOD", "PERIOD_6_HOURS"),
            timeout_seconds=_env_int("GCP_OBSERVABILITY_TIMEOUT_SECONDS", 25),
        ),
    )
    return DispatcherConfig(
        service_name=_env("SERVICE_NAME", "gcp-exception-dispatcher"),
        slack_bot_token=_env("SLACK_BOT_TOKEN", ""),
        slack_app_token=_env("SLACK_APP_TOKEN", ""),
        slack_ingress=slack_ingress,
        dedupe_window_seconds=_env_int("DEDUPE_WINDOW_SECONDS", 900),
        dedupe_error_group_window_seconds=_env_int(
            "DEDUPE_ERROR_GROUP_WINDOW_SECONDS", DEDUPE_LOOKBACK_MONTH_SECONDS
        ),
        dedupe_workspace_lookback_seconds=_env_int("DEDUPE_WORKSPACE_LOOKBACK_SECONDS", 0),
        dedupe_handled_lookback_seconds=_env_int("DEDUPE_HANDLED_LOOKBACK_SECONDS", 0),
        dedupe_persist_enabled=_env_bool("DEDUPE_PERSIST_ENABLED", True),
        dedupe_state_path=(
            Path(dedupe_state_raw)
            if (dedupe_state_raw := _env("DEDUPE_STATE_PATH", "").strip())
            else None
        ),
        max_retry_attempts=_env_int("MAX_RETRY_ATTEMPTS", 3),
        slack_webhook_url=_env("SLACK_WEBHOOK_URL", ""),
        slack_default_owner=_env("SLACK_DEFAULT_OWNER", ""),
        min_resolution_confidence=_env_float("MIN_RESOLUTION_CONFIDENCE", 0.7),
        workspace_root=Path(_env("WORKSPACE_ROOT", "/tmp/gcp-exception-dispatcher-workspaces")),
        agent_command=agent_command,
        cursor_execution_mode=execution_mode,
        cursor_sdk_runner_command=sdk_runner_command,
        cursor_sdk_model=sdk_model,
        cursor_sdk_api_key=sdk_api_key,
        agent_timeout_seconds=_env_int("AGENT_TIMEOUT_SECONDS", 1200),
        agent_retry_count=_env_int("AGENT_RETRY_COUNT", 1),
        test_command=_env("DEFAULT_TEST_COMMAND", ""),
        max_changed_files=_env_int("MAX_CHANGED_FILES", 20),
        max_changed_lines=_env_int("MAX_CHANGED_LINES", 500),
        allow_no_tests=_env_bool("ALLOW_NO_TESTS", True),
        runbook_url=_env("RUNBOOK_URL", ""),
        log_level=_env("LOG_LEVEL", "INFO"),
        triage=TriageConfig(
            rule_set=triage_rule_set,
            cursor_enabled=_env_bool("TRIAGE_CURSOR_ENABLED", True),
            agent_command=triage_agent_command,
            agent_timeout_seconds=_env_int("TRIAGE_AGENT_TIMEOUT_SECONDS", 300),
            skill_path=triage_skill_path,
            ambiguous_default=_parse_triage_default_action(_env("TRIAGE_AMBIGUOUS_DEFAULT", "investigate")),
        ),
        gitlab=GitLabConfig(
            api_url=_env("GITLAB_API_URL", "https://gitlab.com/api/v4"),
            private_token=_env("GITLAB_PRIVATE_TOKEN", ""),
            project_ids=project_ids,
            default_base_branch=_env("GITLAB_DEFAULT_BASE_BRANCH", "main"),
            metadata_service_key=_env("GITLAB_METADATA_SERVICE_KEY", "gcp_service"),
            metadata_project_key=_env("GITLAB_METADATA_PROJECT_KEY", "gcp_project"),
            metadata_env_key=_env("GITLAB_METADATA_ENV_KEY", "gcp_env"),
            mr_target_branch=_env("GITLAB_MR_TARGET_BRANCH", ""),
            fallback_comment_project_id=_env("FALLBACK_COMMENT_PROJECT_ID", ""),
            fallback_comment_issue_iid=_env("FALLBACK_COMMENT_ISSUE_IID", ""),
            routing_map=routing_map,
            routing_map_case_insensitive=_env_bool("ROUTING_MAP_CASE_INSENSITIVE", True),
        ),
    )
