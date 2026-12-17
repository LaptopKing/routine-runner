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
            '{"summary": "Fixed 404 test", "findings": [{"project": "demo-web", "severity": "high", "evidence": "F1"}], '
            '"fixes": ["X1"], "feature_and_logic_proposals": ["Add instant mode"], "persona_notes": ["P1"], "followups": []}\n'
            "```\n"
        )
        parsed = runner.extract_summary_json(text)
        self.assertEqual(parsed["summary"], "Fixed 404 test")
        self.assertEqual(parsed["findings"][0]["project"], "demo-web")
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
            demo_repo = tpath / "demo-app"
            demo_repo.mkdir()

            fake_probe = {
                "demo-app": {
                    "project": "demo-app",
                    "ok": True,
                    "passed": 5,
                    "total": 5,
                    "checks": [{"name": "unittest-suite", "passed": True, "detail": "OK"}],
                    "notes": [],
                    "screenshots": [],
                }
            }
            from config import ProjectSpec
            fake_pool = {
                "demo-app": ProjectSpec(
                    name="demo-app",
                    path=demo_repo,
                    special_focus=False,
                    surfaces=("cli-dx",),
                    description="Demo",
                )
            }

            with (
                patch.object(runner, "RUNS_DIR", runs_dir),
                patch.object(runner, "REPORTS_DIR", reports_dir),
                patch.object(runner, "LOGS_DIR", logs_dir),
                patch.object(runner, "LOCK_PATH", lock_path),
                patch.object(runner, "FINGERPRINTS_PATH", fp_path),
                patch.object(runner, "PERSONA_HISTORY_PATH", ph_path),
                patch.object(runner, "get_active_projects", return_value=fake_pool),
                patch.object(runner, "run_all_e2e_probes", return_value=fake_probe),
            ):
                rc = runner.main(
                    ["run", "--pass", "persona-e2e", "--no-agy", "--dry-run", "--projects", "demo-app"]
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


    def test_invoke_agy_unattended_flags_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "agy.log"
            calls: list[list[str]] = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                if len(calls) == 1:
                    return type("P", (), {"returncode": 1, "stdout": "", "stderr": "rate limit"})()
                out = json.dumps({"status": "SUCCESS", "response": '{"summary":"ok"}', "usage": {"total_tokens": 10}})
                return type("P", (), {"returncode": 0, "stdout": out, "stderr": ""})()

            with (
                patch.object(runner.subprocess, "run", side_effect=fake_run),
                patch.object(runner.time, "sleep"),
            ):
                res = runner.invoke_agy(
                    prompt="test",
                    active_paths=[Path(tmp)],
                    timeout_s=60,
                    log_path=log_path,
                )
            self.assertTrue(res["ok"])
            self.assertEqual(res["attempts"], 2)
            self.assertIn("--mode", calls[0])
            self.assertEqual(calls[0][calls[0].index("--mode") + 1], runner.AGY_EXECUTION_MODE)
            if runner.AGY_SKIP_PERMISSIONS:
                self.assertIn("--dangerously-skip-permissions", calls[0])

    def test_run_autonomous_no_agy_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            bpath = tpath / "backlog.json"
            with (
                patch.object(runner, "RUNS_DIR", tpath / "runs"),
                patch.object(runner, "REPORTS_DIR", tpath / "reports"),
                patch.object(runner, "LOGS_DIR", tpath / "logs"),
                patch.object(runner, "LOCK_PATH", tpath / "routine.lock"),
                patch.object(runner, "BACKLOG_PATH", bpath),
            ):
                rc = runner.main(["run", "--pass", "autonomous", "--no-agy", "--dry-run"])
                self.assertEqual(rc, 0)


    def test_init_command_generates_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            ws = tpath / "workspace"
            (ws / "alpha-app" / ".git").mkdir(parents=True)
            cfg_path = tpath / "routine.config.json"
            with patch.dict("os.environ", {"ROUTINE_CONFIG": str(cfg_path)}):
                rc = runner.main(["init", "--projects-root", str(ws)])
            self.assertEqual(rc, 0)
            self.assertTrue(cfg_path.is_file())
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertIn("alpha-app", cfg["projects"])

    def test_run_agy_preserves_envelope_error_detail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "agy.log"
            fake_proc = runner.subprocess.CompletedProcess(
                args=["agy"],
                returncode=3,
                stdout=json.dumps({
                    "status": "ERROR",
                    "error": "Individual quota reached. Resets in 6h.",
                    "duration_seconds": 0.4,
                }),
                stderr="",
            )
            with (
                patch.object(runner.subprocess, "run", return_value=fake_proc),
                patch.object(runner, "AGY_FALLBACK_MODELS", ()),
            ):
                res = runner.invoke_agy(prompt="hello", active_paths=[], timeout_s=60, log_path=log_path)
            self.assertFalse(res["ok"])
            self.assertIn("agy status=ERROR: Individual quota reached", res["error"])

    def test_cmd_daemon_invokes_pass_in_subprocess(self) -> None:
        captured: dict[str, object] = {}

        def _fake_loop(**kwargs):
            fn = kwargs["run_pass_fn"]
            captured["rc"] = fn("audit", projects="demo-app", dry_run=True, no_discord=True)
            return 0

        fake_proc = runner.subprocess.CompletedProcess(args=["python3"], returncode=7)
        args = runner.argparse.Namespace(
            poll_seconds=60,
            once=True,
            dry_run=True,
            no_discord=True,
            max_daily_tokens=1000,
            cooldown_minutes=30,
        )
        with (
            patch.object(runner, "ensure_runtime_dirs"),
            patch.object(runner, "run_daemon_loop", side_effect=_fake_loop),
            patch.object(runner.subprocess, "run", return_value=fake_proc) as mock_run,
        ):
            rc = runner.cmd_daemon(args)

        self.assertEqual(rc, 0)
        self.assertEqual(captured["rc"], 7)
        expected_cmd = [
            runner.sys.executable,
            str(Path(runner.__file__).resolve()),
            "run",
            "--pass",
            "audit",
            "--projects",
            "demo-app",
            "--dry-run",
            "--no-discord",
        ]
        mock_run.assert_called_once_with(expected_cmd, cwd=str(Path(runner.__file__).resolve().parent))


if __name__ == "__main__":
    unittest.main()
