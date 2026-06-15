from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from gcp_exception_dispatcher.cursor_session_adapter import run_cursor_session


class CursorSessionAdapterTests(unittest.TestCase):
    def test_reads_runner_output_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td) / "session"
            output_path = workspace / "session_output.json"

            def _fake_run(*args, **kwargs):  # type: ignore[no-untyped-def]
                workspace.mkdir(parents=True, exist_ok=True)
                output_path.write_text(
                    json.dumps(
                        {
                            "status": "finished",
                            "agent_id": "agent-1",
                            "sdk_run_id": "run-1",
                            "assistant_text": "ok",
                        }
                    ),
                    encoding="utf-8",
                )
                return CompletedProcess(args=["node"], returncode=0, stdout="runner ok", stderr="")

            with patch("gcp_exception_dispatcher.cursor_session_adapter.run_argv", side_effect=_fake_run):
                result = run_cursor_session(
                    runner_command="node runner.js",
                    workspace=workspace,
                    mode="triage",
                    run_id="run-x",
                    cwd=Path(td),
                    prompt="hello",
                    timeout_seconds=10,
                )
            self.assertEqual(result.status, "finished")
            self.assertEqual(result.agent_id, "agent-1")
            self.assertEqual(result.run_id, "run-1")
            self.assertEqual(result.response_text, "ok")


if __name__ == "__main__":
    unittest.main()
