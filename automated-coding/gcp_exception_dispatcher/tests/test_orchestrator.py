from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import time

from gcp_exception_dispatcher.event_contract import DedupeStore
from gcp_exception_dispatcher.models import ExceptionEvent, build_error_group_dedupe_key, build_fingerprint
from gcp_exception_dispatcher.repo_resolver_gitlab import GitLabRepoResolver, ProjectDescriptor
from gcp_exception_dispatcher.verification import VerificationConfig, VerificationGate


class DedupeTests(unittest.TestCase):
    def test_dedupe_blocks_duplicate_fingerprint_inside_window(self) -> None:
        store = DedupeStore(window_seconds=60)
        first = store.check_and_store("fp-1", "run-a")
        second = store.check_and_store("fp-1", "run-b")
        self.assertTrue(first.should_process)
        self.assertEqual(first.prior_run_id, "run-a")
        self.assertEqual(first.duplicate_count, 0)
        self.assertFalse(second.should_process)
        self.assertEqual(second.prior_run_id, "run-a")
        self.assertEqual(second.duplicate_count, 1)
        self.assertEqual(second.match_kind, "fingerprint")

    def test_dedupe_persists_across_store_reload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / ".dedupe_state.json"
            store_a = DedupeStore(60, persist_path=path)
            store_a.check_and_store("fp-1", "run-a")
            store_b = DedupeStore(60, persist_path=path)
            second = store_b.check_and_store("fp-1", "run-b")
            self.assertFalse(second.should_process)
            self.assertEqual(second.prior_run_id, "run-a")

    def test_error_group_dedupe_survives_fingerprint_window_expiry(self) -> None:
        store = DedupeStore(1, error_group_window_seconds=3600)
        store.check_and_store(
            "fp-1",
            "run-a",
            error_group_id="CIHVt5TNg9uLtgE",
            project_id="hktvmall-koc-nonprod",
        )
        time.sleep(1.1)
        second = store.check_and_store(
            "fp-1",
            "run-b",
            error_group_id="CIHVt5TNg9uLtgE",
            project_id="hktvmall-koc-nonprod",
        )
        self.assertFalse(second.should_process)
        self.assertEqual(second.match_kind, "error_group")
        self.assertEqual(second.prior_run_id, "run-a")

    def test_error_group_key_normalizes_console_suffix(self) -> None:
        key = build_error_group_dedupe_key(
            "hktvmall-koc-nonprod",
            "CIHVt5TNg9uLtgE;locations=global;time=P30D",
        )
        self.assertEqual(key, "group:hktvmall-koc-nonprod:cihvt5tng9ultge")

    def test_first_run_writes_handled_errors_list(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / ".handled_errors.json"
            store = DedupeStore(900, persist_path=path, handled_lookback_seconds=86400)
            first = store.check_and_store("fp-1", "run-first", service="svc-a")
            self.assertTrue(first.should_process)
            self.assertTrue(path.is_file())
            payload = json.loads(path.read_text(encoding="utf-8"))
            handled = payload.get("handled", [])
            self.assertGreaterEqual(len(handled), 1)
            self.assertTrue(any(item.get("run_id") == "run-first" for item in handled))
            second = store.check_and_store("fp-1", "run-second", service="svc-a")
            self.assertFalse(second.should_process)
            self.assertEqual(second.prior_run_id, "run-first")

    def test_workspace_seed_blocks_same_fingerprint_after_restart(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prior_dir = root / "run-prior"
            prior_dir.mkdir()
            now = datetime.now(timezone.utc).isoformat()
            (prior_dir / "summary.json").write_text(
                json.dumps(
                    {
                        "run_id": "run-prior",
                        "fingerprint": "fp-same",
                        "status": "code_fix_completed",
                        "updated_at": now,
                        "project_id": "proj",
                    }
                ),
                encoding="utf-8",
            )
            store = DedupeStore(
                1,
                error_group_window_seconds=3600,
                workspace_root=root,
                workspace_lookback_seconds=86400,
            )
            second = store.check_and_store("fp-same", "run-new")
            self.assertFalse(second.should_process)
            self.assertEqual(second.prior_run_id, "run-prior")
            self.assertEqual(second.match_kind, "workspace")

    def test_fingerprint_includes_message_even_with_stacktrace(self) -> None:
        fp_a = build_fingerprint(
            "svc",
            "502 Bad Gateway from upstream",
            "at com.example.Service.call(Service.java:10)",
            "GROUP1",
        )
        fp_b = build_fingerprint(
            "svc",
            "User H9492001 does not exist",
            "at com.example.Service.call(Service.java:10)",
            "GROUP1",
        )
        self.assertNotEqual(fp_a, fp_b)


class ResolverScoreTests(unittest.TestCase):
    def test_resolver_prefers_high_score_candidate(self) -> None:
        resolver = GitLabRepoResolver.__new__(GitLabRepoResolver)
        resolver._config = type(  # type: ignore[attr-defined]
            "Cfg",
            (),
            {
                "metadata_service_key": "gcp_service",
                "metadata_project_key": "gcp_project",
                "metadata_env_key": "gcp_env",
                "routing_map": {},
                "routing_map_case_insensitive": True,
            },
        )()
        event = type(
            "Event",
            (),
            {
                "service": "checkout",
                "project_id": "proj-a",
                "environment": "prod",
            },
        )()
        high = ProjectDescriptor(
            id="1",
            path_with_namespace="group/high",
            default_branch="main",
            tags={"gcp_service": "checkout", "gcp_project": "proj-a", "gcp_env": "prod"},
        )
        low = ProjectDescriptor(
            id="2",
            path_with_namespace="group/low",
            default_branch="main",
            tags={"gcp_service": "search"},
        )
        high_score, _ = resolver._score_candidate(high, event)  # type: ignore[arg-type]
        low_score, _ = resolver._score_candidate(low, event)  # type: ignore[arg-type]
        self.assertGreater(high_score, low_score)


class RoutingMapResolverTests(unittest.TestCase):
    def test_resolve_uses_routing_map_with_confidence_one(self) -> None:
        from gcp_exception_dispatcher.config import GitLabConfig

        cfg = GitLabConfig(
            api_url="https://gitlab.example.com/api/v4",
            private_token="token",
            project_ids=(),
            default_base_branch="main",
            metadata_service_key="gcp_service",
            metadata_project_key="gcp_project",
            metadata_env_key="gcp_env",
            mr_target_branch="",
            fallback_comment_project_id="",
            fallback_comment_issue_iid="",
            routing_map={"checkout-api": "group/checkout"},
            routing_map_case_insensitive=True,
        )
        resolver = GitLabRepoResolver(cfg)
        event = ExceptionEvent(
            run_id="run-1",
            fingerprint="fp",
            occurred_at=datetime.now(timezone.utc),
            service="Checkout-API",
            project_id="",
            environment="",
            severity="ERROR",
            message="m",
            stacktrace="",
        )
        fake = ProjectDescriptor(
            id="99",
            path_with_namespace="group/checkout",
            default_branch="main",
            tags={},
        )
        with patch.object(GitLabRepoResolver, "_get_project", return_value=fake) as mock_get:
            result = resolver.resolve(event)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.confidence, 1.0)
        self.assertEqual(result.reason, "routing_map")
        mock_get.assert_called_once_with("group/checkout")


class ParseRoutingMapTests(unittest.TestCase):
    def test_parse_routing_map_accepts_json_object(self) -> None:
        from gcp_exception_dispatcher.config import _parse_routing_map

        m = _parse_routing_map('{"svc":"hktv/tw/koc/hktv_koc"}')
        self.assertEqual(m, {"svc": "hktv/tw/koc/hktv_koc"})

    def test_parse_routing_map_rejects_non_object(self) -> None:
        from gcp_exception_dispatcher.config import _parse_routing_map

        with self.assertRaises(ValueError):
            _parse_routing_map('["a","b"]')


class VerificationGateTests(unittest.TestCase):
    def test_verification_rejects_large_diff(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True, text=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.com"],
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Test User"],
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            )
            (repo / "a.txt").write_text("line\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True, text=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True, text=True)
            (repo / "a.txt").write_text("\n".join(f"line-{i}" for i in range(30)), encoding="utf-8")

            gate = VerificationGate(
                VerificationConfig(
                    test_command="",
                    max_changed_files=5,
                    max_changed_lines=10,
                    allow_no_tests=True,
                )
            )
            run = type(
                "Run",
                (),
                {
                    "workspace_path": str(repo),
                },
            )()
            result = gate.verify(run)  # type: ignore[arg-type]
            self.assertFalse(result.accepted)
            self.assertIn("too many changed lines", result.reason)


if __name__ == "__main__":
    unittest.main()
