from __future__ import annotations

import unittest
from unittest.mock import patch

from gcp_exception_dispatcher.subprocess_util import resolve_command_argv


class SubprocessUtilTests(unittest.TestCase):
    def test_resolve_replaces_bare_executable(self) -> None:
        with patch("gcp_exception_dispatcher.subprocess_util.shutil.which", return_value=r"C:\cursor-agent\agent.cmd"):
            self.assertEqual(
                resolve_command_argv(["agent", "-p"]),
                [r"C:\cursor-agent\agent.cmd", "-p"],
            )

    def test_resolve_leaves_command_unchanged_when_not_on_path(self) -> None:
        with patch("gcp_exception_dispatcher.subprocess_util.shutil.which", return_value=None):
            self.assertEqual(resolve_command_argv(["missing-cmd"]), ["missing-cmd"])

    def test_resolve_empty_command(self) -> None:
        self.assertEqual(resolve_command_argv([]), [])


if __name__ == "__main__":
    unittest.main()
