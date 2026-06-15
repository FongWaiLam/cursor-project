from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from .models import ExceptionEvent, RepoResolution
from .triage import TriageResult


@dataclass(frozen=True)
class SlackNotifierConfig:
    webhook_url: str
    runbook_url: str
    default_owner: str
    bot_token: str


class SlackNotifier:
    def __init__(self, config: SlackNotifierConfig) -> None:
        self._config = config

    def notify(
        self,
        event: ExceptionEvent,
        triage: TriageResult,
        resolution: RepoResolution | None = None,
    ) -> bool:
        repo = resolution.project_path if resolution else "-"
        runbook = self._config.runbook_url or "-"
        owner = event.labels.get("owner") or event.labels.get("team") or self._config.default_owner or "-"
        text = (
            f"[{event.severity}] {event.service or 'unknown-service'} — {triage.action.value}\n"
            f"Category: {triage.category} | Source: {triage.source} | Confidence: {triage.confidence:.2f}\n"
            f"Reason: {triage.reason}\n"
            f"Run: {event.run_id} | Fingerprint: {event.fingerprint[:12]}\n"
            f"Project: {event.project_id or '-'} | Env: {event.environment or '-'} | Repo: {repo}\n"
            f"Message: {(event.message or '-')[:500]}\n"
            f"Owner: {owner} | Runbook: {runbook}"
        )
        payload = {
            "text": text,
            "blocks": [
                {
                    "type": "section",
                    "text": {"type": "mrkdwn", "text": f"*{event.severity}* `{event.service or 'unknown'}` → `{triage.action.value}`"},
                },
                {
                    "type": "section",
                    "fields": [
                        {"type": "mrkdwn", "text": f"*Category*\n{triage.category}"},
                        {"type": "mrkdwn", "text": f"*Confidence*\n{triage.confidence:.2f}"},
                        {"type": "mrkdwn", "text": f"*Run ID*\n`{event.run_id}`"},
                        {"type": "mrkdwn", "text": f"*Fingerprint*\n`{event.fingerprint[:12]}`"},
                    ],
                },
                {"type": "section", "text": {"type": "mrkdwn", "text": f"*Reason*\n{triage.reason}"}},
                {"type": "section", "text": {"type": "mrkdwn", "text": f"*Message*\n```{(event.message or '-')[:1500]}```"}},
                {
                    "type": "context",
                    "elements": [
                        {"type": "mrkdwn", "text": f"env: `{event.environment or '-'}` | gcp: `{event.project_id or '-'}` | repo: `{repo}`"},
                        {"type": "mrkdwn", "text": f"owner: `{owner}` | runbook: {runbook}"},
                    ],
                },
            ],
        }
        return self._post(payload, event)

    def notify_status(
        self,
        event: ExceptionEvent,
        *,
        status: str,
        summary: str,
        next_move: str,
        potential_fix: str = "",
        details: str = "",
        resolution: RepoResolution | None = None,
    ) -> bool:
        repo = resolution.project_path if resolution else "-"
        runbook = self._config.runbook_url or "-"
        text_lines = [f"[{event.severity}] {event.service or 'unknown-service'} — {status}", f"Summary: {summary}"]
        if potential_fix:
            text_lines.append(f"Potential fix: {potential_fix}")
        if details:
            text_lines.append(f"Details: {details}")
        text_lines.append(f"Next move: {next_move}")
        text_lines.append(f"Run: {event.run_id} | Fingerprint: {event.fingerprint[:12]}")
        text_lines.append(f"Project: {event.project_id or '-'} | Env: {event.environment or '-'} | Repo: {repo}")
        text_lines.append(f"Message: {(event.message or '-')[:500]}")
        payload: dict[str, object] = {
            "text": "\n".join(text_lines),
            "blocks": [
                {
                    "type": "section",
                    "text": {"type": "mrkdwn", "text": f"*{event.severity}* `{event.service or 'unknown'}` → `{status}`"},
                },
                {"type": "section", "text": {"type": "mrkdwn", "text": f"*Summary*\n{summary}"}},
            ],
        }
        blocks = payload["blocks"]
        assert isinstance(blocks, list)
        if potential_fix:
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"*Potential fix*\n{potential_fix}"}})
        if details:
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"*Details*\n{details}"}})
        blocks.extend(
            [
                {"type": "section", "text": {"type": "mrkdwn", "text": f"*Next move*\n{next_move}"}},
                {"type": "section", "text": {"type": "mrkdwn", "text": f"*Message*\n```{(event.message or '-')[:1500]}```"}},
                {
                    "type": "context",
                    "elements": [
                        {"type": "mrkdwn", "text": f"run: `{event.run_id}` | fp: `{event.fingerprint[:12]}`"},
                        {"type": "mrkdwn", "text": f"env: `{event.environment or '-'}` | gcp: `{event.project_id or '-'}` | repo: `{repo}`"},
                        {"type": "mrkdwn", "text": f"runbook: {runbook}"},
                    ],
                },
            ]
        )
        return self._post(payload, event)

    def _post(self, payload: dict[str, object], event: ExceptionEvent) -> bool:
        channel = event.labels.get("slack_channel", "").strip()
        thread_ts = (event.labels.get("slack_thread_ts") or event.labels.get("slack_ts") or "").strip()
        if self._config.bot_token and channel:
            api_payload = dict(payload)
            api_payload["channel"] = channel
            if thread_ts:
                api_payload["thread_ts"] = thread_ts
            body = json.dumps(api_payload).encode("utf-8")
            req = urllib.request.Request(
                "https://slack.com/api/chat.postMessage",
                method="POST",
                data=body,
                headers={
                    "Content-Type": "application/json; charset=utf-8",
                    "Authorization": f"Bearer {self._config.bot_token}",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=10) as response:
                    parsed = json.loads(response.read().decode("utf-8"))
                if bool(parsed.get("ok")):
                    return True
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
                pass

        if not self._config.webhook_url:
            return False
        webhook_payload = dict(payload)
        if thread_ts:
            webhook_payload["thread_ts"] = thread_ts
        body = json.dumps(webhook_payload).encode("utf-8")
        req = urllib.request.Request(
            self._config.webhook_url,
            method="POST",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10):
            return True
