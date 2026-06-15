from __future__ import annotations

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .config import GitLabConfig
from .models import ExceptionEvent, RepoResolution


@dataclass(frozen=True)
class ProjectDescriptor:
    id: str
    path_with_namespace: str
    default_branch: str
    tags: dict[str, str]


class GitLabRepoResolver:
    """
    Resolves GitLab project in this order:

    1. **ROUTING_MAP** (from env): maps exception `service` string -> GitLab project id or
       `path_with_namespace`. Highest confidence when matched.
    2. **GitLab Topics** (optional fallback): `metadata_*` keys on project topics, scored
       against `service`, `project_id`, and `environment` on the exception.
    """

    def __init__(self, config: GitLabConfig) -> None:
        self._config = config

    def resolve(self, event: ExceptionEvent) -> RepoResolution | None:
        mapped_path = self._lookup_routing_map(event.service)
        if mapped_path and self._config.private_token:
            try:
                project = self._get_project(mapped_path)
            except Exception:
                project = None
            if project:
                meta = dict(project.tags)
                meta["routing_map_target"] = mapped_path
                return RepoResolution(
                    project_id=project.id,
                    project_path=project.path_with_namespace,
                    default_branch=project.default_branch,
                    confidence=1.0,
                    reason="routing_map",
                    metadata=meta,
                )

        candidates = self._load_candidates()
        best: tuple[float, ProjectDescriptor, str] | None = None
        for candidate in candidates:
            score, reason = self._score_candidate(candidate, event)
            if best is None or score > best[0]:
                best = (score, candidate, reason)
        if not best:
            return None
        score, winner, reason = best
        return RepoResolution(
            project_id=winner.id,
            project_path=winner.path_with_namespace,
            default_branch=winner.default_branch,
            confidence=score,
            reason=reason,
            metadata=winner.tags,
        )

    def _lookup_routing_map(self, service: str) -> str | None:
        if not service or not self._config.routing_map:
            return None
        svc = service.strip()
        if not svc:
            return None
        if self._config.routing_map_case_insensitive:
            lowered = svc.lower()
            for key, path in self._config.routing_map.items():
                if key.lower() == lowered:
                    return path
            return None
        return self._config.routing_map.get(svc)

    def _score_candidate(self, candidate: ProjectDescriptor, event: ExceptionEvent) -> tuple[float, str]:
        score = 0.0
        reasons: list[str] = []
        service_tag = candidate.tags.get(self._config.metadata_service_key, "").lower()
        project_tag = candidate.tags.get(self._config.metadata_project_key, "").lower()
        env_tag = candidate.tags.get(self._config.metadata_env_key, "").lower()
        if event.service and service_tag == event.service.lower():
            score += 0.55
            reasons.append("service_match")
        if event.project_id and project_tag == event.project_id.lower():
            score += 0.35
            reasons.append("project_match")
        if event.environment and env_tag == event.environment.lower():
            score += 0.10
            reasons.append("env_match")
        if not reasons:
            reasons.append("no_metadata_match")
        return score, ",".join(reasons)

    def _load_candidates(self) -> list[ProjectDescriptor]:
        if not self._config.private_token:
            return []
        projects: list[ProjectDescriptor] = []
        for project_id in self._config.project_ids:
            project = self._get_project(project_id)
            if project:
                projects.append(project)
        return projects

    def _get_project(self, project_id: str) -> ProjectDescriptor | None:
        encoded = urllib.parse.quote(project_id, safe="")
        url = f"{self._config.api_url}/projects/{encoded}"
        req = urllib.request.Request(url, method="GET")
        req.add_header("PRIVATE-TOKEN", self._config.private_token)
        with urllib.request.urlopen(req, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
        topics = payload.get("topics") or []
        tags = self._extract_tags(topics)
        return ProjectDescriptor(
            id=str(payload.get("id", project_id)),
            path_with_namespace=payload.get("path_with_namespace", str(project_id)),
            default_branch=payload.get("default_branch") or self._config.default_base_branch,
            tags=tags,
        )

    @staticmethod
    def _extract_tags(topics: list[str]) -> dict[str, str]:
        result: dict[str, str] = {}
        for topic in topics:
            if ":" not in topic:
                continue
            key, value = topic.split(":", 1)
            key = key.strip()
            value = value.strip()
            if key and value:
                result[key] = value
        return result
