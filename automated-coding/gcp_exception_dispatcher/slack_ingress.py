"""
Slack Socket Mode ingress for Google Cloud Monitoring alerts.

Processes bot posts in the configured alert channel (e.g. #C088BCBA294), parses
View Error Details links, enriches via GCP Error Reporting, and builds ExceptionEvent.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from .gcp_observability import GcpObservabilityConfig, enrich_slack_alert
from .gcp_slack_parse import (
    is_likely_google_cloud_monitoring_message,
    parse_gcp_monitoring_slack_message,
    slack_message_ts_to_datetime,
)
from .models import ExceptionEvent, build_fingerprint, deterministic_run_id

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SlackIngressConfig:
    signing_secret: str
    alert_channel_ids: tuple[str, ...]
    require_bot_message: bool
    observability: GcpObservabilityConfig


def should_process_slack_message(event: dict[str, Any], config: SlackIngressConfig) -> bool:
    if event.get("type") != "message":
        return False
    if event.get("subtype") in {"message_changed", "message_deleted", "channel_join", "channel_leave"}:
        return False
    channel = str(event.get("channel") or "")
    if config.alert_channel_ids and channel not in config.alert_channel_ids:
        return False
    if config.require_bot_message and not event.get("bot_id"):
        if config.alert_channel_ids and channel in config.alert_channel_ids:
            logger.debug(
                "slack_message_skipped channel=%s ts=%s reason=no_bot_id "
                "(human post; set SLACK_REQUIRE_BOT_MESSAGE=false for local testing)",
                channel,
                event.get("ts", ""),
            )
        return False
    text = parse_gcp_monitoring_slack_message(event).get("text", "")
    return is_likely_google_cloud_monitoring_message(text)


def parse_slack_event_to_exception(
    event: dict[str, Any],
    config: SlackIngressConfig,
    *,
    ingress_label: str = "slack_gcp_monitoring",
) -> ExceptionEvent:
    parsed = parse_gcp_monitoring_slack_message(event)
    parsed = enrich_slack_alert(config.observability, parsed)

    service = parsed.get("service", "")
    project_id = parsed.get("gcp_project", "")
    message = parsed.get("message", "")
    stacktrace = parsed.get("stacktrace", "")
    resource_id = parsed.get("resource_id", "")
    environment = _infer_environment(project_id)

    labels = {
        "slack_channel": parsed.get("slack_channel", ""),
        "slack_ts": parsed.get("slack_ts", ""),
        "slack_thread_ts": parsed.get("slack_thread_ts", "") or parsed.get("slack_ts", ""),
        "ingress": ingress_label,
    }
    if parsed.get("error_group_id"):
        labels["error_group_id"] = parsed["error_group_id"]
    if parsed.get("error_detail_url"):
        labels["error_detail_url"] = parsed["error_detail_url"]
    if resource_id:
        labels["k8s_pod"] = resource_id
    if parsed.get("error_group_count"):
        labels["error_group_count"] = parsed["error_group_count"]
    if parsed.get("error_group_affected_users"):
        labels["error_group_affected_users"] = parsed["error_group_affected_users"]

    ts = parsed.get("slack_ts") or str(event.get("ts") or "")
    occurred_at = slack_message_ts_to_datetime(ts) if ts else slack_message_ts_to_datetime("0")
    source_event_id = f"slack-{parsed.get('slack_channel', '')}-{ts}"
    fingerprint = build_fingerprint(service, message, stacktrace, parsed.get("error_group_id", ""))
    run_id = deterministic_run_id(source_event_id, fingerprint, occurred_at)

    raw_payload = {
        "slack_event": event,
        "parsed": parsed,
    }

    return ExceptionEvent(
        run_id=run_id,
        fingerprint=fingerprint,
        occurred_at=occurred_at,
        service=service,
        project_id=project_id,
        environment=environment,
        severity="ERROR",
        message=message,
        stacktrace=stacktrace,
        labels=labels,
        raw_payload=raw_payload,
        retry_attempt=0,
        source_event_id=source_event_id,
    )


def _infer_environment(project_id: str) -> str:
    lowered = project_id.lower()
    if "prod" in lowered and "nonprod" not in lowered:
        return "prod"
    if "nonprod" in lowered or "staging" in lowered or "uat" in lowered:
        return "nonprod"
    return ""
