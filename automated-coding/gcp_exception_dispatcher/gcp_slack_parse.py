"""
Parse Google Cloud Monitoring / Error Reporting Slack alerts.

Patterns aligned with slack-cursor-bridge/src/gcpLogEnrichment.ts.
"""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import unquote

# Slack link: <https://console.cloud.google.com/errors/detail/ID?project=proj|View Error Details>
_SLACK_LINK_RE = re.compile(r"<(https?://[^>|]+?)(?:\|[^>]+)?>", re.IGNORECASE | re.DOTALL)
_ERRORS_DETAIL_RE = re.compile(
    r"console\.cloud\.google\.com/errors/detail/([^?\s&]+)",
    re.IGNORECASE,
)
_NEW_ERROR_RE = re.compile(
    r"\bnew error in\s+(\S+)\s+(\S+)\s+(\S+)",
    re.IGNORECASE,
)
_VIEW_ERROR_DETAILS_RE = re.compile(r"view error details\s*$", re.IGNORECASE)


def decode_slack_html_entities(text: str) -> str:
    return (
        text.replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
    )


def extract_project_ids_from_text(text: str) -> list[str]:
    decoded = decode_slack_html_entities(text)
    ids: list[str] = []
    seen: set[str] = set()
    for match in re.finditer(r"[?&]project=([a-z0-9_-]+)", decoded, re.IGNORECASE):
        project_id = match.group(1).lower()
        if project_id not in seen:
            seen.add(project_id)
            ids.append(project_id)
    return ids


def normalize_error_group_id(group_id: str) -> str:
    """
    Console error-detail URLs may append ``;locations=global;time=P30D``.
    Error Reporting API groupId is the base identifier only.
    """
    gid = group_id.strip()
    if ";" in gid:
        gid = gid.split(";", 1)[0]
    return gid


def extract_error_group_ids_from_text(text: str) -> list[str]:
    decoded = decode_slack_html_entities(unquote(text))
    ids: list[str] = []
    seen: set[str] = set()
    for match in _ERRORS_DETAIL_RE.finditer(decoded):
        group_id = normalize_error_group_id(match.group(1))
        if group_id and group_id not in seen:
            seen.add(group_id)
            ids.append(group_id)
    return ids


def extract_error_detail_urls(text: str) -> list[str]:
    decoded = decode_slack_html_entities(unquote(text))
    urls: list[str] = []
    seen: set[str] = set()
    for match in _SLACK_LINK_RE.finditer(decoded):
        url = re.sub(r"\s+", "", match.group(1))
        if "console.cloud.google.com/errors" in url and url not in seen:
            seen.add(url)
            urls.append(url)
    candidate = decoded.replace("\n", "").replace("\r", "")
    for match in re.finditer(r"https://console\.cloud\.google\.com/errors/[^\s>|]+", candidate, re.IGNORECASE):
        url = re.sub(r"\s+", "", match.group(0).rstrip(">"))
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def is_likely_google_cloud_monitoring_message(text: str) -> bool:
    lowered = text.lower()
    return (
        "google cloud monitoring" in lowered
        or "console.cloud.google.com/errors" in lowered
        or "error-reporting-notification" in lowered
        or bool(_NEW_ERROR_RE.search(text))
    )


def slack_message_ts_to_datetime(ts: str) -> datetime:
    sec_raw, _, frac_raw = ts.partition(".")
    sec = int(sec_raw or "0")
    micro = int((frac_raw + "000000")[:6] or "0")
    return datetime.fromtimestamp(sec + micro / 1_000_000, tz=timezone.utc)


def flatten_slack_message_text(payload: dict[str, Any]) -> str:
    """Combine plain text, attachments, and Block Kit into one searchable string."""
    parts: list[str] = []
    text = payload.get("text") or ""
    if text:
        parts.append(str(text))
    for attachment in payload.get("attachments") or []:
        if isinstance(attachment, dict):
            for key in ("text", "fallback", "pretext"):
                val = attachment.get(key)
                if val:
                    parts.append(str(val))
    for block in payload.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        parts.extend(_flatten_block(block))
    return "\n".join(p for p in parts if p).strip()


def _flatten_block(block: dict[str, Any]) -> list[str]:
    parts: list[str] = []
    block_type = block.get("type", "")
    if block_type in {"section", "context"}:
        text_obj = block.get("text") or {}
        if isinstance(text_obj, dict):
            val = text_obj.get("text")
            if val:
                parts.append(str(val))
        for element in block.get("elements") or []:
            if isinstance(element, dict):
                parts.extend(_flatten_block_element(element))
    elif block_type == "rich_text":
        for element in block.get("elements") or []:
            if isinstance(element, dict):
                parts.extend(_flatten_rich_text_element(element))
    return parts


def _flatten_block_element(element: dict[str, Any]) -> list[str]:
    parts: list[str] = []
    if element.get("type") == "mrkdwn":
        val = element.get("text")
        if val:
            parts.append(str(val))
    elif element.get("type") == "link":
        url = element.get("url")
        text = element.get("text") or url
        if url:
            parts.append(f"<{url}|{text}>")
    return parts


def _flatten_rich_text_element(element: dict[str, Any]) -> list[str]:
    parts: list[str] = []
    for child in element.get("elements") or []:
        if not isinstance(child, dict):
            continue
        if child.get("type") == "link":
            url = child.get("url")
            text = child.get("text") or url
            if url:
                parts.append(f"<{url}|{text}>")
        elif child.get("type") == "text":
            val = child.get("text")
            if val:
                parts.append(str(val))
    return parts


def parse_new_error_line(text: str) -> tuple[str, str, str] | None:
    """Return (gcp_project, service, resource_id) from 'New error in …' line."""
    match = _NEW_ERROR_RE.search(text)
    if not match:
        return None
    return match.group(1), match.group(2), match.group(3)


def extract_exception_message(text: str) -> str:
    """Best-effort message line separate from Monitoring boilerplate."""
    cleaned = decode_slack_html_entities(text)
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        lowered = line.lower()
        if "google cloud monitoring" in lowered:
            continue
        if _NEW_ERROR_RE.search(line):
            after = _NEW_ERROR_RE.sub("", line).strip()
            if after:
                return _strip_view_error_details(after)
            continue
        if "console.cloud.google.com" in lowered:
            continue
        if line.startswith("- ["):
            continue
        return _strip_view_error_details(line)
    return _strip_view_error_details(cleaned.splitlines()[-1] if cleaned else "")


def _strip_view_error_details(line: str) -> str:
    line = _VIEW_ERROR_DETAILS_RE.sub("", line).strip()
    line = re.sub(r"<[^>]+>", "", line).strip()
    return html.unescape(line)


def parse_gcp_monitoring_slack_message(payload: dict[str, Any]) -> dict[str, str]:
    """
    Parse a Slack message dict into normalized fields for ExceptionEvent construction.
    """
    text = flatten_slack_message_text(payload)
    new_error = parse_new_error_line(text)
    project_ids = extract_project_ids_from_text(text)
    group_ids = extract_error_group_ids_from_text(text)
    detail_urls = extract_error_detail_urls(text)

    gcp_project = ""
    service = ""
    resource_id = ""
    if new_error:
        gcp_project, service, resource_id = new_error
    elif project_ids:
        gcp_project = project_ids[0]

    message = extract_exception_message(text)
    ts = str(payload.get("ts") or "")
    thread_ts = str(payload.get("thread_ts") or ts)
    channel = str(payload.get("channel") or "")
    return {
        "text": text,
        "gcp_project": gcp_project,
        "service": service,
        "resource_id": resource_id,
        "message": message,
        "error_group_id": group_ids[0] if group_ids else "",
        "error_detail_url": detail_urls[0] if detail_urls else "",
        "slack_channel": channel,
        "slack_ts": ts,
        "slack_thread_ts": thread_ts,
    }
