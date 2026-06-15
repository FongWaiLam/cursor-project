from __future__ import annotations

import unittest

from gcp_exception_dispatcher.gcp_observability import GcpObservabilityConfig, load_observability_config
from gcp_exception_dispatcher.gcp_slack_parse import (
    extract_error_detail_urls,
    extract_error_group_ids_from_text,
    extract_project_ids_from_text,
    flatten_slack_message_text,
    is_likely_google_cloud_monitoring_message,
    normalize_error_group_id,
    parse_gcp_monitoring_slack_message,
    parse_new_error_line,
)
from gcp_exception_dispatcher.slack_ingress import (
    SlackIngressConfig,
    parse_slack_event_to_exception,
    should_process_slack_message,
)


class GcpSlackParseTests(unittest.TestCase):
    def test_extract_project_from_error_detail_url(self) -> None:
        text = (
            "https://console.cloud.google.com/errors/detail/ABC123"
            "?project=hktvmall-koc-nonprod&amp;time=1"
        )
        self.assertEqual(extract_project_ids_from_text(text), ["hktvmall-koc-nonprod"])

    def test_extract_error_group_id(self) -> None:
        text = "https://console.cloud.google.com/errors/detail/CJKxYjE2Mjc1MQ?project=prod"
        self.assertEqual(extract_error_group_ids_from_text(text), ["CJKxYjE2Mjc1MQ"])

    def test_normalize_error_group_id_strips_console_suffix(self) -> None:
        raw = "CNSk35224IL3Ow;locations=global;time=P30D"
        self.assertEqual(normalize_error_group_id(raw), "CNSk35224IL3Ow")
        url = (
            "https://console.cloud.google.com/errors/detail/"
            "CNSk35224IL3Ow;locations=global;time=P30D?project=hktvmall-koc-nonprod"
        )
        self.assertEqual(extract_error_group_ids_from_text(url), ["CNSk35224IL3Ow"])

    def test_parse_new_error_line(self) -> None:
        line = (
            "New error in hktvmall-koc-nonprod hktv-koc-backend-mongo "
            "hktv-koc-backend-mongo-deployment-7b4f9c978b-4sfdn"
        )
        parsed = parse_new_error_line(line)
        self.assertEqual(
            parsed,
            (
                "hktvmall-koc-nonprod",
                "hktv-koc-backend-mongo",
                "hktv-koc-backend-mongo-deployment-7b4f9c978b-4sfdn",
            ),
        )

    def test_parse_example_monitoring_message(self) -> None:
        event = {
            "type": "message",
            "channel": "C088BCBA294",
            "bot_id": "B123",
            "ts": "1747040000.123456",
            "text": (
                "New error in hktvmall-koc-nonprod hktv-koc-backend-mongo "
                "hktv-koc-backend-mongo-deployment-7b4f9c978b-4sfdn\n"
                "User H9372005ABC does not exist"
                "<https://console.cloud.google.com/errors/detail/GRP1"
                "?project=hktvmall-koc-nonprod|View Error Details>"
            ),
        }
        parsed = parse_gcp_monitoring_slack_message(event)
        self.assertEqual(parsed["gcp_project"], "hktvmall-koc-nonprod")
        self.assertEqual(parsed["service"], "hktv-koc-backend-mongo")
        self.assertEqual(parsed["error_group_id"], "GRP1")
        self.assertEqual(parsed["slack_thread_ts"], "1747040000.123456")
        self.assertIn("H9372005ABC", parsed["message"])
        self.assertNotIn("View Error Details", parsed["message"])

    def test_parse_uses_existing_thread_ts(self) -> None:
        event = {
            "type": "message",
            "channel": "C088BCBA294",
            "bot_id": "B123",
            "ts": "1747040000.123456",
            "thread_ts": "1747039999.999999",
            "text": "New error in proj svc pod\nboom",
        }
        parsed = parse_gcp_monitoring_slack_message(event)
        self.assertEqual(parsed["slack_thread_ts"], "1747039999.999999")

    def test_flatten_blocks_with_link(self) -> None:
        event = {
            "blocks": [
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": (
                            "New error in proj svc pod\n"
                            "<https://console.cloud.google.com/errors/detail/G1?project=proj|View Error Details>"
                        ),
                    },
                }
            ]
        }
        text = flatten_slack_message_text(event)
        self.assertIn("console.cloud.google.com/errors/detail/G1", text)
        self.assertTrue(is_likely_google_cloud_monitoring_message(text))

    def test_extract_error_detail_urls_handles_multiline_link(self) -> None:
        text = (
            "View Error Details "
            "<https://console.cloud.google.com/errors/detail/CP3Hvs6rip_xzgE\n"
            ";locations=global;time=P30D?project=hktvmall-koc-nonprod|View Error Details>"
        )
        urls = extract_error_detail_urls(text)
        self.assertEqual(
            urls,
            [
                "https://console.cloud.google.com/errors/detail/CP3Hvs6rip_xzgE;locations=global;time=P30D?project=hktvmall-koc-nonprod"
            ],
        )


class SlackIngressTests(unittest.TestCase):
    def _config(self) -> SlackIngressConfig:
        return SlackIngressConfig(
            signing_secret="secret",
            alert_channel_ids=("C088BCBA294",),
            require_bot_message=True,
            observability=load_observability_config(
                enabled=False,
                allowed_projects="",
                default_project="",
                time_range_period="PERIOD_6_HOURS",
                timeout_seconds=25,
            ),
        )

    def test_should_process_gcp_bot_message_in_alert_channel(self) -> None:
        event = {
            "type": "message",
            "channel": "C088BCBA294",
            "bot_id": "B1",
            "text": "Google Cloud Monitoring\nNew error in proj svc pod\nfail",
        }
        self.assertTrue(should_process_slack_message(event, self._config()))

    def test_skips_other_channels(self) -> None:
        event = {
            "type": "message",
            "channel": "COTHER",
            "bot_id": "B1",
            "text": "New error in proj svc pod",
        }
        self.assertFalse(should_process_slack_message(event, self._config()))

    def test_accepts_message_in_secondary_configured_channel(self) -> None:
        cfg = SlackIngressConfig(
            signing_secret="secret",
            alert_channel_ids=("C088BCBA294", "C0B0FKMGU56"),
            require_bot_message=True,
            observability=load_observability_config(
                enabled=False,
                allowed_projects="",
                default_project="",
                time_range_period="PERIOD_6_HOURS",
                timeout_seconds=25,
            ),
        )
        event = {
            "type": "message",
            "channel": "C0B0FKMGU56",
            "bot_id": "B1",
            "text": "Google Cloud Monitoring\nNew error in proj svc pod\nfail",
        }
        self.assertTrue(should_process_slack_message(event, cfg))

    def test_logs_debug_when_human_message_in_alert_channel(self) -> None:
        event = {
            "type": "message",
            "channel": "C088BCBA294",
            "ts": "1747040000.000000",
            "text": "New error in proj svc pod",
        }
        with self.assertLogs("gcp_exception_dispatcher.slack_ingress", level="DEBUG") as logs:
            self.assertFalse(should_process_slack_message(event, self._config()))
        self.assertTrue(any("no_bot_id" in record.message for record in logs.records))

    def test_builds_exception_event(self) -> None:
        event = {
            "type": "message",
            "channel": "C088BCBA294",
            "bot_id": "B1",
            "ts": "1747040000.000000",
            "text": (
                "New error in hktvmall-koc-nonprod hktv-koc-backend-mongo "
                "hktv-koc-backend-mongo-deployment-7b4f9c978b-4sfdn\n"
                "User H9372005ABC does not exist"
            ),
        }
        exc = parse_slack_event_to_exception(event, self._config())
        self.assertEqual(exc.project_id, "hktvmall-koc-nonprod")
        self.assertEqual(exc.service, "hktv-koc-backend-mongo")
        self.assertEqual(exc.labels.get("ingress"), "slack_gcp_monitoring")
        self.assertIn("H9372005ABC", exc.message)


if __name__ == "__main__":
    unittest.main()
