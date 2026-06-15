from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol

from .models import ExceptionEvent


class TriageAction(str, Enum):
    CODE_FIX = "code_fix"
    NOTIFY = "notify"
    INVESTIGATE = "investigate"


@dataclass(frozen=True)
class TriageResult:
    action: TriageAction
    category: str
    confidence: float
    reason: str
    source: str


@dataclass(frozen=True)
class TriageRuleSet:
    notify: tuple[re.Pattern[str], ...]
    code_fix: tuple[re.Pattern[str], ...]
    investigate: tuple[re.Pattern[str], ...]


@dataclass(frozen=True)
class TriageConfig:
    rule_set: TriageRuleSet
    cursor_enabled: bool
    agent_command: str
    agent_timeout_seconds: int
    skill_path: Path
    ambiguous_default: TriageAction


def parse_triage_response_json(text: str) -> dict[str, object] | None:
    """Extract the last JSON object from agent stdout/stderr or a raw JSON blob."""
    text = text.strip()
    if not text:
        return None
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
            if isinstance(data, dict) and "action" in data:
                return data
        except json.JSONDecodeError:
            continue
    match = re.search(r"\{[^{}]*\"action\"\s*:\s*\"[^\"]+\"[^{}]*\}", text, re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            return None
    return None


DEFAULT_NOTIFY_PATTERNS: tuple[str, ...] = (
    r"quota\s+exceeded",
    r"cpu\s+quota",
    r"rate\s+limit",
    r"permissiondenied",
    r"permission\s+denied",
    r"access\s+denied",
    r"\biam\b",
    r"\bsecret\b",
    r"service\s+unavailable",
    r"(?:http|status|response|upstream|gateway)\D{0,12}503\b",
    r"(?:http|status|response|upstream|gateway)\D{0,12}502\b",
    r"(?:http|status|response|upstream|gateway)\D{0,12}504\b",
    r"\b503\D{0,12}(?:service\s+unavailable|unavailable)\b",
    r"\b502\D{0,12}(?:bad\s+gateway|gateway)\b",
    r"\b504\D{0,12}(?:gateway\s+timeout|timeout)\b",
    r"connection\s+reset",
    r"connection\s+timed\s+out",
    r"deadline\s+exceeded",
    r"temporarily\s+unavailable",
    r"network\s+timeout",
    r"upstream\s+connect\s+error",
)

DEFAULT_CODE_FIX_PATTERNS: tuple[str, ...] = (
    r"nullpointer",
    r"null\s+pointer",
    r"nonetype",
    r"cannot\s+read\s+propert(?:y|ies)\s+of\s+null",
    r"typeerror",
    r"valueerror",
    r"indexerror",
    r"keyerror",
    r"attributeerror",
    r"jsondecodeerror",
    r"parse\s+error",
    r"malformed",
    r"invalid\s+syntax",
    r"unhandled\s+exception",
    r"panic:",
    r"segmentation\s+fault",
)

DEFAULT_INVESTIGATE_PATTERNS: tuple[str, ...] = (
    r"(?:http|status|response|auth|authorization)\D{0,12}401\b",
    r"(?:http|status|response|auth|authorization)\D{0,12}403\b",
    r"\b401\D{0,12}(?:unauthorized|forbidden|auth(?:entication|orization)?)\b",
    r"\b403\D{0,12}(?:unauthorized|forbidden|auth(?:entication|orization)?)\b",
    r"unauthorized",
    r"forbidden",
    r"auth(?:entication|orization)\s+failed",
    r"token\s+expired",
    r"latency\s+spike",
    r"slow\s+query",
    r"performance\s+degradation",
)


def _compile_patterns(patterns: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(p, re.IGNORECASE) for p in patterns)


def build_default_rule_set() -> TriageRuleSet:
    return TriageRuleSet(
        notify=_compile_patterns(DEFAULT_NOTIFY_PATTERNS),
        code_fix=_compile_patterns(DEFAULT_CODE_FIX_PATTERNS),
        investigate=_compile_patterns(DEFAULT_INVESTIGATE_PATTERNS),
    )


def parse_triage_rules_json(raw: str) -> TriageRuleSet:
    """Parse TRIAGE_RULES_JSON: {\"notify\":[\"pat\",...], \"code_fix\":[...], \"investigate\":[...]}."""
    text = raw.strip()
    if not text:
        return build_default_rule_set()
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("TRIAGE_RULES_JSON must be a JSON object")

    def patterns(key: str, fallback: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
        value = data.get(key, [])
        if value is None:
            value = []
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError(f"TRIAGE_RULES_JSON.{key} must be a list of regex strings")
        if value:
            merged: list[str] = []
            for pattern in [*value, *fallback]:
                if pattern not in merged:
                    merged.append(pattern)
            strings = tuple(merged)
        else:
            strings = fallback
        return _compile_patterns(strings)

    return TriageRuleSet(
        notify=patterns("notify", DEFAULT_NOTIFY_PATTERNS),
        code_fix=patterns("code_fix", DEFAULT_CODE_FIX_PATTERNS),
        investigate=patterns("investigate", DEFAULT_INVESTIGATE_PATTERNS),
    )


def event_text_blob(event: ExceptionEvent) -> str:
    return "\n".join(part for part in (event.message, event.stacktrace) if part)


def _match_categories(blob: str, rule_set: TriageRuleSet) -> dict[TriageAction, list[str]]:
    hits: dict[TriageAction, list[str]] = {
        TriageAction.NOTIFY: [],
        TriageAction.CODE_FIX: [],
        TriageAction.INVESTIGATE: [],
    }
    for pattern in rule_set.notify:
        if pattern.search(blob):
            hits[TriageAction.NOTIFY].append(pattern.pattern)
    for pattern in rule_set.code_fix:
        if pattern.search(blob):
            hits[TriageAction.CODE_FIX].append(pattern.pattern)
    for pattern in rule_set.investigate:
        if pattern.search(blob):
            hits[TriageAction.INVESTIGATE].append(pattern.pattern)
    return hits


def classify_with_rules(event: ExceptionEvent, rule_set: TriageRuleSet) -> TriageResult | None:
    """
    Returns a confident rule result, or None if ambiguous / no match.
    Priority when multiple categories match: notify > investigate > code_fix (safer for automation).
    """
    blob = event_text_blob(event)
    hits = _match_categories(blob, rule_set)
    matched = [action for action, patterns in hits.items() if patterns]

    label_action = (event.labels.get("action") or "").strip().lower()
    if label_action in {a.value for a in TriageAction}:
        action = TriageAction(label_action)
        return TriageResult(
            action=action,
            category=event.labels.get("category", "label_override"),
            confidence=1.0,
            reason=f"labels.action={label_action}",
            source="label",
        )
    if event.labels.get("force_code_fix", "").lower() in {"1", "true", "yes", "on"}:
        return TriageResult(
            action=TriageAction.CODE_FIX,
            category=event.labels.get("category", "forced"),
            confidence=1.0,
            reason="labels.force_code_fix=true",
            source="label",
        )
    if event.labels.get("force_notify", "").lower() in {"1", "true", "yes", "on"}:
        return TriageResult(
            action=TriageAction.NOTIFY,
            category=event.labels.get("category", "forced"),
            confidence=1.0,
            reason="labels.force_notify=true",
            source="label",
        )

    if not matched:
        return None

    if len(matched) == 1:
        action = matched[0]
        patterns = hits[action]
        category = _category_for_action(action)
        return TriageResult(
            action=action,
            category=category,
            confidence=0.9,
            reason=_build_rule_reason(patterns[0], event),
            source="rules",
        )

    # Multiple categories — prefer human/ops paths over auto code fix.
    priority = [TriageAction.NOTIFY, TriageAction.INVESTIGATE, TriageAction.CODE_FIX]
    for action in priority:
        if action in matched:
            patterns = hits[action]
            return TriageResult(
                action=action,
                category=_category_for_action(action),
                confidence=0.65,
                reason=(
                    f"conflicting rule groups; chose `{action.value}` over "
                    f"{', '.join(a.value for a in matched if a != action)}. "
                    f"Primary evidence: {_build_rule_reason(patterns[0], event)}"
                ),
                source="rules_conflict",
            )
    return None


def _category_for_action(action: TriageAction) -> str:
    return {
        TriageAction.NOTIFY: "operational",
        TriageAction.INVESTIGATE: "unknown",
        TriageAction.CODE_FIX: "app_bug",
    }[action]


_PATTERN_EXPLANATIONS: dict[str, str] = {
    r"(?:http|status|response|auth|authorization)\D{0,12}401\b": "found an HTTP-style 401 unauthorized indicator",
    r"(?:http|status|response|auth|authorization)\D{0,12}403\b": "found an HTTP-style 403 forbidden indicator",
    r"\b401\D{0,12}(?:unauthorized|forbidden|auth(?:entication|orization)?)\b": "found an HTTP-style 401 unauthorized indicator",
    r"\b403\D{0,12}(?:unauthorized|forbidden|auth(?:entication|orization)?)\b": "found an HTTP-style 403 forbidden indicator",
    r"unauthorized": "found unauthorized/authentication wording",
    r"forbidden": "found forbidden/permission wording",
    r"auth(?:entication|orization)\s+failed": "found explicit authentication/authorization failure wording",
    r"quota\s+exceeded": "found quota exceeded wording",
    r"cpu\s+quota": "found CPU quota wording",
    r"nullpointer": "found NullPointer exception wording",
    r"typeerror": "found TypeError exception wording",
}


def _build_rule_reason(pattern: str, event: ExceptionEvent) -> str:
    explanation = _PATTERN_EXPLANATIONS.get(pattern, f"matched rule `{pattern}`")
    source, snippet = _find_match_evidence(pattern, event)
    if snippet:
        return f"{explanation}; matched in {source}: `{snippet}`"
    return explanation


def _find_match_evidence(pattern: str, event: ExceptionEvent) -> tuple[str, str]:
    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return ("event", "")
    for source, text in (("message", event.message), ("stacktrace", event.stacktrace)):
        if not text:
            continue
        match = regex.search(text)
        if match is None:
            continue
        start = max(0, match.start() - 24)
        end = min(len(text), match.end() + 24)
        snippet = text[start:end].replace("\n", " ").strip()
        if len(snippet) > 120:
            snippet = snippet[:117] + "..."
        return (source, snippet)
    return ("event", "")


class AmbiguousTriageClient(Protocol):
    def classify(self, event: ExceptionEvent) -> TriageResult | None: ...


class TriageGate:
    def __init__(self, config: TriageConfig, cursor: AmbiguousTriageClient | None = None) -> None:
        self._config = config
        self._cursor = cursor

    def classify(self, event: ExceptionEvent) -> TriageResult:
        rule_result = classify_with_rules(event, self._config.rule_set)
        if rule_result and rule_result.source == "label":
            return rule_result
        if rule_result and rule_result.source == "rules" and rule_result.confidence >= 0.85:
            return rule_result

        ambiguous = rule_result is None or rule_result.source == "rules_conflict"
        if ambiguous and self._config.cursor_enabled and self._cursor is not None:
            cursor_result = self._cursor.classify(event)
            if cursor_result is not None:
                return cursor_result

        if rule_result is not None:
            return rule_result

        cursor_status = event.labels.get("cursor_triage_status", "").strip()
        cursor_reason = event.labels.get("cursor_triage_reason", "").strip()
        if self._config.cursor_enabled and self._cursor is not None:
            reason = (
                "no rule match and Cursor triage returned no decision "
                f"({cursor_status or 'unknown'})"
            )
            if cursor_reason:
                reason = f"{reason}: {cursor_reason}"
            reason = f"{reason}; see WORKSPACE_ROOT/{event.run_id}/triage/"
        elif self._config.cursor_enabled and self._cursor is None:
            reason = "no rule match and Cursor triage unavailable (client not configured)"
        else:
            reason = "no rule match and Cursor triage disabled"

        return TriageResult(
            action=self._config.ambiguous_default,
            category="ambiguous",
            confidence=0.5,
            reason=reason,
            source="default",
        )

    def should_run_agent(self, result: TriageResult) -> bool:
        return result.action == TriageAction.CODE_FIX
