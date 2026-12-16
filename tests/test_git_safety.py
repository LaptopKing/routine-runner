"""Unit tests for git worktree snapshotting, dirty-WIP isolation, and delta skipping."""

from __future__ import annotations

import datetime as dt
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from git_safety import collect_run_changes, inspect_repo_git_sync, should_skip_repo_delta, snapshot_repo


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


class TestGitSafety(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "sample"
        self.repo.mkdir()
        _git(self.repo, "init")
        _git(self.repo, "config", "user.email", "test@example.com")
        _git(self.repo, "config", "user.name", "Tester")
        (self.repo / "tracked.txt").write_text("v1\n", encoding="utf-8")
        (self.repo / "wip.txt").write_text("base\n", encoding="utf-8")
        _git(self.repo, "add", "tracked.txt", "wip.txt")
        _git(self.repo, "commit", "-m", "initial")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_snapshot_collect_changes_and_overlap_warning(self) -> None:
        # Simulate pre-existing user WIP
        (self.repo / "wip.txt").write_text("user local edit\n", encoding="utf-8")
        (self.repo / "untracked_wip.txt").write_text("scratch\n", encoding="utf-8")

        before = {"sample": snapshot_repo("sample", self.repo)}
        self.assertEqual(before["sample"].dirty_files, ("wip.txt",))
        self.assertEqual(before["sample"].untracked_files, ("untracked_wip.txt",))

        # Safe agent commit touches only tracked.txt
        (self.repo / "tracked.txt").write_text("v2\n", encoding="utf-8")
        _git(self.repo, "add", "tracked.txt")
        _git(self.repo, "commit", "-m", "safe fix")

        projects = {"sample": SimpleNamespace(path=self.repo)}
        ch_safe = collect_run_changes(projects, before)["sample"]
        self.assertEqual(len(ch_safe.commits), 1)
        self.assertEqual(ch_safe.commits[0]["subject"], "safe fix")
        self.assertEqual(ch_safe.dirty_overlap_warning, [])

        # Unsafe commit overlapping pre-existing wip.txt triggers warning
        _git(self.repo, "add", "wip.txt")
        _git(self.repo, "commit", "-m", "oops touched wip")
        ch_warn = collect_run_changes(projects, before)["sample"]
        self.assertEqual(len(ch_warn.commits), 2)
        self.assertEqual(ch_warn.dirty_overlap_warning, ["wip.txt"])

    def test_collapsed_untracked_directory_overlap(self) -> None:
        frames_dir = self.repo / "generated_frames"
        frames_dir.mkdir()
        (frames_dir / "f001.png").write_text("img1", encoding="utf-8")
        (frames_dir / "f002.png").write_text("img2", encoding="utf-8")

        before = {"sample": snapshot_repo("sample", self.repo)}
        self.assertEqual(before["sample"].untracked_files, ("generated_frames/",))

        _git(self.repo, "add", "generated_frames/f001.png")
        _git(self.repo, "commit", "-m", "accidentally committed untracked frame")
        ch = collect_run_changes({"sample": SimpleNamespace(path=self.repo)}, before)["sample"]
        self.assertEqual(ch.dirty_overlap_warning, ["generated_frames/f001.png"])

    def test_delta_skip_logic(self) -> None:
        snap = snapshot_repo("sample", self.repo)
        now = dt.datetime(2026, 12, 8, 12, 0, tzinfo=dt.timezone.utc)
        db = {
            "audit": {
                "sample": {
                    "fingerprint": snap.fingerprint,
                    "clean": True,
                    "checked_at": (now - dt.timedelta(days=2)).isoformat(),
                }
            }
        }
        skip, _ = should_skip_repo_delta("sample", "audit", snap.fingerprint, db, phase1_ok=True, max_skip_days=7, now=now)
        self.assertTrue(skip)

        skip_fail, _ = should_skip_repo_delta("sample", "audit", snap.fingerprint, db, phase1_ok=False, max_skip_days=7, now=now)
        self.assertFalse(skip_fail)

        skip_changed, _ = should_skip_repo_delta("sample", "audit", "different-fp", db, phase1_ok=True, max_skip_days=7, now=now)
        self.assertFalse(skip_changed)

        db["audit"]["sample"]["checked_at"] = (now - dt.timedelta(days=8)).isoformat()
        skip_old, _ = should_skip_repo_delta("sample", "audit", snap.fingerprint, db, phase1_ok=True, max_skip_days=7, now=now)
        self.assertFalse(skip_old)

    def test_inspect_repo_git_sync_states(self) -> None:
        # 1. No upstream yet
        st_no_up = inspect_repo_git_sync("sample", self.repo)
        self.assertTrue(st_no_up.is_git)
        self.assertEqual(st_no_up.upstream, "")

        # 2. Add bare remote and push -> clean & synced
        bare = Path(self.tmp.name) / "origin.git"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True, text=True)
        _git(self.repo, "remote", "add", "origin", str(bare))
        branch = inspect_repo_git_sync("sample", self.repo).branch
        _git(self.repo, "push", "-u", "origin", branch)

        st_clean = inspect_repo_git_sync("sample", self.repo)
        self.assertFalse(st_clean.needs_action)
        self.assertEqual(st_clean.ahead, 0)
        self.assertEqual(st_clean.behind, 0)

        # 3. Dirty + untracked
        (self.repo / "tracked.txt").write_text("v2\n", encoding="utf-8")
        (self.repo / "new_file.txt").write_text("hi\n", encoding="utf-8")
        st_dirty = inspect_repo_git_sync("sample", self.repo)
        self.assertTrue(st_dirty.needs_action)
        self.assertEqual(st_dirty.dirty_files, ("tracked.txt",))
        self.assertEqual(st_dirty.untracked_files, ("new_file.txt",))

        # 4. Commit -> ahead=1
        _git(self.repo, "add", "tracked.txt", "new_file.txt")
        _git(self.repo, "commit", "-m", "local commit")
        st_ahead = inspect_repo_git_sync("sample", self.repo)
        self.assertTrue(st_ahead.needs_action)
        self.assertEqual(st_ahead.ahead, 1)
        self.assertEqual(len(st_ahead.unpushed_commits), 1)

        # 5. Diverged (clone, commit & push to bare, then fetch)
        clone_dir = Path(self.tmp.name) / "other"
        subprocess.run(["git", "clone", str(bare), str(clone_dir)], check=True, capture_output=True, text=True)
        _git(clone_dir, "config", "user.email", "other@example.com")
        _git(clone_dir, "config", "user.name", "Other")
        (clone_dir / "other.txt").write_text("remote\n", encoding="utf-8")
        _git(clone_dir, "add", "other.txt")
        _git(clone_dir, "commit", "-m", "remote commit")
        _git(clone_dir, "push", "origin", branch)

        st_div = inspect_repo_git_sync("sample", self.repo, fetch=True)
        self.assertTrue(st_div.diverged)
        self.assertEqual(st_div.ahead, 1)
        self.assertEqual(st_div.behind, 1)


if __name__ == "__main__":
    unittest.main()
