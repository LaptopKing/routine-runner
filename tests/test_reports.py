"""Unit tests for structured Builder Review Markdown report generation."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from reports import (
    format_finding_one_liner,
    normalize_finding,
    render_daily_digest_md,
    render_pass_report_md,
    write_report,
)


class TestReports(unittest.TestCase):
    def test_normalize_and_format_findings(self) -> None:
        dict_f = normalize_finding(
            {
                "project": "getmynews",
                "area": "security",
                "severity": "critical",
                "journey": "/channels",
                "evidence": "Prefilled Discord webhook URL on fresh visit",
                "impact": "Anyone can read or spam the shared channel",
                "fix": "Blank dev defaults",
                "status": "open",
            }
        )
        self.assertEqual(dict_f["project"], "getmynews")
        self.assertEqual(dict_f["severity"], "critical")
        one = format_finding_one_liner(dict_f)
        self.assertIn("[CRITICAL]", one)
        self.assertIn("**getmynews**", one)
        self.assertIn("/channels", one)
        self.assertIn("-> Fix: Blank dev defaults", one)

        legacy = normalize_finding("getmynews COLD-LEAK: prefilled webhook input")
        self.assertEqual(legacy["project"], "getmynews")
        self.assertEqual(legacy["severity"], "high")

    def test_render_pass_report_and_daily_digest(self) -> None:
        rec = {
            "date": "2026-12-09",
            "pass_key": "persona-e2e",
            "pass_number": 4,
            "pass_title": "Real-World E2E & Daily Persona Attack",
            "status": "partial",
            "model": "gemini-pro-orchestrator-neon",
            "duration_s": 42.5,
            "agy_usage": {"total_tokens": 8500},
            "persona": {"name": "Morgan", "archetype": "cold_stranger", "tagline": "First-time Reddit clicker"},
            "summary": "Caught leaked /channels defaults and slow cold reader load.",
            "probes": {
                "getmynews": {
                    "passed": 2,
                    "total": 4,
                    "checks": [
                        {"name": "cold-stranger-default-leak", "passed": False, "detail": "webhook prefilled"},
                        {"name": "next-dev-boot", "passed": True, "detail": "port=3111"},
                    ],
                    "cold_stranger": {
                        "ttfcMs": 10200,
                        "stuckSpinner": True,
                        "defaultLeaks": ["prefilled Discord webhook"],
                        "channelCadences": ["daily", "weekly"],
                        "heroPromise": "Skip the noise",
                    },
                }
            },
            "findings": [
                {
                    "project": "getmynews",
                    "area": "ux",
                    "severity": "low",
                    "evidence": "Minor contrast tweak",
                    "status": "open",
                },
                {
                    "project": "getmynews",
                    "area": "security",
                    "severity": "critical",
                    "journey": "/channels",
                    "evidence": "Default webhook prefilled",
                    "impact": "Allows third-party channel spam",
                    "fix": "Return blank delivery settings on clean state",
                    "status": "open",
                },
            ],
            "fixes": ["Added skeleton cards on cold reader load"],
            "feature_and_logic_proposals": ["Add instant delivery mode or reword digest copy"],
            "followups": ["Rotate leaked dev webhook"],
            "repo_changes": {
                "getmynews": {
                    "commits": [{"sha": "abc1234", "subject": "fix(reader): add skeleton fallback", "shortstat": "2 files"}]
                }
            },
        }
        md = render_pass_report_md(rec)
        self.assertIn("# Builder Review Report", md)
        self.assertIn("Cold Stranger: `ttfcMs=10200`", md)
        self.assertIn("## Product, UX & Business-Logic Proposals", md)
        # Critical finding sorts ahead of low finding
        self.assertLess(md.index("[CRITICAL]"), md.index("[LOW]"))

        digest_md = render_daily_digest_md("2026-12-09", [rec])
        self.assertIn("# Daily Builder Review Digest — 2026-12-09", digest_md)
        self.assertIn("Pass 6 (17:30 Git Sync & Publish)", digest_md)
        self.assertIn("abc1234", digest_md)
        self.assertIn("Add instant delivery mode", digest_md)

        git_sync_rec = {
            "date": "2026-12-09",
            "pass_key": "git-sync",
            "pass_number": 6,
            "pass_title": "Git Sync & Publish (Uncommitted & Unpushed)",
            "status": "completed",
            "model": "gemini-pro-orchestrator-neon",
            "duration_s": 12.0,
            "agy_usage": {"total_tokens": 1200},
            "summary": "Committed and pushed routine-runner.",
            "git_sync": {
                "before": {
                    "routine-runner": {
                        "branch": "master",
                        "dirty_files": ["runner.py"],
                        "untracked_files": [],
                        "ahead": 1,
                        "behind": 0,
                        "diverged": False,
                        "needs_action": True,
                    }
                },
                "after": {
                    "routine-runner": {
                        "branch": "master",
                        "dirty_files": [],
                        "untracked_files": [],
                        "ahead": 0,
                        "behind": 0,
                        "diverged": False,
                        "needs_action": False,
                    }
                },
            },
        }
        gs_md = render_pass_report_md(git_sync_rec)
        self.assertIn("### Git Sync Scoreboard (Before -> After)", gs_md)
        self.assertIn("clean & synced", gs_md)

        with tempfile.TemporaryDirectory() as tmp:
            out = write_report(Path(tmp) / "sub" / "report.md", md)
            self.assertTrue(out.is_file())
            self.assertEqual(out.read_text(encoding="utf-8"), md)


if __name__ == "__main__":
    unittest.main()
