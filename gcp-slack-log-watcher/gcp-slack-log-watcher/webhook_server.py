#!/usr/bin/env python3
"""Slack Events webhook server for GCP Monitoring alert log lookup."""

from __future__ import annotations

import json
import os
import threading
from datetime import timedelta

from dotenv import load_dotenv
from flask import Flask, jsonify, make_response, request
from slack_sdk import WebClient
from slack_sdk.signature import SignatureVerifier

from watcher import CloudLogFinder, GoogleMonitoringDetector, _slack_ts_to_datetime


load_dotenv()

SLACK_BOT_TOKEN = os.getenv("SLACK_BOT_TOKEN", "").strip()
SLACK_SIGNING_SECRET = os.getenv("SLACK_SIGNING_SECRET", "").strip()
SLACK_CHANNEL_NAME = os.getenv("SLACK_CHANNEL_NAME", "#it_koc_gcperr_nonprod").strip()
SLACK_CHANNEL_ID = (os.getenv("SLACK_CHANNEL_ID") or "").strip() or None
GCP_PROJECT_ID = os.getenv("GCP_PROJECT_ID", "").strip()
LOOKBACK_MINUTES = int(os.getenv("LOOKBACK_MINUTES", "15"))
MAX_LOG_ENTRIES = int(os.getenv("MAX_LOG_ENTRIES", "5"))
PORT = int(os.getenv("PORT", "3000"))
THREAD_REPLY_MAX_ENTRIES = int(os.getenv("THREAD_REPLY_MAX_ENTRIES", "3"))
THREAD_REPLY_MAX_PAYLOAD_CHARS = int(os.getenv("THREAD_REPLY_MAX_PAYLOAD_CHARS", "220"))
REPLY_WHEN_NO_LOGS = os.getenv("REPLY_WHEN_NO_LOGS", "true").lower() == "true"

if not SLACK_BOT_TOKEN:
    raise RuntimeError("Missing env var: SLACK_BOT_TOKEN")
if not SLACK_SIGNING_SECRET:
    raise RuntimeError("Missing env var: SLACK_SIGNING_SECRET")
if not GCP_PROJECT_ID:
    raise RuntimeError("Missing env var: GCP_PROJECT_ID")

app = Flask(__name__)
slack_client = WebClient(token=SLACK_BOT_TOKEN)
signature_verifier = SignatureVerifier(signing_secret=SLACK_SIGNING_SECRET)
detector = GoogleMonitoringDetector()
log_finder = CloudLogFinder(default_project_id=GCP_PROJECT_ID, max_entries=MAX_LOG_ENTRIES)

processed_event_ids: set[str] = set()
processed_lock = threading.Lock()


def resolve_channel_id() -> str:
    if SLACK_CHANNEL_ID:
        return SLACK_CHANNEL_ID

    name = SLACK_CHANNEL_NAME.removeprefix("#")
    cursor = None
    while True:
        resp = slack_client.conversations_list(
            types="public_channel,private_channel",
            exclude_archived=True,
            limit=1000,
            cursor=cursor,
        )
        for channel in resp.get("channels", []):
            if channel.get("name") == name:
                return channel["id"]
        cursor = (resp.get("response_metadata") or {}).get("next_cursor")
        if not cursor:
            break
    raise RuntimeError(f"Cannot resolve channel ID for {SLACK_CHANNEL_NAME}")


TARGET_CHANNEL_ID = resolve_channel_id()


def fetch_message(channel_id: str, ts: str) -> dict | None:
    resp = slack_client.conversations_history(
        channel=channel_id,
        oldest=ts,
        latest=ts,
        inclusive=True,
        limit=1,
    )
    messages = resp.get("messages", [])
    return messages[0] if messages else None


def process_message_event(event: dict) -> None:
    channel_id = event.get("channel")
    ts = event.get("ts")
    if not channel_id or not ts or channel_id != TARGET_CHANNEL_ID:
        return
    if event.get("subtype") == "bot_message":
        return

    message = fetch_message(channel_id, ts)
    if not message:
        return

    if not detector.is_monitoring_alert(message):
        return

    text = detector._collect_text(message)
    event_time = _slack_ts_to_datetime(ts)
    start_at = event_time - timedelta(minutes=LOOKBACK_MINUTES)
    end_at = event_time + timedelta(minutes=LOOKBACK_MINUTES)
    project_id = detector.extract_project_id(message) or GCP_PROJECT_ID
    query_filter = log_finder.build_filter(text, start_at, end_at)
    logs = log_finder.search(project_id=project_id, query_filter=query_filter)
    console_url = log_finder.build_console_url(project_id=project_id, query_filter=query_filter)

    print("\n=== GCP Monitoring alert (webhook trigger) ===")
    print(f"Channel: {channel_id}")
    print(f"Timestamp: {event_time.isoformat()}")
    print(f"Project: {project_id}")
    print(f"Console URL: {console_url}")
    print(f"Matched logs: {len(logs)}")

    post_thread_reply(
        channel_id=channel_id,
        thread_ts=ts,
        project_id=project_id,
        console_url=console_url,
        logs=logs,
    )


def post_thread_reply(
    channel_id: str,
    thread_ts: str,
    project_id: str,
    console_url: str,
    logs: list,
) -> None:
    lines = [
        ":mag: Checked Cloud Logging for this alert.",
        f"*Project:* `{project_id}`",
        f"*Console:* {console_url}",
    ]

    if not logs:
        if not REPLY_WHEN_NO_LOGS:
            return
        lines.append("*Result:* No matching logs in current time window.")
    else:
        lines.append(f"*Result:* Found {len(logs)} matching log(s).")
        lines.append("*Top entries:*")
        for entry in logs[:THREAD_REPLY_MAX_ENTRIES]:
            payload = compact_payload(entry.payload, THREAD_REPLY_MAX_PAYLOAD_CHARS)
            lines.append(
                f"- `{entry.timestamp}` `{entry.log_name.rsplit('/', maxsplit=1)[-1]}`"
            )
            if payload:
                lines.append(f"  ```{payload}```")

    text = "\n".join(lines)
    slack_client.chat_postMessage(
        channel=channel_id,
        thread_ts=thread_ts,
        text=text[:3900],
        mrkdwn=True,
    )


def compact_payload(payload: object, limit: int) -> str:
    if payload is None:
        return ""
    if isinstance(payload, dict):
        raw = json.dumps(payload, ensure_ascii=True)
    else:
        raw = str(payload).replace("\n", " ")
    if len(raw) > limit:
        return f"{raw[:limit]}..."
    return raw


@app.get("/health")
def health() -> tuple[dict, int]:
    return {"ok": True, "channel_id": TARGET_CHANNEL_ID}, 200


@app.post("/slack/events")
def slack_events():
    if not signature_verifier.is_valid_request(request.get_data(), request.headers):
        return make_response("Invalid request signature", 401)

    payload = request.get_json(silent=True) or {}
    if payload.get("type") == "url_verification":
        return jsonify({"challenge": payload.get("challenge")})

    event_id = payload.get("event_id")
    if event_id:
        with processed_lock:
            if event_id in processed_event_ids:
                return make_response("", 200)
            processed_event_ids.add(event_id)
            # Keep memory bounded for long-running process.
            if len(processed_event_ids) > 5000:
                processed_event_ids.clear()

    event = payload.get("event", {})
    if event.get("type") == "message":
        threading.Thread(target=process_message_event, args=(event,), daemon=True).start()

    return make_response("", 200)


if __name__ == "__main__":
    print(f"Slack webhook server listening on 0.0.0.0:{PORT}")
    print(f"Target channel: {SLACK_CHANNEL_NAME} ({TARGET_CHANNEL_ID})")
    app.run(host="0.0.0.0", port=PORT)
