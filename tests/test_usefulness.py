"""Unit tests for product usefulness scanner, focus rotation, and roadmap persistence."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
import runner
import usefulness


class TestUsefulness(unittest.TestCase):
    def test_audit_project_usefulness_detects_stubs_and_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "app.py").write_text("def foo():\n    raise NotImplementedError('todo')\n", encoding="utf-8")
            (repo / "package.json").write_text('{"scripts": {"dev": "next dev", "test": "bun test"}}', encoding="utf-8")
            spec = config.ProjectSpec(
                name="demo",
                path=repo,
                special_focus=True,
                surfaces=("web-ui",),
                description="Demo",
                usefulness_goals=("Ship real foo()",),
            )
            res = usefulness.audit_project_usefulness(spec)
            self.assertTrue(res["exists"])
            self.assertTrue(any("NotImplementedError" in s for s in res["todo_stubs"]))
            self.assertIn("npm:dev", res["entry_points"])
            self.assertIn("first_impression", res)
            self.assertFalse(res["first_impression"]["has_readme"])

    def test_select_focus_and_record_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            rpath = tpath / "roadmap.json"
            p1 = tpath / "p1"
            p2 = tpath / "p2"
            p1.mkdir()
            p2.mkdir()
            projects = {
                "p1": config.ProjectSpec(name="p1", path=p1, special_focus=True, surfaces=("cli-dx",), description="P1"),
                "p2": config.ProjectSpec(name="p2", path=p2, special_focus=False, surfaces=("cli-dx",), description="P2"),
            }
            focus = usefulness.select_focus_projects(projects, rpath, count=1)
            self.assertEqual(focus, ["p1"])

            out = usefulness.record_product_outcome(
                rpath,
                date_str="2026-12-16",
                shipped_features=[{"project": "p1", "title": "Added export", "how_to_use": "p1 export", "verification": "pytest OK"}],
                next_roadmap_items=[{"project": "p1", "title": "Add import", "impact": "Round-trip", "proposed_fix": "Add cmd"}],
                usefulness_scores={"p1": {"score": 80, "desirability_score": 85, "biggest_gap": "Needs import", "first_impression_gap": "Needs GIF"}},
                commits_by_project={"p1": [{"sha": "deadbeef", "subject": "feat: export"}]},
            )
            self.assertEqual(out["shipped_count"], 1)
            self.assertEqual(out["planned_added"], 1)
            rm = usefulness.load_roadmap(rpath)
            self.assertEqual(rm["projects"]["p1"]["desirability_score"], 85)
            self.assertEqual(rm["projects"]["p1"]["first_impression_gap"], "Needs GIF")

            # Next rotation should pick p2 since p1 was just built
            focus2 = usefulness.select_focus_projects(projects, rpath, count=1)
            self.assertEqual(focus2, ["p2"])

    def test_run_product_no_agy_dry_run_and_roadmap_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            rpath = tpath / "roadmap.json"
            demo_repo = tpath / "demo-cli"
            demo_repo.mkdir()
            fake_pool = {
                "demo-cli": config.ProjectSpec(
                    name="demo-cli",
                    path=demo_repo,
                    special_focus=False,
                    surfaces=("cli-dx",),
                    description="Demo CLI",
                )
            }
            with (
                patch.object(runner, "RUNS_DIR", tpath / "runs"),
                patch.object(runner, "REPORTS_DIR", tpath / "reports"),
                patch.object(runner, "LOGS_DIR", tpath / "logs"),
                patch.object(runner, "LOCK_PATH", tpath / "routine.lock"),
                patch.object(runner, "ROADMAP_PATH", rpath),
                patch.object(runner, "BACKLOG_PATH", tpath / "backlog.json"),
                patch.object(runner, "get_active_projects", return_value=fake_pool),
            ):
                rc = runner.main(["run", "--pass", "product", "--no-agy", "--dry-run", "--no-discord", "--projects", "demo-cli"])
                self.assertEqual(rc, 0)
                rc_rm = runner.main(["roadmap"])
                self.assertEqual(rc_rm, 0)


if __name__ == "__main__":
    unittest.main()
