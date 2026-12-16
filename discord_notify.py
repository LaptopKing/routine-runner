"""Discord REST & Webhook notifier with strict embed truncation and 429 rate-limit backoff."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from config import ANVIL_ENV_PATH, ENV_PATH, PASS_SPECS, PRIORITY_PROJECTS, load_dotenv_file
from reports import format_finding_one_liner

DISCORD_API_BASE = "https://discord.com/api/v10"

COLOR_GREEN = 0x2ECC71
COLOR_BLUE = 0x3498DB
COLOR_AMBER = 0xF39C12
COLOR_RED = 0xE74C3C


@dataclass(frozen=True)
class DiscordConfig:
    """Resolved Discord delivery target (webhook or bot channel)."""

    mode: str  # "webhook" | "bot" | "none"
    webhook_url: str = ""
    bot_token: str = ""
    channel_id: str = ""
    source: str = ""


def resolve_discord_config() -> DiscordConfig:
    """Resolve Discord credentials from environment, routine-runner/.env, or anvil/.env."""
    local_env = load_dotenv_file(ENV_PATH)
    anvil_env = load_dotenv_file(ANVIL_ENV_PATH)

    def _get(key: str) -> str:
        return (os.environ.get(key) or local_env.get(key) or "").strip()

    webhook = _get("ROUTINE_DISCORD_WEBHOOK_URL")
    if webhook:
        return DiscordConfig(mode="webhook", webhook_url=webhook, source="ROUTINE_DISCORD_WEBHOOK_URL")

    bot_token = _get("ROUTINE_DISCORD_BOT_TOKEN") or _get("DISCORD_BOT_TOKEN") or anvil_env.get("DISCORD_BOT_TOKEN", "").strip()
    channel_id = (
        _get("ROUTINE_DISCORD_CHANNEL_ID")
        or _get("WORK_LOG_CHANNEL_ID")
        or anvil_env.get("WORK_LOG_CHANNEL_ID", "").strip()
    )
    if bot_token and channel_id:
        src = "routine-runner/.env" if (_get("ROUTINE_DISCORD_BOT_TOKEN") or _get("ROUTINE_DISCORD_CHANNEL_ID")) else "anvil/.env (#work-log)"
        return DiscordConfig(mode="bot", bot_token=bot_token, channel_id=channel_id, source=src)

    return DiscordConfig(mode="none", source="unconfigured")


def truncate(text: str, limit: int) -> str:
    """Truncate text cleanly to at most `limit` characters."""
    s = str(text or "")
    if limit <= 0:
        return ""
    if len(s) <= limit:
        return s
    if limit <= 3:
        return s[:limit]
    return s[: limit - 1].rstrip() + "…"


def _embed_char_count(embed: dict[str, Any]) -> int:
    total = len(str(embed.get("title", ""))) + len(str(embed.get("description", "")))
    footer = embed.get("footer") or {}
    total += len(str(footer.get("text", "")))
    for f in embed.get("fields") or []:
        total += len(str(f.get("name", ""))) + len(str(f.get("value", "")))
    return total


def sanitize_embed(embed: dict[str, Any]) -> dict[str, Any]:
    """Enforce Discord API embed character and field count limits."""
    clean: dict[str, Any] = {}
    if "title" in embed and embed["title"]:
        clean["title"] = truncate(str(embed["title"]), 256)
    if "description" in embed and embed["description"]:
        clean["description"] = truncate(str(embed["description"]), 4096)
    if "color" in embed and embed["color"] is not None:
        clean["color"] = int(embed["color"])
    if "timestamp" in embed and embed["timestamp"]:
        clean["timestamp"] = str(embed["timestamp"])
    if "footer" in embed and isinstance(embed["footer"], dict) and embed["footer"].get("text"):
        clean["footer"] = {"text": truncate(str(embed["footer"]["text"]), 2048)}

    fields: list[dict[str, Any]] = []
    for raw_field in (embed.get("fields") or [])[:25]:
        name = truncate(str(raw_field.get("name") or "Info"), 256) or "Info"
        value = truncate(str(raw_field.get("value") or "-"), 1024) or "-"
        fields.append({"name": name, "value": value, "inline": bool(raw_field.get("inline", False))})
    if fields:
        clean["fields"] = fields

    # Enforce total embed budget <= 5800 chars (Discord hard max is 6000)
    while _embed_char_count(clean) > 5800 and clean.get("fields"):
        longest_idx = max(range(len(clean["fields"])), key=lambda idx: len(clean["fields"][idx]["value"]))
        cur_val = clean["fields"][longest_idx]["value"]
        if len(cur_val) > 120:
            clean["fields"][longest_idx]["value"] = truncate(cur_val, max(80, len(cur_val) // 2))
        else:
            clean["fields"].pop()

    if _embed_char_count(clean) > 5800 and "description" in clean:
        excess = _embed_char_count(clean) - 5800
        clean["description"] = truncate(clean["description"], max(100, len(clean["description"]) - excess - 10))

    return clean


def _retry_delay_from_http_error(exc: urllib.error.HTTPError, body: str) -> float:
    hdr = exc.headers.get("Retry-After") if exc.headers else None
    if hdr:
        try:
            return min(15.0, max(0.5, float(hdr)))
        except ValueError:
            pass
    try:
        parsed = json.loads(body)
        if isinstance(parsed, dict) and "retry_after" in parsed:
            return min(15.0, max(0.5, float(parsed["retry_after"])))
    except (json.JSONDecodeError, TypeError, ValueError):
        pass
    return 2.0


def _build_multipart_payload(payload_json: dict[str, Any], attachment_path: Path) -> tuple[bytes, str]:
    """Encode Discord payload_json and a file attachment as multipart/form-data."""
    boundary = f"----RoutineRunnerBoundary{uuid.uuid4().hex}"
    filename = attachment_path.name.replace('"', "")
    file_bytes = attachment_path.read_bytes()
    json_bytes = json.dumps(payload_json, ensure_ascii=False).encode("utf-8")

    parts = [
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="payload_json"\r\n'
            f"Content-Type: application/json; charset=utf-8\r\n\r\n"
        ).encode("utf-8")
        + json_bytes
        + b"\r\n",
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="files[0]"; filename="{filename}"\r\n'
            f"Content-Type: text/markdown; charset=utf-8\r\n\r\n"
        ).encode("utf-8")
        + file_bytes
        + b"\r\n",
        f"--{boundary}--\r\n".encode("utf-8"),
    ]
    body = b"".join(parts)
    content_type = f"multipart/form-data; boundary={boundary}"
    return body, content_type


def send_discord_embed(
    embed: dict[str, Any],
    *,
    config: DiscordConfig | None = None,
    attachment_path: Path | None = None,
    dry_run: bool = False,
    urlopen_fn: Any = None,
) -> dict[str, Any]:
    """Post a sanitized embed payload (optionally with a .md report attachment) to Discord."""
    cfg = config or resolve_discord_config()
    clean_embed = sanitize_embed(embed)
    payload = {"embeds": [clean_embed]}
    has_attachment = attachment_path is not None and attachment_path.is_file()

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "mode": cfg.mode,
            "source": cfg.source,
            "attachment": str(attachment_path) if has_attachment else None,
            "embed": clean_embed,
        }

    if cfg.mode == "none":
        return {"ok": False, "error": "Discord credentials not configured"}

    if has_attachment and attachment_path is not None:
        data, content_type = _build_multipart_payload(payload, attachment_path)
    else:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        content_type = "application/json"

    if cfg.mode == "webhook":
        url = cfg.webhook_url
        headers = {
            "Content-Type": content_type,
            "User-Agent": "DiscordBot (routine-runner, 1.0)",
        }
    else:
        url = f"{DISCORD_API_BASE}/channels/{cfg.channel_id}/messages"
        headers = {
            "Content-Type": content_type,
            "Authorization": f"Bot {cfg.bot_token}",
            "User-Agent": "DiscordBot (routine-runner, 1.0)",
        }

    opener = urlopen_fn or urllib.request.urlopen

    for attempt in range(3):
        req = urllib.request.Request(url, data=data, method="POST", headers=headers)
        try:
            with opener(req, timeout=15) as resp:
                return {
                    "ok": 200 <= resp.status < 300,
                    "status": resp.status,
                    "mode": cfg.mode,
                    "source": cfg.source,
                    "attachment": attachment_path.name if has_attachment and attachment_path else None,
                }
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else ""
            delay = _retry_delay_from_http_error(exc, err_body) if exc.code == 429 else 0.0
            code = exc.code
            try:
                exc.close()
            except Exception:
                pass
            if code == 429 and attempt < 2:
                time.sleep(delay)
                continue
            return {"ok": False, "status": code, "error": truncate(err_body or str(exc), 240)}
        except Exception as exc:
            return {"ok": False, "status": 0, "error": truncate(str(exc), 240)}

    return {"ok": False, "status": 429, "error": "Rate-limited after retries"}


def _human_model_name(model_id: str) -> str:
    mapping = {
        "gemini-pro-orchestrator-neon": "Orchestrator (Neon)",
        "gemini-pro-orchestrator": "Orchestrator (Carbon)",
        "gemini-pro-orchestrator-argon": "Orchestrator (Argon)",
    }
    return mapping.get(model_id, model_id or "Orchestrator (Neon)")


def _fmt_tokens(total_tokens: int) -> str:
    if total_tokens <= 0:
        return "0"
    if total_tokens >= 1000:
        return f"{total_tokens / 1000:.1f}k"
    return str(total_tokens)


def build_pass_embed(run_record: dict[str, Any]) -> dict[str, Any]:
    """Build a concise, high-signal Discord embed for a completed or failed routine pass."""
    pass_num = run_record.get("pass_number", "?")
    pass_title = run_record.get("pass_title", "Routine Pass")
    status = run_record.get("status", "unknown")
    date_str = run_record.get("date", "")

    commits_total = sum(len(v.get("commits", [])) for v in (run_record.get("repo_changes") or {}).values())
    findings = run_record.get("findings") or []
    fixes = run_record.get("fixes") or []
    error_msg = str(run_record.get("error") or "").strip()

    git_sync = run_record.get("git_sync")
    pushed_any = False
    if isinstance(git_sync, dict) and git_sync.get("before"):
        b_sync = git_sync.get("before") or {}
        a_sync = git_sync.get("after") or b_sync
        pushed_any = any(
            (b_sync[r].get("ahead", 0) > a_sync.get(r, {}).get("ahead", 0))
            for r in b_sync
        )

    if status == "failed" or error_msg:
        color = COLOR_RED
        badge = "🔴 FAILED"
    elif status == "partial" or any(
        not (p or {}).get("ok", True) for p in (run_record.get("probes") or {}).values()
    ):
        color = COLOR_AMBER
        badge = "🟡 WARNINGS"
    elif commits_total > 0 or pushed_any or fixes:
        color = COLOR_GREEN
        badge = "🟢 IMPROVED"
    elif findings:
        color = COLOR_BLUE
        badge = "🔵 FINDINGS"
    else:
        color = COLOR_GREEN
        badge = "🟢 CLEAN"

    total_passes = len(PASS_SPECS)
    title = f"{badge} • Pass {pass_num}/{total_passes}: {pass_title}"
    fields: list[dict[str, Any]] = []

    persona = run_record.get("persona")
    if isinstance(persona, dict) and persona.get("name"):
        fields.append(
            {
                "name": f"🎭 Daily Persona: {persona.get('name')}",
                "value": f"`{persona.get('archetype')}` — {persona.get('tagline', '')}",
                "inline": False,
            }
        )

    sa_metrics = run_record.get("sa_metrics")
    if isinstance(sa_metrics, dict) and sa_metrics.get("before"):
        b_det = sa_metrics.get("before") or {}
        a_det = sa_metrics.get("after") or b_det
        b_tok = (b_det.get("tokens") or {}).get("context_token_savings_pct", 0.0)
        a_tok = (a_det.get("tokens") or {}).get("context_token_savings_pct", 0.0)
        b_spd = (b_det.get("time") or {}).get("batch_speedup_x", 0.0)
        a_spd = (a_det.get("time") or {}).get("batch_speedup_x", 0.0)
        b_pr = b_det.get("precision") or {}
        a_pr = a_det.get("precision") or {}
        sa_lines = [
            f"• **Context Tokens Saved:** `{b_tok}%` → `{a_tok}%`",
            f"• **Batch Speedup (4-step):** `{b_spd}x` → `{a_spd}x` (`{(a_det.get('time') or {}).get('sa_batch_ms', 0)} ms`)",
            f"• **Precision / Recall / F1:** `{b_pr.get('f1_pct', 0)}%` → `{a_pr.get('f1_pct', 0)}%` "
            f"(P `{a_pr.get('precision_pct', 0)}%`, R `{a_pr.get('recall_pct', 0)}%`)",
        ]
        ab_after = sa_metrics.get("ab_after") or sa_metrics.get("ab_before")
        if isinstance(ab_after, dict) and ab_after.get("aggregate"):
            agg = ab_after["aggregate"]
            sa_lines.append(
                f"• **Live A/B ({agg.get('tasks_run', 0)} tasks):** "
                f"Tokens `{agg.get('token_delta_pct', 0):+.1f}%` | "
                f"Time `{agg.get('time_delta_pct', 0):+.1f}%` | "
                f"Turns `{agg.get('turns_delta', 0):+d}` | "
                f"Grade `{agg.get('baseline_precision_pct', 0)}%` → `{agg.get('sa_precision_pct', 0)}%`"
            )
        fields.append(
            {
                "name": "📊 Token / Time / Precision Scoreboard",
                "value": "\n".join(sa_lines),
                "inline": False,
            }
        )

    # Project scoreboard (E2E probes or static scans + delta skip status)
    scoreboard_lines: list[str] = []
    probes = run_record.get("probes") or {}
    scans = run_record.get("scans") or {}
    skipped = run_record.get("skipped_repos") or {}

    if isinstance(git_sync, dict) and git_sync.get("before"):
        b_sync = git_sync.get("before") or {}
        a_sync = git_sync.get("after") or b_sync
        gs_lines: list[str] = []
        for repo_name, b_st in b_sync.items():
            a_st = a_sync.get(repo_name) or b_st
            b_dirty = len(b_st.get("dirty_files") or []) + len(b_st.get("untracked_files") or [])
            a_dirty = len(a_st.get("dirty_files") or []) + len(a_st.get("untracked_files") or [])
            b_ahead = b_st.get("ahead", 0)
            a_ahead = a_st.get("ahead", 0)
            if a_st.get("diverged"):
                icon = "⚠️"
                detail = f"diverged (+{a_ahead}/-{a_st.get('behind', 0)})"
            elif not a_st.get("needs_action"):
                icon = "✅"
                detail = "clean & synced"
            else:
                icon = "🟡"
                detail = f"dirty `{b_dirty}`→`{a_dirty}`, ahead `{b_ahead}`→`{a_ahead}`"
            gs_lines.append(f"{icon} **{repo_name}** (`{a_st.get('branch') or 'HEAD'}`): {detail}")
        if gs_lines:
            fields.append(
                {
                    "name": "🔄 Git Sync Scoreboard",
                    "value": "\n".join(gs_lines),
                    "inline": False,
                }
            )
    if not (isinstance(git_sync, dict) and git_sync.get("before")):
      for proj_name in PRIORITY_PROJECTS:
        star = "★ " if PRIORITY_PROJECTS[proj_name].special_focus else ""
        if proj_name in skipped:
            scoreboard_lines.append(f"⏭️ **{star}{proj_name}**: skipped ({skipped[proj_name]})")
        elif proj_name in probes:
            pr = probes[proj_name]
            icon = "✅" if pr.get("ok") else "❌"
            scoreboard_lines.append(
                f"{icon} **{star}{proj_name}**: E2E {pr.get('passed', 0)}/{pr.get('total', 0)} checks"
            )
        elif proj_name in scans:
            sc = scans[proj_name]
            icon = "✅" if sc.get("ok", True) else "❌"
            if "grade" in sc:
                scoreboard_lines.append(
                    f"{icon} **{star}{proj_name}**: grade `{sc.get('grade')}` | sec `{sc.get('sec_count', 0)}`"
                )
            elif "leads_count" in sc:
                scoreboard_lines.append(
                    f"{icon} **{star}{proj_name}**: `{sc.get('leads_count', 0)}` perf leads"
                )
            elif "high_count" in sc:
                scoreboard_lines.append(
                    f"{icon} **{star}{proj_name}**: legal high=`{sc.get('high_count', 0)}` med=`{sc.get('med_count', 0)}`"
                )
            else:
                scoreboard_lines.append(f"{icon} **{star}{proj_name}**: scanned")

    if scoreboard_lines:
        fields.append(
            {
                "name": "🧪 Real-World E2E & Scan Scoreboard",
                "value": "\n".join(scoreboard_lines),
                "inline": False,
            }
        )

    if findings:
        f_lines = [f"• {format_finding_one_liner(item)}" for item in findings[:6] if str(item or "").strip()]
        if f_lines:
            fields.append({"name": "🔍 Key Findings", "value": "\n".join(f_lines), "inline": False})

    proposals = run_record.get("feature_and_logic_proposals") or []
    if proposals:
        p_lines = [f"• {str(p).strip()}" for p in proposals[:3] if str(p).strip()]
        if p_lines:
            fields.append({"name": "💡 Product & Business-Logic Proposals", "value": "\n".join(p_lines), "inline": False})

    # Verified commits & changes
    change_lines: list[str] = []
    for fix in fixes[:5]:
        if str(fix).strip():
            change_lines.append(f"• {str(fix).strip()}")
    for repo_name, rc in (run_record.get("repo_changes") or {}).items():
        for c in rc.get("commits") or []:
            stat = f" ({c['shortstat']})" if c.get("shortstat") else ""
            change_lines.append(f"• `{repo_name}` `{c.get('sha')}` {c.get('subject')}{stat}")
        if rc.get("dirty_overlap_warning"):
            change_lines.append(
                f"⚠️ `{repo_name}` touched pre-existing WIP: {', '.join(rc['dirty_overlap_warning'][:3])}"
            )
    fields.append(
        {
            "name": "📦 Changes & Verified Commits",
            "value": "\n".join(change_lines) if change_lines else "No code changes committed.",
            "inline": False,
        }
    )

    if error_msg:
        fields.append({"name": "⚠️ Error", "value": truncate(error_msg, 500), "inline": False})

    usage = run_record.get("agy_usage") or {}
    total_tok = int(usage.get("total_tokens", 0) or 0)
    duration_s = float(run_record.get("duration_s", 0) or 0)
    model_name = _human_model_name(str(run_record.get("model") or ""))
    skip_note = f" | skipped {len(skipped)} unchanged" if skipped else ""
    report_note = f" | Report: {Path(str(run_record['report_path'])).name}" if run_record.get("report_path") else ""
    footer_text = f"Model: {model_name} • Duration: {duration_s:.1f}s • Tokens: {_fmt_tokens(total_tok)}{skip_note}{report_note} • {date_str}"

    return sanitize_embed(
        {
            "title": title,
            "description": run_record.get("summary") or "",
            "color": color,
            "fields": fields,
            "footer": {"text": footer_text},
        }
    )


def build_daily_rollup_embed(date_str: str, pass_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Build the 18:00 zero-token consolidated daily summary embed across all 6 passes."""
    by_key = {str(r.get("pass_key")): r for r in pass_records}
    expected_order = [
        ("audit", "Pass 1 (02:00 Security & Maintenance)"),
        ("perf", "Pass 2 (06:00 Performance & Resource)"),
        ("legal", "Pass 3 (10:00 Legal & Compliance)"),
        ("persona-e2e", "Pass 4 (14:00 Persona E2E Attack)"),
        ("script-anything", "Pass 5 (16:00 ScriptAnything Measure -> Improve -> Re-measure)"),
        ("git-sync", "Pass 6 (17:30 Git Sync & Publish)"),
    ]

    pass_lines: list[str] = []
    commit_lines: list[str] = []
    finding_lines: list[str] = []
    total_tokens = 0
    total_dur = 0.0
    any_fail = False
    any_miss = False
    persona_line = "Not executed today"

    for key, label in expected_order:
        rec = by_key.get(key)
        if not rec:
            any_miss = True
            pass_lines.append(f"⚪ **{label}**: missed / no run recorded")
            continue
        st = rec.get("status", "unknown")
        dur = float(rec.get("duration_s", 0) or 0)
        tok = int((rec.get("agy_usage") or {}).get("total_tokens", 0) or 0)
        total_dur += dur
        total_tokens += tok

        if st == "failed":
            any_fail = True
            icon = "❌"
        elif st == "partial":
            icon = "⚠️"
        elif st == "skipped_delta":
            icon = "⏭️"
        else:
            icon = "✅"
        pass_lines.append(f"{icon} **{label}**: `{st}` ({dur:.0f}s, {_fmt_tokens(tok)} tok)")

        if key == "persona-e2e" and isinstance(rec.get("persona"), dict):
            p = rec["persona"]
            persona_line = f"**{p.get('name')}** (`{p.get('archetype')}`) — {p.get('tagline', '')}"

        for item in (rec.get("findings") or [])[:3]:
            if str(item or "").strip():
                finding_lines.append(f"• [{key}] {format_finding_one_liner(item)}")

        for repo_name, rc in (rec.get("repo_changes") or {}).items():
            for c in rc.get("commits") or []:
                commit_lines.append(f"• `{repo_name}` `{c.get('sha')}` {c.get('subject')}")

    if any_fail:
        color = COLOR_RED
        header = f"🔴 Daily Routine Rollup — {date_str}"
    elif any_miss:
        color = COLOR_AMBER
        header = f"🟡 Daily Routine Rollup — {date_str}"
    elif commit_lines:
        color = COLOR_GREEN
        header = f"🟢 Daily Routine Rollup — {date_str}"
    else:
        color = COLOR_BLUE
        header = f"🔵 Daily Routine Rollup — {date_str}"

    fields = [
        {"name": "📋 Pass Execution", "value": "\n".join(pass_lines), "inline": False},
        {"name": "🎭 Today's Persona", "value": persona_line, "inline": False},
        {
            "name": "📦 Commits Today",
            "value": "\n".join(commit_lines[:10]) if commit_lines else "No commits needed today.",
            "inline": False,
        },
    ]
    if finding_lines:
        fields.append({"name": "🔍 Highlights", "value": "\n".join(finding_lines[:8]), "inline": False})

    return sanitize_embed(
        {
            "title": header,
            "description": "End-of-day consolidated summary across all 7 priority projects (`cephalo`, `getmynews`, `quadrel`, `code-audit`, `code-performance`, `code-legal`, `script-anything`).",
            "color": color,
            "fields": fields,
            "footer": {
                "text": f"Total Duration: {total_dur:.0f}s • Total LLM Tokens: {_fmt_tokens(total_tokens)} • Date: {date_str}"
            },
        }
    )
