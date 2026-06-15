from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .gcp_slack_parse import normalize_error_group_id
from .models import build_error_group_dedupe_key

logger = logging.getLogger(__name__)

# 30-day month (30 * 24 * 60 * 60)
_LOOKBACK_MONTH_SECONDS = 30 * 86400

_STATE_VERSION = 2
_LEGACY_STATE_VERSION = 1
_FP_KEY_PREFIX = "fp:"
_SEED_STATUSES = frozenset(
    {
        "received",
        "code_fix_started",
        "code_fix_completed",
        "code_fix_not_merged",
        "retryable_failure",
        "code_fix_failed",
    }
)


@dataclass
class HandledErrorRecord:
    """One handled error identity persisted across restarts."""

    match_key: str
    match_kind: str
    run_id: str
    first_seen_at_epoch: float
    last_seen_at_epoch: float
    window_seconds: int
    fingerprint: str = ""
    error_group_id: str = ""
    project_id: str = ""
    service: str = ""
    duplicate_count: int = 0


@dataclass(frozen=True)
class DedupeCheckResult:
    should_process: bool
    prior_run_id: str
    first_seen_epoch: float
    duplicate_count: int
    match_key: str = ""
    match_kind: str = ""


@dataclass(frozen=True)
class DedupeStoreConfig:
    window_seconds: int
    error_group_window_seconds: int = _LOOKBACK_MONTH_SECONDS
    handled_lookback_seconds: int = _LOOKBACK_MONTH_SECONDS
    persist_path: Path | None = None


class DedupeStore:
    """
    Persisted list of handled errors (``.handled_errors.json`` under WORKSPACE_ROOT).

    On each alert:
    1. Compare fingerprint + GCP error group against non-expired list entries.
    2. If matched → dedupe (no second triage / code-fix).
    3. If new → append to list immediately (before processing) so the next alert dedupes.
    """

    def __init__(
        self,
        window_seconds: int,
        *,
        error_group_window_seconds: int = _LOOKBACK_MONTH_SECONDS,
        handled_lookback_seconds: int = 0,
        persist_path: Path | None = None,
        workspace_root: Path | None = None,
        workspace_lookback_seconds: int = 0,
    ) -> None:
        self._burst_window_seconds = max(0, window_seconds)
        self._error_group_window_seconds = max(0, error_group_window_seconds)
        lookback = handled_lookback_seconds or workspace_lookback_seconds or error_group_window_seconds
        self._handled_lookback_seconds = max(0, lookback)
        self._workspace_lookback_seconds = max(0, workspace_lookback_seconds or self._handled_lookback_seconds)
        self._persist_path = persist_path
        self._legacy_persist_path = (
            persist_path.parent / ".dedupe_state.json" if persist_path is not None else None
        )
        self._handled: dict[str, HandledErrorRecord] = {}
        self._lock = threading.Lock()
        if persist_path is not None:
            self._load_from_disk()
        if workspace_root is not None and self._workspace_lookback_seconds > 0:
            self._seed_from_workspace(workspace_root)

    def check_and_store(
        self,
        fingerprint: str,
        run_id: str,
        *,
        error_group_id: str = "",
        project_id: str = "",
        service: str = "",
    ) -> DedupeCheckResult:
        now = time.time()
        fp_key = f"{_FP_KEY_PREFIX}{fingerprint}"
        group_key = build_error_group_dedupe_key(project_id, error_group_id)
        normalized_group = normalize_error_group_id(error_group_id)

        with self._lock:
            self._purge_expired(now)
            match = self._find_match(now, fp_key, group_key)
            if match is not None:
                match.duplicate_count += 1
                match.last_seen_at_epoch = now
                self._persist_locked()
                return DedupeCheckResult(
                    should_process=False,
                    prior_run_id=match.run_id,
                    first_seen_epoch=match.first_seen_at_epoch,
                    duplicate_count=match.duplicate_count,
                    match_key=match.match_key,
                    match_kind=match.match_kind,
                )

            self._register(
                HandledErrorRecord(
                    match_key=fp_key,
                    match_kind="fingerprint",
                    run_id=run_id,
                    first_seen_at_epoch=now,
                    last_seen_at_epoch=now,
                    window_seconds=self._window_for_kind("fingerprint"),
                    fingerprint=fingerprint,
                    error_group_id=normalized_group,
                    project_id=project_id,
                    service=service,
                )
            )
            if group_key:
                self._register(
                    HandledErrorRecord(
                        match_key=group_key,
                        match_kind="error_group",
                        run_id=run_id,
                        first_seen_at_epoch=now,
                        last_seen_at_epoch=now,
                        window_seconds=self._window_for_kind("error_group"),
                        fingerprint=fingerprint,
                        error_group_id=normalized_group,
                        project_id=project_id,
                        service=service,
                    )
                )
            self._persist_locked()
            logger.info(
                "handled_error_registered run_id=%s fingerprint=%s group=%s handled_count=%s",
                run_id,
                fingerprint[:12],
                normalized_group or "-",
                len(self._handled),
            )
            return DedupeCheckResult(
                should_process=True,
                prior_run_id=run_id,
                first_seen_epoch=now,
                duplicate_count=0,
                match_key=fp_key,
                match_kind="handled",
            )

    def list_handled_count(self) -> int:
        with self._lock:
            return len(self._handled)

    def _window_for_kind(self, kind: str) -> int:
        if kind == "error_group":
            return self._error_group_window_seconds
        if kind == "workspace":
            return self._workspace_lookback_seconds
        if self._handled_lookback_seconds > 0:
            return self._handled_lookback_seconds
        return self._burst_window_seconds

    def _register(self, record: HandledErrorRecord) -> None:
        existing = self._handled.get(record.match_key)
        if existing is None or record.first_seen_at_epoch < existing.first_seen_at_epoch:
            self._handled[record.match_key] = record

    def _find_match(
        self,
        now: float,
        fp_key: str,
        group_key: str,
    ) -> HandledErrorRecord | None:
        for key in (group_key, fp_key):
            if not key:
                continue
            record = self._handled.get(key)
            if record is None:
                continue
            if now - record.first_seen_at_epoch <= record.window_seconds:
                return record
        return None

    def _purge_expired(self, now: float) -> None:
        expired = [
            key
            for key, record in self._handled.items()
            if now - record.first_seen_at_epoch > record.window_seconds
        ]
        for key in expired:
            self._handled.pop(key, None)

    def _persist_locked(self) -> None:
        if self._persist_path is None:
            return
        payload = {
            "version": _STATE_VERSION,
            "handled": [asdict(record) for record in self._handled.values()],
        }
        path = self._persist_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        try:
            tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(tmp_path, path)
        except OSError as exc:
            logger.warning("handled_errors_persist_failed path=%s error=%s", path, exc)
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _load_from_disk(self) -> None:
        if self._persist_path is not None and self._persist_path.is_file():
            self._load_handled_file(self._persist_path)
            return
        if self._legacy_persist_path is not None and self._legacy_persist_path.is_file():
            self._load_legacy_dedupe_state(self._legacy_persist_path)
            self._persist_locked()
            logger.info("handled_errors_migrated legacy=%s", self._legacy_persist_path)

    def _load_handled_file(self, path: Path) -> None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("handled_errors_load_failed path=%s error=%s", path, exc)
            return
        handled = raw.get("handled")
        if not isinstance(handled, list):
            return
        loaded = 0
        for item in handled:
            record = _record_from_dict(item, self)
            if record is None:
                continue
            self._register(record)
            loaded += 1
        if loaded:
            logger.info("handled_errors_loaded count=%s path=%s", loaded, path)

    def _load_legacy_dedupe_state(self, path: Path) -> None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("handled_errors_legacy_load_failed path=%s error=%s", path, exc)
            return
        if raw.get("version") != _LEGACY_STATE_VERSION:
            return
        entries = raw.get("entries")
        if not isinstance(entries, dict):
            return
        for key, value in entries.items():
            if not isinstance(value, dict):
                continue
            try:
                kind = str(value.get("key_kind", "fingerprint"))
                record = HandledErrorRecord(
                    match_key=key,
                    match_kind=kind,
                    run_id=str(value["run_id"]),
                    first_seen_at_epoch=float(value["seen_at_epoch"]),
                    last_seen_at_epoch=float(value["seen_at_epoch"]),
                    window_seconds=int(value.get("window_seconds", self._handled_lookback_seconds)),
                    fingerprint=key.removeprefix(_FP_KEY_PREFIX) if key.startswith(_FP_KEY_PREFIX) else "",
                    duplicate_count=int(value.get("duplicate_count", 0)),
                )
            except (KeyError, TypeError, ValueError):
                continue
            self._register(record)

    def _seed_from_workspace(self, workspace_root: Path) -> None:
        now = time.time()
        lookback = self._workspace_lookback_seconds
        seeded = 0
        with self._lock:
            for summary_path in sorted(workspace_root.glob("run-*/summary.json")):
                try:
                    summary = json.loads(summary_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(summary, dict):
                    continue
                status = str(summary.get("status") or "")
                if status not in _SEED_STATUSES:
                    continue
                fingerprint = str(summary.get("fingerprint") or "").strip()
                run_id = str(summary.get("run_id") or "").strip()
                if not fingerprint or not run_id:
                    continue
                seen_at_epoch = _summary_updated_at_epoch(summary)
                if seen_at_epoch <= 0 or now - seen_at_epoch > lookback:
                    continue
                project_id = str(summary.get("project_id") or "")
                error_group_id = normalize_error_group_id(str(summary.get("error_group_id") or ""))
                service = str(summary.get("service") or "")
                fp_key = f"{_FP_KEY_PREFIX}{fingerprint}"
                self._register(
                    HandledErrorRecord(
                        match_key=fp_key,
                        match_kind="workspace",
                        run_id=run_id,
                        first_seen_at_epoch=seen_at_epoch,
                        last_seen_at_epoch=seen_at_epoch,
                        window_seconds=lookback,
                        fingerprint=fingerprint,
                        error_group_id=error_group_id,
                        project_id=project_id,
                        service=service,
                    )
                )
                seeded += 1
                group_key = build_error_group_dedupe_key(project_id, error_group_id)
                if group_key:
                    self._register(
                        HandledErrorRecord(
                            match_key=group_key,
                            match_kind="error_group",
                            run_id=run_id,
                            first_seen_at_epoch=seen_at_epoch,
                            last_seen_at_epoch=seen_at_epoch,
                            window_seconds=self._error_group_window_seconds,
                            fingerprint=fingerprint,
                            error_group_id=error_group_id,
                            project_id=project_id,
                            service=service,
                        )
                    )
                    seeded += 1

            if seeded:
                logger.info(
                    "handled_errors_seeded_from_workspace keys=%s lookback_seconds=%s root=%s",
                    seeded,
                    lookback,
                    workspace_root,
                )
                self._persist_locked()


def _record_from_dict(item: object, store: DedupeStore) -> HandledErrorRecord | None:
    if not isinstance(item, dict):
        return None
    try:
        kind = str(item.get("match_kind", "fingerprint"))
        return HandledErrorRecord(
            match_key=str(item["match_key"]),
            match_kind=kind,
            run_id=str(item["run_id"]),
            first_seen_at_epoch=float(item["first_seen_at_epoch"]),
            last_seen_at_epoch=float(item.get("last_seen_at_epoch", item["first_seen_at_epoch"])),
            window_seconds=int(item.get("window_seconds", store._window_for_kind(kind))),
            fingerprint=str(item.get("fingerprint", "")),
            error_group_id=str(item.get("error_group_id", "")),
            project_id=str(item.get("project_id", "")),
            service=str(item.get("service", "")),
            duplicate_count=int(item.get("duplicate_count", 0)),
        )
    except (KeyError, TypeError, ValueError):
        return None


def _summary_updated_at_epoch(summary: dict[str, object]) -> float:
    raw = summary.get("updated_at")
    if not isinstance(raw, str) or not raw.strip():
        return 0.0
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def build_dedupe_store(
    *,
    workspace_root: Path,
    dedupe_window_seconds: int,
    dedupe_error_group_window_seconds: int,
    dedupe_workspace_lookback_seconds: int,
    dedupe_handled_lookback_seconds: int,
    dedupe_persist_enabled: bool,
    dedupe_state_path: Path | None,
) -> DedupeStore:
    persist_path: Path | None = None
    if dedupe_persist_enabled:
        persist_path = dedupe_state_path or (workspace_root / ".handled_errors.json")
    lookback = dedupe_handled_lookback_seconds or dedupe_workspace_lookback_seconds
    if lookback <= 0:
        lookback = dedupe_error_group_window_seconds
    return DedupeStore(
        dedupe_window_seconds,
        error_group_window_seconds=dedupe_error_group_window_seconds,
        handled_lookback_seconds=lookback,
        persist_path=persist_path,
        workspace_root=workspace_root,
        workspace_lookback_seconds=lookback,
    )


def normalize_error_group_id_for_dedupe(error_group_id: str) -> str:
    """Re-export for tests; canonical normalization lives in gcp_slack_parse."""
    return normalize_error_group_id(error_group_id)
