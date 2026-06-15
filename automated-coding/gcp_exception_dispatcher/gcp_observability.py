"""
GCP Error Reporting enrichment (same data as observability MCP list_group_stats / error groups).

Uses Application Default Credentials (GOOGLE_APPLICATION_CREDENTIALS or gcloud auth).
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

_ERROR_REPORTING_BASE = "https://clouderrorreporting.googleapis.com/v1beta1"


@dataclass(frozen=True)
class ErrorGroupDetails:
    project_id: str
    group_id: str
    count: int
    affected_users: int
    message: str
    stacktrace: str
    service: str
    resource_id: str
    first_seen: str
    last_seen: str
    resolution_status: str
    raw: dict[str, Any]


@dataclass(frozen=True)
class GcpObservabilityConfig:
    enabled: bool
    allowed_projects: frozenset[str]
    default_project: str
    time_range_period: str
    timeout_seconds: int


def load_observability_config(
    *,
    enabled: bool,
    allowed_projects: str,
    default_project: str,
    time_range_period: str,
    timeout_seconds: int,
) -> GcpObservabilityConfig:
    allowed = frozenset(
        token.strip().lower()
        for token in allowed_projects.replace(";", ",").split(",")
        if token.strip()
    )
    period = time_range_period.strip() or "PERIOD_6_HOURS"
    return GcpObservabilityConfig(
        enabled=enabled,
        allowed_projects=allowed,
        default_project=default_project.strip().lower(),
        time_range_period=period,
        timeout_seconds=max(5, timeout_seconds),
    )


def _pick_project_id(candidates: list[str], allowed: frozenset[str], default: str) -> str | None:
    ordered = [c for c in candidates if c]
    if default and default not in ordered:
        ordered.append(default)
    if not ordered:
        return None
    if not allowed:
        return ordered[0]
    for candidate in ordered:
        if candidate.lower() in allowed:
            return candidate
    return None


def _get_access_token() -> str | None:
    try:
        import google.auth  # type: ignore[import-untyped]
        from google.auth.transport.requests import Request  # type: ignore[import-untyped]
    except ImportError as exc:
        logger.warning("GCP observability auth unavailable (%s); enrichment disabled", exc)
        return None
    try:
        credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        credentials.refresh(Request())
        return str(credentials.token)
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to obtain GCP access token: %s", exc)
        return None


def _api_get(path: str, query: dict[str, str], timeout_seconds: int) -> dict[str, Any] | None:
    token = _get_access_token()
    if not token:
        return None
    url = f"{_ERROR_REPORTING_BASE}{path}"
    if query:
        url = f"{url}?{urllib.parse.urlencode(query)}"
    req = urllib.request.Request(url, method="GET")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            body = resp.read().decode("utf-8")
            data = json.loads(body)
            return data if isinstance(data, dict) else None
    except urllib.error.HTTPError as exc:
        logger.warning("GCP Error Reporting API %s: %s", path, exc)
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("GCP Error Reporting API request failed: %s", exc)
        return None


def _representative_to_stack(representative: dict[str, Any]) -> tuple[str, str]:
    message = str(representative.get("message", "")).strip()
    lines: list[str] = []
    context = representative.get("context") or {}
    report = context.get("reportLocation") or {}
    if report:
        fn = report.get("functionName", "")
        file_path = report.get("filePath", "")
        line_number = report.get("lineNumber", "")
        if fn or file_path:
            lines.append(f"at {fn} ({file_path}:{line_number})".strip())
    for frame in context.get("httpRequest", {}).get("stack", []) or []:
        if isinstance(frame, str):
            lines.append(frame)
    stack_frames = []
    for entry in (context.get("cloudFunction") or {},):
        if isinstance(entry, dict) and entry.get("entryPoint"):
            stack_frames.append(f"cloudFunction: {entry.get('entryPoint')}")
    return message, "\n".join(lines)


def fetch_error_group_details(
    config: GcpObservabilityConfig,
    *,
    project_id: str,
    group_id: str,
    fallback_message: str = "",
    fallback_service: str = "",
    fallback_resource: str = "",
) -> ErrorGroupDetails | None:
    """
    Fetch error group stats (observability list_group_stats equivalent for one group).
    """
    if not config.enabled or not project_id or not group_id:
        return None
    if config.allowed_projects and project_id.lower() not in config.allowed_projects:
        logger.info("project %s not in GCP_OBSERVABILITY_ALLOWED_PROJECTS", project_id)
        return None

    from .gcp_slack_parse import normalize_error_group_id

    group_id = normalize_error_group_id(group_id)
    group_path = urllib.parse.quote(group_id, safe="")
    stats = _api_get(
        f"/projects/{project_id}/groupStats",
        {
            "groupId": group_id,
            "timeRange.period": config.time_range_period,
            "order": "LAST_SEEN_DESC",
            "pageSize": "1",
        },
        config.timeout_seconds,
    )
    group_stats: dict[str, Any] | None = None
    if stats and isinstance(stats.get("errorGroupStats"), list) and stats["errorGroupStats"]:
        group_stats = stats["errorGroupStats"][0]

    group_meta = _api_get(
        f"/projects/{project_id}/groups/{group_path}",
        {},
        config.timeout_seconds,
    )

    representative: dict[str, Any] = {}
    count = 0
    affected_users = 0
    first_seen = ""
    last_seen = ""
    if group_stats:
        count = int(group_stats.get("count", 0) or 0)
        affected_users = int(group_stats.get("affectedUsers", 0) or 0)
        time_range = group_stats.get("timedCounts") or []
        if time_range and isinstance(time_range[0], dict):
            first_seen = str(time_range[0].get("startTime", ""))
            last_seen = str(time_range[-1].get("endTime", ""))
        rep = group_stats.get("representative")
        if isinstance(rep, dict):
            representative = rep

    message, stacktrace = _representative_to_stack(representative)
    if not message:
        message = fallback_message
    if not stacktrace and fallback_message and fallback_message != message:
        stacktrace = fallback_message

    resolution = ""
    if group_meta:
        resolution = str(group_meta.get("resolutionStatus", ""))

    service = fallback_service
    resource_id = fallback_resource
    service_context = representative.get("serviceContext") or {}
    if isinstance(service_context, dict):
        service = str(service_context.get("service", "") or service)
        version = str(service_context.get("version", "") or "")
        if version and not resource_id:
            resource_id = version

    return ErrorGroupDetails(
        project_id=project_id,
        group_id=group_id,
        count=count,
        affected_users=affected_users,
        message=message,
        stacktrace=stacktrace,
        service=service,
        resource_id=resource_id,
        first_seen=first_seen,
        last_seen=last_seen,
        resolution_status=resolution,
        raw={"groupStats": group_stats or {}, "group": group_meta or {}},
    )


def enrich_slack_alert(
    config: GcpObservabilityConfig,
    parsed: dict[str, str],
) -> dict[str, str]:
    """
    Merge observability error-group details into parsed Slack fields.
    """
    if not config.enabled:
        return parsed

    candidates = [
        parsed.get("gcp_project", ""),
        *extract_project_ids_from_parsed(parsed),
    ]
    project_id = _pick_project_id(
        [c for c in candidates if c],
        config.allowed_projects,
        config.default_project,
    )
    group_id = parsed.get("error_group_id", "")
    if not project_id:
        logger.info("observability skip: no GCP project id in Slack alert")
        return parsed
    if not group_id:
        logger.info("observability skip: no error group id in View Error Details URL")
        return parsed

    details = fetch_error_group_details(
        config,
        project_id=project_id,
        group_id=group_id,
        fallback_message=parsed.get("message", ""),
        fallback_service=parsed.get("service", ""),
        fallback_resource=parsed.get("resource_id", ""),
    )
    if not details:
        return parsed

    out = dict(parsed)
    out["gcp_project"] = details.project_id
    if details.service:
        out["service"] = details.service
    if details.resource_id:
        out["resource_id"] = details.resource_id
    if details.message:
        out["message"] = details.message
    out["stacktrace"] = details.stacktrace
    out["error_group_count"] = str(details.count)
    out["error_group_affected_users"] = str(details.affected_users)
    out["error_group_last_seen"] = details.last_seen
    out["error_group_resolution"] = details.resolution_status
    return out


def extract_project_ids_from_parsed(parsed: dict[str, str]) -> list[str]:
    from .gcp_slack_parse import extract_project_ids_from_text

    return extract_project_ids_from_text(parsed.get("text", ""))
