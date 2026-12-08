"""Unit tests for the daily rotating adversarial Persona engine."""

from __future__ import annotations

import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from personas import (
    PERSONA_DECK,
    format_persona_brief,
    get_recent_persona_history,
    record_persona_findings,
    select_daily_persona,
)


class TestPersonas(unittest.TestCase):
    def test_deck_has_20_unique_personas(self) -> None:
        self.assertGreaterEqual(len(PERSONA_DECK), 20)
        ids = [p["id"] for p in PERSONA_DECK]
        self.assertEqual(len(ids), len(set(ids)))
        for p in PERSONA_DECK:
            for key in ("name", "archetype", "probe_mode", "tagline", "ui_attacks", "ux_attacks", "dx_attacks", "project_missions"):
                self.assertTrue(p.get(key), f"Missing {key} in {p['id']}")
            self.assertIn("script-anything", p["project_missions"])
            self.assertIn("code-legal", p["project_missions"])

    def test_full_cycle_non_repeating_and_same_day_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "persona_history.json"
            rng = random.Random(42)

            p_day1_a = select_daily_persona(state_path, date_str="2026-12-01", rng=rng)
            p_day1_b = select_daily_persona(state_path, date_str="2026-12-01", rng=rng)
            self.assertEqual(p_day1_a["id"], p_day1_b["id"])

            picked_ids = [p_day1_a["id"]]
            for day_idx in range(2, len(PERSONA_DECK) + 1):
                date_str = f"2026-12-{day_idx:02d}"
                chosen = select_daily_persona(state_path, date_str=date_str, rng=rng)
                picked_ids.append(chosen["id"])

            self.assertEqual(len(picked_ids), len(PERSONA_DECK))
            self.assertEqual(len(set(picked_ids)), len(PERSONA_DECK))

            # force_new rotates to a different persona for the same date
            rotated = select_daily_persona(state_path, date_str="2026-12-01", force_new=True, rng=rng)
            self.assertNotEqual(rotated["id"], p_day1_a["id"])

    def test_record_findings_and_format_brief(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "persona_history.json"
            p1 = select_daily_persona(state_path, date_str="2026-12-01", rng=random.Random(1))
            record_persona_findings(state_path, "2026-12-01", p1["id"], ["Caught overflow on mobile /today"])
            p2 = select_daily_persona(state_path, date_str="2026-12-02", rng=random.Random(1))
            recent = get_recent_persona_history(state_path, limit=5, exclude_date="2026-12-02")
            self.assertEqual(len(recent), 1)
            brief = format_persona_brief(p2, recent)
            self.assertIn(p2["name"], brief)
            self.assertIn("Caught overflow on mobile /today", brief)


if __name__ == "__main__":
    unittest.main()
