"""Unit tests for autonomy daemon, project discovery, safe_auto_push, and service restarts."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import autonomy
import config
import git_safety


class TestAutonomy(unittest.TestCase):
    def test_discover_projects_filters_missing_and_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "active-repo" / ".git").mkdir(parents=True)
            (root / "excluded-repo" / ".git").mkdir(parents=True)
            cfg_path = root / "routine.config.json"
            cfg_path.write_text(json.dumps({"exclude": ["excluded-repo"]}), encoding="utf-8")
            with patch.object(config, "_is_repo_recently_active", return_value=True):
                found = config.discover_projects(
                    projects_root=root,
                    include_routine_runner=False,
                    runner_config_path=cfg_path,
                )
            self.assertIn("active-repo", found)
            self.assertNotIn("excluded-repo", found)

    def test_safe_auto_push_skips_diverged_and_detached(self) -> None:
        diverged = git_safety.GitSyncStatus(
            name="x", path="/tmp/x", is_git=True, branch="main", detached=False,
            remotes=("origin",), upstream="origin/main", ahead=1, behind=2,
            dirty_files=(), untracked_files=(), unpushed_commits=(), diff_stat="",
            needs_action=True, diverged=True,
        )
        with patch.object(git_safety, "inspect_repo_git_sync", return_value=diverged):
            res = git_safety.safe_auto_push(Path("/tmp/x"))
        self.assertFalse(res["pushed"])
        self.assertIn("diverged", res["reason"])

        ahead_clean = git_safety.GitSyncStatus(
            name="x", path="/tmp/x", is_git=True, branch="main", detached=False,
            remotes=("origin",), upstream="origin/main", ahead=1, behind=0,
            dirty_files=(), untracked_files=(), unpushed_commits=(), diff_stat="",
            needs_action=True, diverged=False,
        )
        with (
            patch.object(git_safety, "inspect_repo_git_sync", return_value=ahead_clean),
            patch.object(git_safety, "_git", return_value=subprocess.CompletedProcess(["git"], 0, "", "")),
        ):
            res_ok = git_safety.safe_auto_push(Path("/tmp/x"))
        self.assertTrue(res_ok["pushed"])

    def test_restart_affected_services_mocked(self) -> None:
        rc = git_safety.RepoChanges(name="demo-svc", commits=[{"sha": "abc", "subject": "fix", "shortstat": "1 file"}])

        def fake_cmd(cmd: list[str], timeout: int = 20) -> subprocess.CompletedProcess[str]:
            if "is-active" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "active\n", "")
            if "restart" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if "journalctl" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "Started demo-svc\n", "")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with (
            patch.object(autonomy.time, "sleep"),
            patch.object(autonomy, "get_project_services", return_value={"demo-svc": ("demo-svc.service",)}),
        ):
            res = autonomy.restart_affected_services({"demo-svc": rc}, dry_run=False, run_cmd_fn=fake_cmd)
        self.assertEqual(len(res), 1)
        self.assertTrue(res[0]["ok"])
        self.assertTrue(res[0]["restarted"])

    def test_run_daemon_tick_budget_pause(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            runs_dir = tpath / "runs"
            today = autonomy.dt.date.today().isoformat()
            (runs_dir / today).mkdir(parents=True)
            (runs_dir / today / "pass-audit.json").write_text(
                json.dumps({"agy_usage": {"total_tokens": 2000000}}),
                encoding="utf-8",
            )
            called = []
            res = autonomy.run_daemon_tick(
                run_pass_fn=lambda *a, **kw: called.append(a) or 0,
                dry_run=True,
                no_discord=True,
                max_daily_tokens=1000000,
                state_path=tpath / "state.json",
                backlog_path=tpath / "backlog.json",
                runs_dir=runs_dir,
            )
            self.assertEqual(res["action"], "budget_paused")
            self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
