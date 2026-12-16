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
            '{"summary": "Fixed 404 test", "findings": [{"project": "getmynews", "severity": "high", "evidence": "F1"}], '
            '"fixes": ["X1"], "feature_and_logic_proposals": ["Add instant mode"], "persona_notes": ["P1"], "followups": []}\n'
            "```\n"
        )
        parsed = runner.extract_summary_json(text)
        self.assertEqual(parsed["summary"], "Fixed 404 test")
        self.assertEqual(parsed["findings"][0]["project"], "getmynews")
        self.assertEqual(parsed["fixes"], ["X1"])
        self.assertEqual(parsed["feature_and_logic_proposals"], ["Add instant mode"])

        fallback = runner.extract_summary_json("Plain text line one.\nLine two.")
        self.assertIn("Plain text line one.", fallback["summary"])
        self.assertEqual(fallback["findings"], [])
        self.assertEqual(fallback["feature_and_logic_proposals"], [])

    def test_run_no_agy_dry_run_and_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            runs_dir = tpath / "runs"
            reports_dir = tpath / "reports"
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
                patch.object(runner, "REPORTS_DIR", reports_dir),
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
                self.assertTrue(Path(saved["report_path"]).is_file())

                # Digest aggregates saved run cleanly and writes daily-builder-digest.md
                date_str = day_files[0].parent.name
                rc_dig = runner.main(["digest", "--date", date_str, "--dry-run"])
                self.assertEqual(rc_dig, 0)
                self.assertTrue((reports_dir / date_str / "daily-builder-digest.md").is_file())

    def test_run_script_anything_no_agy_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            runs_dir = tpath / "runs"
            reports_dir = tpath / "reports"
            logs_dir = tpath / "logs"
            lock_path = tpath / "routine.lock"
            fp_path = tpath / "fingerprints.json"
            ph_path = tpath / "persona_history.json"
            sa_hist = tpath / "sa" / "history.jsonl"

            fake_meas = {
                "ok": True,
                "detail": "ok",
                "report": {
                    "tokens": {"context_token_savings_pct": 95.4, "sa_est_tokens": 1200, "baseline_est_tokens": 26000},
                    "time": {"batch_speedup_x": 3.2, "sa_batch_ms": 140.0, "naive_chain_ms": 448.0},
                    "precision": {"precision_pct": 100.0, "recall_pct": 96.0, "f1_pct": 97.96, "weakest_checks": []},
                },
            }

            with (
                patch.object(runner, "RUNS_DIR", runs_dir),
                patch.object(runner, "REPORTS_DIR", reports_dir),
                patch.object(runner, "LOGS_DIR", logs_dir),
                patch.object(runner, "LOCK_PATH", lock_path),
                patch.object(runner, "FINGERPRINTS_PATH", fp_path),
                patch.object(runner, "PERSONA_HISTORY_PATH", ph_path),
                patch.object(runner, "SA_HISTORY_PATH", sa_hist),
                patch.object(runner, "run_quick_repo_tests", return_value={"ok": True, "detail": "27 passed"}),
                patch.object(runner, "run_script_anything_measure", return_value=fake_meas),
            ):
                rc = runner.main(["run", "--pass", "script-anything", "--no-agy", "--no-ab", "--dry-run"])
                self.assertEqual(rc, 0)
                day_files = list(runs_dir.glob("*/pass-script-anything.json"))
                self.assertEqual(len(day_files), 1)
                saved = json.loads(day_files[0].read_text(encoding="utf-8"))
                self.assertEqual(saved["status"], "completed")
                self.assertIn("sa_metrics", saved)
                self.assertTrue(Path(saved["report_path"]).is_file())

    def test_run_git_sync_no_agy_dry_run_and_skipped_delta(self) -> None:
        from git_safety import GitSyncStatus

        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            runs_dir = tpath / "runs"
            reports_dir = tpath / "reports"
            logs_dir = tpath / "logs"
            lock_path = tpath / "routine.lock"

            dirty_status = {
                "routine-runner": GitSyncStatus(
                    name="routine-runner",
                    path=str(tpath),
                    is_git=True,
                    branch="master",
                    detached=False,
                    remotes=("origin",),
                    upstream="origin/master",
                    ahead=1,
                    behind=0,
                    dirty_files=("runner.py",),
                    untracked_files=(),
                    unpushed_commits=({"sha": "abc1234", "subject": "feat: add git-sync"},),
                    diff_stat="1 file changed",
                    needs_action=True,
                    diverged=False,
                )
            }
            clean_status = {
                "routine-runner": GitSyncStatus(
                    name="routine-runner",
                    path=str(tpath),
                    is_git=True,
                    branch="master",
                    detached=False,
                    remotes=("origin",),
                    upstream="origin/master",
                    ahead=0,
                    behind=0,
                    dirty_files=(),
                    untracked_files=(),
                    unpushed_commits=(),
                    diff_stat="",
                    needs_action=False,
                    diverged=False,
                )
            }

            with (
                patch.object(runner, "RUNS_DIR", runs_dir),
                patch.object(runner, "REPORTS_DIR", reports_dir),
                patch.object(runner, "LOGS_DIR", logs_dir),
                patch.object(runner, "LOCK_PATH", lock_path),
                patch.object(runner, "inspect_all_git_sync", return_value=dirty_status),
            ):
                rc = runner.main(["run", "--pass", "git-sync", "--no-agy", "--dry-run", "--projects", "routine-runner"])
                self.assertEqual(rc, 0)
                saved = json.loads(next(runs_dir.glob("*/pass-git-sync.json")).read_text(encoding="utf-8"))
                self.assertEqual(saved["status"], "completed")
                self.assertIn("git_sync", saved)
                self.assertTrue(Path(saved["report_path"]).is_file())

            with (
                patch.object(runner, "RUNS_DIR", runs_dir),
                patch.object(runner, "REPORTS_DIR", reports_dir),
                patch.object(runner, "LOGS_DIR", logs_dir),
                patch.object(runner, "LOCK_PATH", lock_path),
                patch.object(runner, "inspect_all_git_sync", return_value=clean_status),
            ):
                rc_skip = runner.main(["run", "--pass", "git-sync", "--no-agy", "--dry-run", "--projects", "routine-runner"])
                self.assertEqual(rc_skip, 0)
                saved_skip = json.loads(next(runs_dir.glob("*/pass-git-sync.json")).read_text(encoding="utf-8"))
                self.assertEqual(saved_skip["status"], "skipped_delta")


if __name__ == "__main__":
    unittest.main()
