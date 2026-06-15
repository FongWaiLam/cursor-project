from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock

from gcp_exception_dispatcher.models import ExceptionEvent
from gcp_exception_dispatcher.triage import (
    TriageAction,
    TriageConfig,
    TriageGate,
    TriageResult,
    build_default_rule_set,
    classify_with_rules,
    parse_triage_rules_json,
)


def _event(message: str = "", stacktrace: str = "", labels: dict[str, str] | None = None) -> ExceptionEvent:
    return ExceptionEvent(
        run_id="run-test",
        fingerprint="fp-test",
        occurred_at=datetime.now(timezone.utc),
        service="checkout-api",
        project_id="proj",
        environment="prod",
        severity="ERROR",
        message=message,
        stacktrace=stacktrace,
        labels=labels or {},
    )


class RuleClassifierTests(unittest.TestCase):
    def test_null_pointer_classified_as_code_fix(self) -> None:
        event = _event(message="NullPointerException in checkout", stacktrace="at com.example.Cart")
        result = classify_with_rules(event, build_default_rule_set())
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.action, TriageAction.CODE_FIX)
        self.assertEqual(result.source, "rules")

    def test_quota_classified_as_notify(self) -> None:
        event = _event(message="CPU quota exceeded for Cloud Run service")
        result = classify_with_rules(event, build_default_rule_set())
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.action, TriageAction.NOTIFY)

    def test_label_override_force_code_fix(self) -> None:
        event = _event(message="CPU quota exceeded", labels={"force_code_fix": "true"})
        result = classify_with_rules(event, build_default_rule_set())
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.action, TriageAction.CODE_FIX)
        self.assertEqual(result.source, "label")

    def test_conflicting_rules_prefer_notify(self) -> None:
        event = _event(
            message="NullPointerException after permission denied",
            stacktrace="TypeError and quota exceeded",
        )
        result = classify_with_rules(event, build_default_rule_set())
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.action, TriageAction.NOTIFY)
        self.assertEqual(result.source, "rules_conflict")

    def test_reason_includes_human_explanation_and_evidence(self) -> None:
        event = _event(
            message="HTTP 403 Forbidden when calling downstream user profile API",
            stacktrace="com.hktv.SomeException: upstream denied request",
        )
        result = classify_with_rules(event, build_default_rule_set())
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.action, TriageAction.INVESTIGATE)
        self.assertIn("HTTP-style 403", result.reason)
        self.assertIn("HTTP 403 Forbidden", result.reason)

    def test_stacktrace_line_number_403_does_not_trigger_http_rule(self) -> None:
        event = _event(
            message="UserNotExistsException: user does not exist",
            stacktrace="at java.util.Optional.orElseThrow(Optional.java:403)",
        )
        result = classify_with_rules(event, build_default_rule_set())
        self.assertIsNone(result)

    def test_custom_triage_rules_are_merged_with_defaults(self) -> None:
        rules = parse_triage_rules_json('{"investigate":["UserNotExistsException"]}')
        event_default = _event(message="CPU quota exceeded for Cloud Run service")
        event_override = _event(message="UserNotExistsException: user does not exist")
        result_default = classify_with_rules(event_default, rules)
        result_override = classify_with_rules(event_override, rules)
        self.assertIsNotNone(result_default)
        self.assertIsNotNone(result_override)
        assert result_default is not None and result_override is not None
        self.assertEqual(result_default.action, TriageAction.NOTIFY)
        self.assertEqual(result_override.action, TriageAction.INVESTIGATE)


def _triage_config(**overrides: object) -> TriageConfig:
    from pathlib import Path

    base = {
        "rule_set": build_default_rule_set(),
        "cursor_enabled": False,
        "agent_command": "agent -p",
        "agent_timeout_seconds": 300,
        "skill_path": Path("."),
        "ambiguous_default": TriageAction.INVESTIGATE,
    }
    base.update(overrides)
    return TriageConfig(**base)  # type: ignore[arg-type]


class TriageGateTests(unittest.TestCase):
    def test_ambiguous_uses_cursor_when_enabled(self) -> None:
        event = _event(message="Something odd happened in module X")
        cursor = MagicMock()
        cursor.classify.return_value = TriageResult(
            action=TriageAction.NOTIFY,
            category="transient",
            confidence=0.8,
            reason="upstream blip",
            source="cursor",
        )
        gate = TriageGate(_triage_config(cursor_enabled=True), cursor=cursor)
        result = gate.classify(event)
        self.assertEqual(result.action, TriageAction.NOTIFY)
        self.assertEqual(result.source, "cursor")
        cursor.classify.assert_called_once()

    def test_ambiguous_defaults_without_cursor(self) -> None:
        event = _event(message="Something odd happened in module X")
        gate = TriageGate(_triage_config(cursor_enabled=False), cursor=None)
        result = gate.classify(event)
        self.assertEqual(result.action, TriageAction.INVESTIGATE)
        self.assertEqual(result.source, "default")
        self.assertIn("disabled", result.reason)

    def test_ambiguous_with_cursor_no_decision_reports_status(self) -> None:
        event = _event(message="Something odd happened in module X")
        event.labels["cursor_triage_status"] = "no_json_output"
        cursor = MagicMock()
        cursor.classify.return_value = None
        gate = TriageGate(_triage_config(cursor_enabled=True), cursor=cursor)
        result = gate.classify(event)
        self.assertEqual(result.action, TriageAction.INVESTIGATE)
        self.assertEqual(result.source, "default")
        self.assertIn("no_json_output", result.reason)
        self.assertIn(event.run_id, result.reason)

    def test_ambiguous_with_cursor_no_decision_includes_reason_hint(self) -> None:
        event = _event(message="Something odd happened in module X")
        event.labels["cursor_triage_status"] = "sdk_auth_invalid"
        event.labels["cursor_triage_reason"] = "Cursor SDK auth/key invalid"
        cursor = MagicMock()
        cursor.classify.return_value = None
        gate = TriageGate(_triage_config(cursor_enabled=True), cursor=cursor)
        result = gate.classify(event)
        self.assertEqual(result.action, TriageAction.INVESTIGATE)
        self.assertIn("sdk_auth_invalid", result.reason)
        self.assertIn("auth/key invalid", result.reason)

    def test_should_run_agent_only_for_code_fix(self) -> None:
        gate = TriageGate(_triage_config())
        self.assertTrue(
            gate.should_run_agent(
                TriageResult(TriageAction.CODE_FIX, "app_bug", 0.9, "ok", "rules")
            )
        )
        self.assertFalse(
            gate.should_run_agent(
                TriageResult(TriageAction.NOTIFY, "operational", 0.9, "ok", "rules")
            )
        )


if __name__ == "__main__":
    unittest.main()
