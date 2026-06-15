from __future__ import annotations

import unittest

from gcp_exception_dispatcher.triage import parse_triage_response_json


class ParseTriageJsonTests(unittest.TestCase):
    def test_parses_raw_json(self) -> None:
        data = parse_triage_response_json('{"action":"notify","category":"iam","reason":"secret denied"}')
        self.assertIsNotNone(data)
        assert data is not None
        self.assertEqual(data["action"], "notify")

    def test_parses_last_line_json(self) -> None:
        text = "Classifying...\n\n{\"action\":\"code_fix\",\"category\":\"app_bug\",\"reason\":\"npe\"}"
        data = parse_triage_response_json(text)
        self.assertIsNotNone(data)
        assert data is not None
        self.assertEqual(data["action"], "code_fix")


if __name__ == "__main__":
    unittest.main()
