from __future__ import annotations

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .config import GitLabConfig
from .models import AgentRunResult, ExceptionEvent, RepoResolution, VerificationResult
from .repo_text import summarize_root_cause
from .subprocess_util import run_argv


@dataclass(frozen=True)
class MergeRequestResult:
    url: str
    iid: int


class GitLabClient:
    def __init__(self, config: GitLabConfig) -> None:
        self._config = config

    def build_clone_url(self, resolution: RepoResolution) -> str:
        return self._clone_url_for_path(resolution.project_path)

    def resolve_project(self, project_id_or_path: str) -> RepoResolution | None:
        encoded = urllib.parse.quote(project_id_or_path, safe="")
        try:
            payload = self._get(f"/projects/{encoded}")
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        return RepoResolution(
            project_id=str(payload.get("id", project_id_or_path)),
            project_path=payload.get("path_with_namespace", project_id_or_path),
            default_branch=payload.get("default_branch") or self._config.default_base_branch,
            confidence=1.0,
            reason="workspace_sync",
            metadata={},
        )

    def _clone_url_for_path(self, project_path: str) -> str:
        encoded_path = urllib.parse.quote(project_path, safe="/")
        base = f"{self._config.api_url.removesuffix('/api/v4')}/{encoded_path}.git"
        token = self._config.private_token.strip()
        if not token:
            return base
        parsed = urllib.parse.urlparse(base)
        netloc = f"oauth2:{urllib.parse.quote(token, safe='')}@{parsed.hostname}"
        if parsed.port:
            netloc += f":{parsed.port}"
        return urllib.parse.urlunparse(parsed._replace(netloc=netloc))

    def create_draft_merge_request(
        self,
        event: ExceptionEvent,
        resolution: RepoResolution,
        run: AgentRunResult,
        verification: VerificationResult,
    ) -> MergeRequestResult:
        repo_dir = Path(run.workspace_path)
        commit_author_name, commit_author_email = self._commit_changes(repo_dir, event, verification)
        self._push_branch(repo_dir, run.branch_name)
        target = self._config.mr_target_branch or resolution.default_branch
        root_cause = summarize_root_cause(event.message)
        title = f"Fix the {root_cause}"
        body = self._build_mr_body(event, run, verification, resolution, root_cause, repo_dir)
        assignee_id = self._find_user_id(commit_author_name, commit_author_email)
        reviewer_id = self._find_user_id("HK - IT - Brian Choi", "") or self._find_user_id("Brian Choi", "")
        payload = {
            "id": resolution.project_id,
            "source_branch": run.branch_name,
            "target_branch": target,
            "title": title,
            "description": body,
            "remove_source_branch": True,
            "draft": True,
            "labels": "Fix",
        }
        if assignee_id is not None:
            payload["assignee_id"] = assignee_id
        if reviewer_id is not None:
            payload["reviewer_ids"] = [reviewer_id]
        response = self._post("/merge_requests", payload, resolution.project_id)
        return MergeRequestResult(url=response.get("web_url", ""), iid=response.get("iid", 0))

    def post_investigation_comment(
        self,
        event: ExceptionEvent,
        reason: str,
        resolution: RepoResolution | None = None,
    ) -> None:
        project_id = (
            event.labels.get("gitlab_project_id")
            or (resolution.project_id if resolution else "")
            or self._config.fallback_comment_project_id
        )
        issue_iid = event.labels.get("gitlab_issue_iid") or self._config.fallback_comment_issue_iid
        if not project_id or not issue_iid:
            return
        body = (
            f"Automated investigation for `{event.run_id}` completed.\n\n"
            f"- Fingerprint: `{event.fingerprint}`\n"
            f"- Service: `{event.service or '-'}`\n"
            f"- Result: {reason}\n"
        )
        path = f"/projects/{urllib.parse.quote(project_id, safe='')}/issues/{issue_iid}/notes"
        self._post(path, {"body": body})

    def _commit_changes(self, repo_dir: Path, event: ExceptionEvent, verification: VerificationResult) -> tuple[str, str]:
        run_argv(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True, text=True)
        msg = (
            f"fix: handle {event.service or 'service'} exception {event.fingerprint[:8]}\n\n"
            f"Run-ID: {event.run_id}\n"
            f"Verification: {verification.reason}\n"
        )
        run_argv(
            ["git", "commit", "-m", msg],
            cwd=repo_dir,
            check=True,
            capture_output=True,
            text=True,
        )
        author_name = run_argv(
            ["git", "log", "-1", "--pretty=%an"],
            cwd=repo_dir,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        author_email = run_argv(
            ["git", "log", "-1", "--pretty=%ae"],
            cwd=repo_dir,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        return author_name, author_email

    @staticmethod
    def _push_branch(repo_dir: Path, branch_name: str) -> None:
        run_argv(
            ["git", "push", "-u", "origin", branch_name],
            cwd=repo_dir,
            check=True,
            capture_output=True,
            text=True,
        )

    def _build_mr_body(
        self,
        event: ExceptionEvent,
        run: AgentRunResult,
        verification: VerificationResult,
        resolution: RepoResolution,
        root_cause: str,
        repo_dir: Path,
    ) -> str:
        changed_files = self._list_recent_changed_files(repo_dir)
        changed_summary = ", ".join(f"`{path}`" for path in changed_files[:8]) if changed_files else "See commit diff."
        if len(changed_files) > 8:
            changed_summary += ", ..."
        gcp_link = event.labels.get("error_detail_url", "").strip() or "(not provided)"
        slack_link = self._build_slack_thread_link(event) or "(not provided)"
        return (
            "## Root Cause\n"
            f"- {root_cause}\n\n"
            "## What Changed\n"
            f"- {changed_summary}\n"
            f"- Resolver mapped repo: `{resolution.project_path}` (confidence `{resolution.confidence:.2f}`, `{resolution.reason}`)\n\n"
            "## Why This Change\n"
            "- Prevent the observed production exception path from reoccurring while keeping the fix scoped.\n\n"
            "## Tests Performed\n"
            f"- Verification reason: {verification.reason}\n"
            f"- Test command: `{verification.test_command or 'not configured'}`\n"
            f"- Test exit code: `{verification.test_exit_code}`\n"
            f"- Changed files: `{verification.changed_files}`\n"
            f"- Changed lines: `{verification.changed_lines}`\n\n"
            "## References\n"
            f"- GCP Error Group Link: {gcp_link}\n"
            f"- Slack Thread Link: {slack_link}\n"
        )

    @staticmethod
    def _build_slack_thread_link(event: ExceptionEvent) -> str:
        channel = (event.labels.get("slack_channel") or "").strip()
        thread_ts = (event.labels.get("slack_thread_ts") or event.labels.get("slack_ts") or "").strip()
        if not channel or not thread_ts:
            return ""
        permalink_ts = thread_ts.replace(".", "")
        if not permalink_ts:
            return ""
        return f"https://slack.com/archives/{channel}/p{permalink_ts}"

    @staticmethod
    def _list_recent_changed_files(repo_dir: Path) -> list[str]:
        result = run_argv(
            ["git", "diff", "--name-only", "HEAD~1..HEAD"],
            cwd=repo_dir,
            check=False,
            capture_output=True,
            text=True,
        )
        return [line.strip() for line in result.stdout.splitlines() if line.strip()]

    def _find_user_id(self, preferred_name: str, preferred_email: str) -> int | None:
        query = preferred_name or preferred_email
        if not query:
            return None
        path = f"/users?search={urllib.parse.quote(query)}"
        try:
            data = self._get(path)
        except Exception:
            return None
        if not isinstance(data, list):
            return None
        email_lc = preferred_email.strip().lower()
        if email_lc:
            for item in data:
                if not isinstance(item, dict):
                    continue
                for key in ("email", "public_email", "commit_email"):
                    value = str(item.get(key, "")).strip().lower()
                    if value and value == email_lc:
                        return int(item.get("id", 0) or 0) or None
        name_lc = preferred_name.strip().lower()
        for item in data:
            if not isinstance(item, dict):
                continue
            candidates = [
                str(item.get("name", "")).strip().lower(),
                str(item.get("username", "")).strip().lower(),
            ]
            if name_lc and any(name_lc == value or name_lc in value for value in candidates):
                return int(item.get("id", 0) or 0) or None
        for item in data:
            if isinstance(item, dict):
                return int(item.get("id", 0) or 0) or None
        return None

    def _post(self, path: str, payload: dict, project_id: str | None = None) -> dict:
        if path == "/merge_requests":
            encoded = urllib.parse.quote(project_id or "", safe="")
            url = f"{self._config.api_url}/projects/{encoded}/merge_requests"
        elif path.startswith("/projects/"):
            url = f"{self._config.api_url}{path}"
        else:
            url = f"{self._config.api_url}{path}"
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, method="POST", data=body)
        req.add_header("PRIVATE-TOKEN", self._config.private_token)
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))

    def _get(self, path: str) -> object:
        url = f"{self._config.api_url}{path}"
        req = urllib.request.Request(url, method="GET")
        req.add_header("PRIVATE-TOKEN", self._config.private_token)
        with urllib.request.urlopen(req, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
