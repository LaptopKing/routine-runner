"""Unit tests for closed-loop autonomous backlog store."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import backlog


class TestBacklog(unittest.TestCase):
    def test_ingest_dedup_select_and_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bpath = Path(tmp) / "backlog.json"
            rec = {
                "pass_key": "audit",
                "status": "partial",
                "findings": [
                    {
                        "project": "demo-app",
                        "severity": "high",
                        "journey": "sanitizer",
                        "evidence": "Missing token regex",
                        "fix": "Add token regex",
                        "status": "open",
                    },
                    {
                        "project": "demo-web",
                        "severity": "med",
                        "journey": "privacy",
                        "evidence": "Fixed disclosure",
                        "fix": "Updated privacy page",
                        "status": "fixed",
                    },
                ],
                "followups": ["demo-cli: clean up tmp/"],
                "feature_and_logic_proposals": ["demo-app: route search through daemon"],
            }
            res1 = backlog.ingest_run_record(bpath, rec)
            self.assertEqual(res1["added"], 3)

            # Re-ingesting same record does not duplicate
            res2 = backlog.ingest_run_record(bpath, rec)
            self.assertEqual(res2["added"], 0)

            batch = backlog.select_next_batch(bpath, max_items=2, special_focus_projects={"demo-app"})
            self.assertEqual(len(batch), 2)
            finding_item = next(it for it in batch if it["kind"] == "finding")
            self.assertEqual(finding_item["project"], "demo-app")

            out = backlog.apply_batch_results(
                bpath,
                [finding_item["id"]],
                [{"id": finding_item["id"], "status": "done", "note": "Implemented"}],
                commits_by_project={"demo-app": [{"sha": "abc1234", "subject": "fix"}]},
            )
            self.assertEqual(out["done"], 1)

            summary = backlog.summarize_backlog(bpath)
            self.assertEqual(summary["by_status"].get("done"), 1)
            self.assertEqual(summary["by_status"].get("open"), 2)

    def test_self_heal_and_max_attempts_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bpath = Path(tmp) / "backlog.json"
            item = backlog.record_self_heal_item(bpath, title="Probe crashed", evidence="KeyError: foo")
            item_id = item["id"]
            for _ in range(3):
                backlog.apply_batch_results(bpath, [item_id], [{"id": item_id, "status": "open", "note": "still failing"}])
            data = backlog.load_backlog(bpath)
            self.assertEqual(data["items"][0]["status"], "blocked")

    def test_seed_from_recent_runs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            bpath = tpath / "backlog.json"
            rdir = tpath / "runs" / "2026-12-16"
            rdir.mkdir(parents=True)
            (rdir / "pass-audit.json").write_text(
                json.dumps({"pass_key": "audit", "status": "failed", "error": "boom"}),
                encoding="utf-8",
            )
            seeded = backlog.seed_from_recent_runs(bpath, tpath / "runs", days=2)
            self.assertEqual(seeded["added"], 1)


    def test_value_balanced_selection_and_prune(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bpath = Path(tmp) / "backlog.json"
            rec = {
                "pass_key": "persona-e2e",
                "status": "partial",
                "findings": [
                    {"project": "demo-web", "severity": "high", "evidence": "demo-web /today (desktop) failedReq: 404 https://example.com/favicon.ico?v=1", "status": "open"},
                    {"project": "demo-web", "severity": "high", "evidence": "demo-web /today (mobile) failedReq: 404 https://example.com/favicon.ico?v=2", "status": "open"},
                ],
                "next_roadmap_items": [
                    {"project": "demo-app", "title": "Warm daemon search", "impact": "Sub-second recall", "proposed_fix": "Route via daemon"}
                ],
            }
            res = backlog.ingest_run_record(bpath, rec)
            # Both desktop/mobile favicon404s collapse into 1, 1 feature added
            self.assertEqual(res["added"], 2)

            batch = backlog.select_next_batch(bpath, max_items=2)
            self.assertEqual(len(batch), 2)
            self.assertTrue(any(it["kind"] == "feature" for it in batch))

    def test_quota_error_skipped_and_partial_or_retired_self_heal_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bpath = Path(tmp) / "backlog.json"
            quota_rec = {
                "pass_key": "persona-e2e",
                "status": "failed",
                "error": "agy status=ERROR: RESOURCE_EXHAUSTED (code 429): Individual quota reached.",
            }
            res_q = backlog.ingest_run_record(bpath, quota_rec)
            self.assertEqual(res_q["added"], 0)

            backlog.record_self_heal_item(
                bpath,
                title="Pass `persona-e2e` failed: agy status=ERROR",
                evidence="agy status=ERROR",
                source_pass="persona-e2e",
            )
            backlog.record_self_heal_item(
                bpath,
                title="Pass `script-anything` failed: agy status=ERROR",
                evidence="agy status=ERROR",
                source_pass="script-anything",
            )
            res_partial = backlog.ingest_run_record(
                bpath,
                {"pass_key": "persona-e2e", "status": "partial", "error": ""},
            )
            self.assertEqual(res_partial["closed"], 1)

            pruned = backlog.prune_backlog(bpath, active_passes={"persona-e2e", "audit"})
            self.assertEqual(pruned["closed"], 1)

            # Default active_passes (from PASS_SPECS) also closes retired passes
            backlog.record_self_heal_item(
                bpath,
                title="Pass `script-anything` failed: Before benchmark failed",
                evidence="No such file or directory",
                source_pass="script-anything",
            )
            pruned_default = backlog.prune_backlog(bpath)
            self.assertEqual(pruned_default["closed"], 1)


if __name__ == "__main__":
    unittest.main()
