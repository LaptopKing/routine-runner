"""Unit tests for runner orchestration, JSON summary parsing, and digest aggregation."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import runner


class TestRunner(unittest.TestCase):
    def test_extract_summary_json_fenced_and_fallback(self) -> None:
        text = (
            "Here is what I checked.\n"
            "```json\n"
            '{"summary": "Fixed 404 test", "findings": ["F1"], "fixes": ["X1"], "persona_notes": ["P1"], "followups": []}\n'
            "```\n"
        )
        parsed = runner.extract_summary_json(text)
        self.assertEqual(parsed["summary"], "Fixed 404 test")
        self.assertEqual(parsed["findings"], ["F1"])
        self.assertEqual(parsed["fixes"], ["X1"])

        fallback = runner.extract_summary_json("Plain text line one.\nLine two.")
        self.assertIn("Plain text line one.", fallback["summary"])
        self.assertEqual(fallback["findings"], [])

    def test_run_no_agy_dry_run_and_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            runs_dir = tpath / "runs"
            logs_dir = tpath / "logs"
            lock_path = tpath / "routine.lock"
            fp_path = tpath / "fingerprints.json"
            ph_path = tpath / "persona_history.json"

            fake_probe = {
                "code-audit": {
                    "project": "code-audit",
                    "ok": True,
                    "passed": 5,
                    "total": 5,
                    "checks": [{"name": "unittest-suite", "passed": True, "detail": "OK"}],
                    "notes": [],
                    "screenshots": [],
                }
            }

            with (
                patch.object(runner, "RUNS_DIR", runs_dir),
                patch.object(runner, "LOGS_DIR", logs_dir),
                patch.object(runner, "LOCK_PATH", lock_path),
                patch.object(runner, "FINGERPRINTS_PATH", fp_path),
                patch.object(runner, "PERSONA_HISTORY_PATH", ph_path),
                patch.object(runner, "run_all_e2e_probes", return_value=fake_probe),
            ):
                rc = runner.main(
                    ["run", "--pass", "persona-e2e", "--no-agy", "--dry-run", "--projects", "code-audit"]
                )
                self.assertEqual(rc, 0)
                day_files = list(runs_dir.glob("*/pass-persona-e2e.json"))
                self.assertEqual(len(day_files), 1)
                saved = json.loads(day_files[0].read_text(encoding="utf-8"))
                self.assertEqual(saved["status"], "completed")
                self.assertIsNotNone(saved["persona"])

                # Digest aggregates saved run cleanly
                date_str = day_files[0].parent.name
                rc_dig = runner.main(["digest", "--date", date_str, "--dry-run"])
                self.assertEqual(rc_dig, 0)


if __name__ == "__main__":
    unittest.main()
