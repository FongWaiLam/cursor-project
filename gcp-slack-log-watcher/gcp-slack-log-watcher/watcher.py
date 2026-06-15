#!/usr/bin/env python3
"""Watch a Slack channel for Google Cloud Monitoring alerts and find related logs."""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from dotenv import load_dotenv
from google.cloud import logging_v2
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError


@dataclass
class Config:
    slack_bot_token: str
    slack_channel_name: str
    slack_channel_id: str | None
    default_gcp_project_id: str
    poll_interval_seconds: int
    lookback_minutes: int
    max_log_entries: int
    open_console_url: bool
    checkpoint_file: Path


class GoogleMonitoringDetector:
    """Best-effort detection for GCP Monitoring alert messages in Slack."""

    GCP_MONITORING_HINTS = (
        "google cloud monitoring",
        "google monitoring",
        "policy",
        "incident",
        "condition",
        "metric threshold",
        "documentation",
    )

    PROJECT_PATTERN = re.compile(r"projects/([a-z][-a-z0-9]{4,28}[a-z0-9])")

    @classmethod
    def is_monitoring_alert(cls, message: dict) -> bool:
        text = cls._collect_text(message).lower()
        if not text:
            return False

        score = sum(1 for hint in cls.GCP_MONITORING_HINTS if hint in text)
        has_incident_wording = "incident" in text and "policy" in text
        has_project_ref = bool(cls.PROJECT_PATTERN.search(text))

        bot_profile_name = (
            ((message.get("bot_profile") or {}).get("name") or "").lower()
        )
        from_monitoring_bot = "google cloud monitoring" in bot_profile_name

        return from_monitoring_bot or has_incident_wording or (score >= 3 and has_project_ref)

    @classmethod
    def extract_project_id(cls, message: dict) -> str | None:
        text = cls._collect_text(message)
        match = cls.PROJECT_PATTERN.search(text)
        if match:
            return match.group(1)
        return None

    @staticmethod
    def _collect_text(message: dict) -> str:
        chunks = [message.get("text", "")]
        for block in message.get("blocks", []):
            text = block.get("text", {}).get("text")
            if text:
                chunks.append(text)
            for element in block.get("elements", []):
                sub_text = element.get("text", "")
                if sub_text:
                    chunks.append(sub_text)
        return "\n".join(chunks)


class CloudLogFinder:
    def __init__(self, default_project_id: str, max_entries: int) -> None:
        self.default_project_id = default_project_id
        self.max_entries = max_entries

    def build_filter(self, text: str, start_at: datetime, end_at: datetime) -> str:
        keywords = self._extract_keywords(text)
        quoted_keywords = " OR ".join(
            f'textPayload:"{kw}" OR jsonPayload.message:"{kw}"' for kw in keywords
        )
        time_filter = (
            f'timestamp >= "{start_at.isoformat()}" AND '
            f'timestamp <= "{end_at.isoformat()}"'
        )
        if quoted_keywords:
            return f"{time_filter} AND ({quoted_keywords})"
        return time_filter

    def search(self, project_id: str, query_filter: str) -> list[logging_v2.entries.LogEntry]:
        client = logging_v2.Client(project=project_id)
        entries = client.list_entries(
            resource_names=[f"projects/{project_id}"],
            filter_=query_filter,
            order_by=logging_v2.DESCENDING,
            page_size=self.max_entries,
        )
        return list(entries)

    def build_console_url(self, project_id: str, query_filter: str) -> str:
        encoded_filter = urllib.parse.quote(query_filter, safe="")
        return (
            "https://console.cloud.google.com/logs/query;"
            f"query={encoded_filter}?project={project_id}"
        )

    @staticmethod
    def _extract_keywords(text: str) -> list[str]:
        words = re.findall(r"[A-Za-z0-9_.:/-]{4,}", text)
        blacklist = {
            "google",
            "cloud",
            "monitoring",
            "policy",
            "incident",
            "condition",
            "documentation",
            "alert",
            "open",
            "details",
            "https",
            "http",
        }
        seen = set()
        keywords: list[str] = []
        for word in words:
            token = word.strip().lower()
            if token in blacklist or token.startswith("http"):
                continue
            if token not in seen:
                seen.add(token)
                keywords.append(word[:100])
            if len(keywords) >= 8:
                break
        return keywords


class SlackWatcher:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.client = WebClient(token=config.slack_bot_token)
        self.channel_id = config.slack_channel_id
        self.detector = GoogleMonitoringDetector()
        self.log_finder = CloudLogFinder(
            default_project_id=config.default_gcp_project_id,
            max_entries=config.max_log_entries,
        )
        self.last_seen_ts = self._load_last_seen_ts()

    def run_forever(self) -> None:
        self.channel_id = self.channel_id or self._resolve_channel_id(self.config.slack_channel_name)
        print(f"Watching channel {self.config.slack_channel_name} ({self.channel_id})")
        print("Waiting for Google Cloud Monitoring alerts...")

        while True:
            try:
                self._scan_once()
            except SlackApiError as error:
                print(f"[Slack error] {error.response.get('error')}", file=sys.stderr)
            except Exception as error:  # pylint: disable=broad-except
                print(f"[Unexpected error] {error}", file=sys.stderr)

            time.sleep(self.config.poll_interval_seconds)

    def _scan_once(self) -> None:
        history = self.client.conversations_history(
            channel=self.channel_id,
            oldest=self.last_seen_ts,
            inclusive=False,
            limit=100,
        )
        messages = history.get("messages", [])
        if not messages:
            return

        for message in sorted(messages, key=lambda m: float(m.get("ts", 0.0))):
            ts = message.get("ts")
            if not ts:
                continue
            self.last_seen_ts = ts
            self._save_last_seen_ts(ts)

            if not self.detector.is_monitoring_alert(message):
                continue

            self._process_alert_message(message)

    def _process_alert_message(self, message: dict) -> None:
        alert_text = self.detector._collect_text(message)
        event_time = _slack_ts_to_datetime(message["ts"])
        start_at = event_time - timedelta(minutes=self.config.lookback_minutes)
        end_at = event_time + timedelta(minutes=self.config.lookback_minutes)

        project_id = self.detector.extract_project_id(message) or self.config.default_gcp_project_id
        query_filter = self.log_finder.build_filter(alert_text, start_at, end_at)

        print("\n=== GCP Monitoring alert detected ===")
        print(f"At: {event_time.isoformat()}")
        print(f"Project: {project_id}")
        print(f"Filter: {query_filter}")

        logs = self.log_finder.search(project_id=project_id, query_filter=query_filter)
        console_url = self.log_finder.build_console_url(project_id=project_id, query_filter=query_filter)
        print(f"Console URL: {console_url}")

        if self.config.open_console_url:
            webbrowser.open(console_url, new=2)

        if not logs:
            print("No matching logs found in the current time window.")
            return

        print(f"Top {len(logs)} matching log entries:")
        for entry in logs[: self.config.max_log_entries]:
            payload = _payload_to_single_line(entry.payload)
            print(f"- {entry.timestamp} | {entry.log_name}")
            if payload:
                print(f"  {payload[:300]}")

    def _resolve_channel_id(self, channel_name: str) -> str:
        normalized = channel_name.removeprefix("#")
        cursor = None
        while True:
            response = self.client.conversations_list(
                types="public_channel,private_channel",
                exclude_archived=True,
                limit=1000,
                cursor=cursor,
            )
            for channel in response.get("channels", []):
                if channel.get("name") == normalized:
                    return channel["id"]

            cursor = (response.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                break

        raise RuntimeError(f"Cannot find Slack channel: {channel_name}")

    def _load_last_seen_ts(self) -> str:
        if not self.config.checkpoint_file.exists():
            return "0"
        try:
            state = json.loads(self.config.checkpoint_file.read_text(encoding="utf-8"))
            ts = state.get("last_seen_ts", "0")
            return str(ts)
        except json.JSONDecodeError:
            return "0"

    def _save_last_seen_ts(self, ts: str) -> None:
        self.config.checkpoint_file.write_text(
            json.dumps({"last_seen_ts": ts}, indent=2),
            encoding="utf-8",
        )


def _slack_ts_to_datetime(ts: str) -> datetime:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc)


def _payload_to_single_line(payload: object) -> str:
    if payload is None:
        return ""
    if isinstance(payload, dict):
        return json.dumps(payload, ensure_ascii=True)
    if isinstance(payload, Iterable) and not isinstance(payload, (str, bytes, bytearray)):
        return json.dumps(list(payload), ensure_ascii=True)
    return str(payload).replace("\n", " ")


def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required env var: {name}")
    return value


def load_config() -> Config:
    load_dotenv()
    return Config(
        slack_bot_token=_required_env("SLACK_BOT_TOKEN"),
        slack_channel_name=os.getenv("SLACK_CHANNEL_NAME", "#it_koc_gcperr_nonprod"),
        slack_channel_id=os.getenv("SLACK_CHANNEL_ID") or None,
        default_gcp_project_id=_required_env("GCP_PROJECT_ID"),
        poll_interval_seconds=int(os.getenv("POLL_INTERVAL_SECONDS", "10")),
        lookback_minutes=int(os.getenv("LOOKBACK_MINUTES", "15")),
        max_log_entries=int(os.getenv("MAX_LOG_ENTRIES", "5")),
        open_console_url=os.getenv("OPEN_CONSOLE_URL", "false").lower() == "true",
        checkpoint_file=Path(os.getenv("CHECKPOINT_FILE", ".watcher_state.json")),
    )


def main() -> None:
    config = load_config()
    watcher = SlackWatcher(config)
    watcher.run_forever()


if __name__ == "__main__":
    main()
