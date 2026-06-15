from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .agent_runner import AgentRunner, AgentRunnerConfig
from .config import DispatcherConfig, build_slack_notifier, build_triage_gate, load_config
from .event_contract import DedupeStore, build_dedupe_store
from .gitlab_client import GitLabClient
from .models import ExceptionEvent, RepoResolution
from .repo_resolver_gitlab import GitLabRepoResolver
from .slack_notifier import SlackNotifier
from .triage import TriageAction, TriageGate
from .verification import VerificationConfig, VerificationGate
from .workspace_repos import ensure_workspace_repo, sync_configured_workspace_repos, workspace_repo_path


class RetryableProcessingError(RuntimeError):
    pass


@dataclass
class DispatcherRuntime:
    cfg: DispatcherConfig
    dedupe: DedupeStore
    resolver: GitLabRepoResolver
    runner: AgentRunner
    verifier: VerificationGate
    gitlab: GitLabClient
    triager: TriageGate
    slack: SlackNotifier
    logger: logging.Logger

    def ingest_event(self, event: ExceptionEvent) -> None:
        self.logger.info("received %s", event.to_summary())
        error_group_id = event.labels.get("error_group_id", "")
        dedupe_result = self.dedupe.check_and_store(
            event.fingerprint,
            event.run_id,
            error_group_id=error_group_id,
            project_id=event.project_id,
            service=event.service,
        )
        if not dedupe_result.should_process:
            prior_run = dedupe_result.prior_run_id
            first_seen_epoch = dedupe_result.first_seen_epoch
            duplicate_count = dedupe_result.duplicate_count
            first_seen_iso = datetime.fromtimestamp(first_seen_epoch, tz=timezone.utc).isoformat()
            summary: dict[str, Any] = {
                "run_id": event.run_id,
                "fingerprint": event.fingerprint,
                "source_event_id": event.source_event_id,
                "service": event.service,
                "project_id": event.project_id,
                "environment": event.environment,
                "severity": event.severity,
                "status": "deduped",
                "resolution": None,
                "triage": None,
                "outcome": {
                    "type": "deduped",
                    "prior_run_id": prior_run,
                    "first_seen_at": first_seen_iso,
                    "duplicate_count_in_window": duplicate_count,
                    "match_kind": dedupe_result.match_kind,
                    "match_key": dedupe_result.match_key,
                    "window_seconds": _dedupe_window_seconds_for_match(self.cfg, dedupe_result.match_kind),
                },
            }
            _write_run_summary(self.cfg, event.run_id, summary, self.logger)
            dedupe_label = {
                "error_group": "error group",
                "workspace": "handled errors list (workspace seed)",
                "handled": "handled errors list",
                "fingerprint": "handled errors list",
            }.get(dedupe_result.match_kind, "handled errors list")
            try:
                self.slack.notify_status(
                    event,
                    status="deduped",
                    summary=(
                        f"Duplicate {dedupe_label} already processed in run `{prior_run}` "
                        f"at `{first_seen_iso}`."
                    ),
                    next_move="No re-triage/re-fix performed; review prior run details.",
                    details=(
                        f"prior_run_id={prior_run} | first_seen={first_seen_iso} | "
                        f"match_kind={dedupe_result.match_kind} | "
                        f"duplicate_count_in_window={duplicate_count}"
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                self.logger.warning("dedupe_slack_notify_failed run_id=%s error=%s", event.run_id, exc)
            self.logger.info(
                "deduped fingerprint=%s using prior_run=%s",
                event.fingerprint[:12],
                prior_run,
            )
            return
        try:
            process_event(
                self.cfg,
                event,
                self.resolver,
                self.runner,
                self.verifier,
                self.gitlab,
                self.triager,
                self.slack,
                self.logger,
            )
        except RetryableProcessingError:
            raise
        except Exception as exc:  # noqa: BLE001
            self.logger.error("non_retryable_failure %s", str(exc), exc_info=True)


def build_runtime(config: DispatcherConfig | None = None, *, sync_repos: bool = True) -> DispatcherRuntime:
    cfg = config or load_config()
    logging.basicConfig(level=getattr(logging, cfg.log_level.upper(), logging.INFO))
    logger = logging.getLogger(cfg.service_name)
    gitlab = GitLabClient(cfg.gitlab)
    if sync_repos:
        sync_configured_workspace_repos(cfg.workspace_root, gitlab, cfg.gitlab, logger)
    return DispatcherRuntime(
        cfg=cfg,
        dedupe=build_dedupe_store(
            workspace_root=cfg.workspace_root,
            dedupe_window_seconds=cfg.dedupe_window_seconds,
            dedupe_error_group_window_seconds=cfg.dedupe_error_group_window_seconds,
            dedupe_workspace_lookback_seconds=cfg.dedupe_workspace_lookback_seconds,
            dedupe_handled_lookback_seconds=cfg.dedupe_handled_lookback_seconds,
            dedupe_persist_enabled=cfg.dedupe_persist_enabled,
            dedupe_state_path=cfg.dedupe_state_path,
        ),
        resolver=GitLabRepoResolver(cfg.gitlab),
        runner=AgentRunner(
            AgentRunnerConfig(
                workspace_root=cfg.workspace_root,
                agent_command=cfg.agent_command,
                cursor_execution_mode=cfg.cursor_execution_mode,
                cursor_sdk_runner_command=cfg.cursor_sdk_runner_command,
                timeout_seconds=cfg.agent_timeout_seconds,
                retry_count=cfg.agent_retry_count,
            )
        ),
        verifier=VerificationGate(
            VerificationConfig(
                test_command=cfg.test_command,
                max_changed_files=cfg.max_changed_files,
                max_changed_lines=cfg.max_changed_lines,
                allow_no_tests=cfg.allow_no_tests,
            )
        ),
        gitlab=gitlab,
        triager=build_triage_gate(cfg),
        slack=build_slack_notifier(cfg),
        logger=logger,
    )


def process_event(
    cfg: DispatcherConfig,
    event: ExceptionEvent,
    resolver: GitLabRepoResolver,
    runner: AgentRunner,
    verifier: VerificationGate,
    gitlab: GitLabClient,
    triager: TriageGate,
    slack: SlackNotifier,
    logger: logging.Logger,
) -> None:
    execution_mode = "sdk_session_local" if getattr(cfg, "cursor_execution_mode", "cli") == "sdk" else "agent_cli_subprocess"
    summary: dict[str, Any] = {
        "run_id": event.run_id,
        "fingerprint": event.fingerprint,
        "source_event_id": event.source_event_id,
        "execution_mode": execution_mode,
        "service": event.service,
        "project_id": event.project_id,
        "error_group_id": event.labels.get("error_group_id", ""),
        "environment": event.environment,
        "severity": event.severity,
        "status": "received",
        "resolution": None,
        "triage": None,
        "outcome": None,
    }
    _write_run_summary(cfg, event.run_id, summary, logger)

    resolution = resolver.resolve(event)
    summary["resolution"] = (
        {
            "project_id": resolution.project_id,
            "project_path": resolution.project_path,
            "default_branch": resolution.default_branch,
            "confidence": resolution.confidence,
            "reason": resolution.reason,
        }
        if resolution
        else None
    )
    if not resolution or resolution.confidence < cfg.min_resolution_confidence:
        reason = (
            f"routing unresolved (confidence={resolution.confidence:.2f})"
            if resolution
            else "routing unresolved (no candidate)"
        )
        slack.notify_status(
            event,
            status="investigate",
            summary="Could not confidently map this error to a repository.",
            potential_fix="Add or correct ROUTING_MAP entry for this service.",
            next_move="Posted an investigation comment to fallback issue (if configured).",
            resolution=resolution,
        )
        gitlab.post_investigation_comment(event, reason, resolution)
        summary["status"] = "investigate"
        summary["outcome"] = {"type": "routing_unresolved", "reason": reason}
        _write_run_summary(cfg, event.run_id, summary, logger)
        logger.info("comment_only %s", reason)
        return

    triage = triager.classify(event)
    summary["triage"] = {
        "action": triage.action.value,
        "category": triage.category,
        "confidence": triage.confidence,
        "reason": triage.reason,
        "source": triage.source,
    }
    if not triager.should_run_agent(triage):
        slack.notify(event, triage, resolution)
        if triage.action == TriageAction.INVESTIGATE:
            gitlab.post_investigation_comment(
                event,
                f"triage={triage.action.value} category={triage.category} ({triage.reason})",
                resolution,
            )
        summary["status"] = triage.action.value
        summary["outcome"] = {
            "type": "triage_skip",
            "action": triage.action.value,
            "reason": triage.reason,
        }
        _write_run_summary(cfg, event.run_id, summary, logger)
        logger.info(
            "triage_skip action=%s category=%s source=%s reason=%s",
            triage.action.value,
            triage.category,
            triage.source,
            triage.reason,
        )
        return

    repo_dir = workspace_repo_path(cfg.workspace_root, resolution.project_path)
    workspace_repo = str(repo_dir)
    summary["workspace_repo_path"] = workspace_repo

    slack.notify_status(
        event,
        status="code_fix_started",
        summary=f"Triage selected code_fix ({triage.category}) with confidence {triage.confidence:.2f}.",
        potential_fix=triage.reason,
        next_move="Running automated code-fix attempt and verification.",
        resolution=resolution,
    )
    summary["status"] = "code_fix_started"
    summary["outcome"] = {
        "type": "code_fix_started",
        "reason": triage.reason,
        "workspace_repo_path": workspace_repo,
    }
    _write_run_summary(cfg, event.run_id, summary, logger)

    try:
        ensure_workspace_repo(repo_dir, gitlab, resolution, logger)
        run = runner.run_fix_attempt(event, resolution, repo_dir)
    except Exception as exc:  # noqa: BLE001
        if event.retry_attempt < cfg.max_retry_attempts:
            summary["status"] = "retryable_failure"
            summary["outcome"] = {
                "type": "agent_run_retryable_failure",
                "reason": str(exc),
                "workspace_repo_path": workspace_repo,
            }
            _write_run_summary(cfg, event.run_id, summary, logger)
            raise RetryableProcessingError(f"agent run failed: {exc}") from exc
        gitlab.post_investigation_comment(event, f"agent run failed after retries: {exc}", resolution)
        slack.notify_status(
            event,
            status="code_fix_failed",
            summary="Automated fix run failed after retry budget.",
            next_move="Investigation comment posted to GitLab for manual follow-up.",
            resolution=resolution,
        )
        summary["status"] = "code_fix_failed"
        summary["outcome"] = {
            "type": "agent_run_failed",
            "reason": str(exc),
            "workspace_repo_path": workspace_repo,
        }
        _write_run_summary(cfg, event.run_id, summary, logger)
        return

    verification = verifier.verify(run)
    summary["session"] = {
        "agent_id": run.session_agent_id,
        "run_id": run.session_run_id,
        "repo_prepare_source": run.repo_prepare_source,
        "repo_prepare_reference": run.repo_prepare_reference,
    }
    if not verification.accepted:
        gitlab.post_investigation_comment(event, verification.reason, resolution)
        slack.notify_status(
            event,
            status="code_fix_not_merged",
            summary="Automated fix attempt did not pass verification gate.",
            potential_fix=verification.reason,
            next_move="Investigation comment posted to GitLab for manual triage.",
            resolution=resolution,
        )
        summary["status"] = "code_fix_not_merged"
        summary["outcome"] = {
            "type": "verification_failed",
            "reason": verification.reason,
            "workspace_repo_path": workspace_repo,
        }
        _write_run_summary(cfg, event.run_id, summary, logger)
        logger.info("comment_only verification_failed reason=%s", verification.reason)
        return

    mr = gitlab.create_draft_merge_request(event, resolution, run, verification)
    slack.notify_status(
        event,
        status="code_fix_completed",
        summary="Automated fix passed verification and draft merge request was created.",
        potential_fix="Review and validate the generated patch in the draft MR.",
        next_move=f"Review draft MR: {mr.url}",
        resolution=resolution,
    )
    summary["status"] = "code_fix_completed"
    summary["outcome"] = {
        "type": "draft_mr_created",
        "mr_url": mr.url,
        "mr_iid": mr.iid,
        "workspace_repo_path": workspace_repo,
    }
    _write_run_summary(cfg, event.run_id, summary, logger)
    logger.info("draft_mr_created run_id=%s mr=%s", event.run_id, mr.url)


def _write_run_summary(cfg: DispatcherConfig, run_id: str, summary: dict[str, Any], logger: logging.Logger) -> None:
    root = getattr(cfg, "workspace_root", None)
    if root is None:
        return
    run_dir = Path(root) / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    payload = dict(summary)
    payload["updated_at"] = datetime.now(timezone.utc).isoformat()
    try:
        (run_dir / "summary.json").write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    except OSError as exc:
        logger.warning("run_summary_write_failed run_id=%s error=%s", run_id, exc)


def _dedupe_window_seconds_for_match(cfg: DispatcherConfig, match_kind: str) -> int:
    if match_kind == "error_group":
        return getattr(cfg, "dedupe_error_group_window_seconds", 0)
    if match_kind in {"workspace", "handled", "fingerprint"}:
        lookback = getattr(cfg, "dedupe_handled_lookback_seconds", 0)
        if lookback:
            return lookback
        lookback = getattr(cfg, "dedupe_workspace_lookback_seconds", 0)
        return lookback or getattr(cfg, "dedupe_error_group_window_seconds", 0)
    return getattr(cfg, "dedupe_window_seconds", 0)


