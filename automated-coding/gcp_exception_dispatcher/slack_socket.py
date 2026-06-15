"""
Slack Socket Mode ingress (like slack-cursor-bridge).

Outbound WebSocket to Slack — no public URL, ngrok, or Cloudflare required.
Processes Google Cloud Monitoring bot posts in the configured alert channel.
"""

from __future__ import annotations

import logging
import sys
import threading
from typing import Any

from .config import load_config
from .runtime import RetryableProcessingError, build_runtime
from .slack_ingress import parse_slack_event_to_exception, should_process_slack_message

logger = logging.getLogger(__name__)

_IGNORED_SUBTYPES = frozenset(
    {
        "message_changed",
        "message_deleted",
        "channel_join",
        "channel_leave",
        "channel_topic",
        "channel_purpose",
    }
)


def _normalize_slack_message_event(event: dict[str, Any]) -> dict[str, Any]:
    """Bolt may omit top-level channel on some payloads; ensure parser fields exist."""
    normalized = dict(event)
    if "channel" not in normalized and normalized.get("channel_id"):
        normalized["channel"] = normalized["channel_id"]
    return normalized


def _validate_socket_config() -> None:
    cfg = load_config()
    missing: list[str] = []
    if not cfg.slack_bot_token:
        missing.append("SLACK_BOT_TOKEN")
    if not cfg.slack_app_token:
        missing.append("SLACK_APP_TOKEN")
    if not cfg.slack_ingress.signing_secret:
        missing.append("SLACK_SIGNING_SECRET")
    if missing:
        raise SystemExit(
            "Socket Mode requires: "
            + ", ".join(missing)
            + ". See docs/setup.md#slack-setup"
        )


def run_socket_mode() -> None:
    _validate_socket_config()
    cfg = load_config()
    runtime = build_runtime(cfg)

    try:
        from slack_bolt import App
        from slack_bolt.adapter.socket_mode import SocketModeHandler
    except ImportError as exc:
        raise SystemExit(
            "slack-bolt is required for Socket Mode. Run: pip install -r requirements.txt"
        ) from exc

    bolt = App(
        token=cfg.slack_bot_token,
        signing_secret=cfg.slack_ingress.signing_secret,
    )

    @bolt.event("message")
    def on_message(event: dict[str, Any], ack) -> None:  # type: ignore[no-untyped-def]
        ack()
        subtype = event.get("subtype")
        if subtype in _IGNORED_SUBTYPES:
            return
        normalized = _normalize_slack_message_event(event)
        if not should_process_slack_message(normalized, cfg.slack_ingress):
            return

        try:
            exception_event = parse_slack_event_to_exception(
                normalized,
                cfg.slack_ingress,
                ingress_label="slack_socket_gcp_monitoring",
            )
        except Exception as exc:  # noqa: BLE001
            runtime.logger.error("slack_parse_failure %s", str(exc), exc_info=True)
            return

        def _run() -> None:
            try:
                runtime.ingest_event(exception_event)
            except RetryableProcessingError as exc:
                runtime.logger.warning("retryable_failure %s", str(exc))
            except Exception as exc:  # noqa: BLE001
                runtime.logger.error("processing_failure %s", str(exc), exc_info=True)

        threading.Thread(target=_run, daemon=True).start()

    runtime.logger.info(
        "starting Slack Socket Mode channels=%s (no public URL required)",
        ",".join(cfg.slack_ingress.alert_channel_ids),
    )
    handler = SocketModeHandler(bolt, cfg.slack_app_token)
    handler.start()


def main() -> None:
    run_socket_mode()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
