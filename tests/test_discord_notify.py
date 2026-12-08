"""Unit tests for Discord embed sanitization, 429 rate-limit backoff, and formatting."""

from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from discord_notify import (
    COLOR_AMBER,
    COLOR_GREEN,
    COLOR_RED,
    DiscordConfig,
    build_daily_rollup_embed,
    build_pass_embed,
    sanitize_embed,
    send_discord_embed,
)


class _FakeResp:
    def __init__(self, status: int = 200, body: str = "{}") -> None:
        self.status = status
        self._body = body

    def read(self) -> bytes:
        return self._body.encode("utf-8")

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *args: object) -> None:
        return None


class TestDiscordNotify(unittest.TestCase):
    def test_sanitize_embed_enforces_discord_limits(self) -> None:
        huge = {
            "title": "T" * 400,
            "description": "D" * 4500,
            "fields": [{"name": f"N{i}" * 150, "value": "V" * 1300} for i in range(30)],
            "footer": {"text": "F" * 2200},
        }
        clean = sanitize_embed(huge)
        self.assertLessEqual(len(clean["title"]), 256)
        self.assertLessEqual(len(clean["description"]), 4096)
        self.assertLessEqual(len(clean["footer"]["text"]), 2048)
        self.assertLessEqual(len(clean["fields"]), 25)
        for f in clean["fields"]:
            self.assertLessEqual(len(f["name"]), 256)
            self.assertLessEqual(len(f["value"]), 1024)
        total_chars = (
            len(clean["title"])
            + len(clean["description"])
            + len(clean["footer"]["text"])
            + sum(len(f["name"]) + len(f["value"]) for f in clean["fields"])
        )
        self.assertLessEqual(total_chars, 5800)

    def test_429_rate_limit_retries_then_succeeds(self) -> None:
        calls = {"n": 0}

        def fake_urlopen(req: object, timeout: int = 15) -> _FakeResp:
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.HTTPError(
                    url="https://discord.com/api/v10/channels/1/messages",
                    code=429,
                    msg="Too Many Requests",
                    hdrs={"Retry-After": "0.1"},
                    fp=io.BytesIO(json.dumps({"retry_after": 0.1}).encode("utf-8")),
                )
            return _FakeResp(status=200)

        cfg = DiscordConfig(mode="bot", bot_token="fake-token", channel_id="12345", source="test")
        with patch("discord_notify.time.sleep") as mock_sleep:
            res = send_discord_embed({"title": "hi"}, config=cfg, urlopen_fn=fake_urlopen)
        self.assertTrue(res["ok"])
        self.assertEqual(calls["n"], 2)
        mock_sleep.assert_called_once()

    def test_pass_embed_and_daily_rollup(self) -> None:
        rec1 = {
            "date": "2026-12-08",
            "pass_key": "audit",
            "pass_number": 1,
            "pass_title": "Security & Maintenance",
            "status": "skipped_delta",
            "skipped_repos": {"cephalo": "unchanged & clean (1.0d ago)"},
            "repo_changes": {},
            "agy_usage": {},
            "duration_s": 2.4,
            "model": "gemini-pro-orchestrator-neon",
        }
        e1 = build_pass_embed(rec1)
        self.assertEqual(e1["color"], COLOR_GREEN)

        rec4 = {
            "date": "2026-12-08",
            "pass_key": "persona-e2e",
            "pass_number": 4,
            "pass_title": "Real-World E2E & Daily Persona Attack",
            "status": "completed",
            "persona": {"id": "k", "name": "Morgan", "archetype": "accessibility", "tagline": "No mouse"},
            "probes": {"getmynews": {"ok": True, "passed": 4, "total": 4}},
            "findings": ["Fixed missing aria-label"],
            "fixes": ["Added aria-label"],
            "repo_changes": {"getmynews": {"commits": [{"sha": "abc1234", "subject": "fix(a11y): label", "shortstat": "1 file changed"}]}},
            "agy_usage": {"total_tokens": 12400},
            "duration_s": 91.2,
            "model": "gemini-pro-orchestrator-neon",
        }
        e4 = build_pass_embed(rec4)
        self.assertEqual(e4["color"], COLOR_GREEN)
        self.assertIn("Orchestrator (Neon)", e4["footer"]["text"])

        # Daily rollup flags missing passes as Amber, failed pass as Red
        rollup_partial = build_daily_rollup_embed("2026-12-08", [rec1, rec4])
        self.assertEqual(rollup_partial["color"], COLOR_AMBER)

        rec_fail = {**rec1, "pass_key": "perf", "status": "failed"}
        rollup_fail = build_daily_rollup_embed("2026-12-08", [rec1, rec_fail, rec4])
        self.assertEqual(rollup_fail["color"], COLOR_RED)


if __name__ == "__main__":
    unittest.main()
