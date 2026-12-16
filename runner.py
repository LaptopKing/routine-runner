#!/usr/bin/env python3
"""Main CLI and orchestrator for scheduled maintenance, E2E probes, and Persona attacks."""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from config import (
    AGY_BIN,
    AGY_MODEL,
    FINGERPRINTS_PATH,
    LOCK_PATH,
    LOGS_DIR,
    PASS_SPECS,
    PERSONA_HISTORY_PATH,
    PRIORITY_PROJECTS,
    REPORTS_DIR,
    RUNS_DIR,
    SA_HISTORY_PATH,
    ProjectSpec,
    detect_power_governor,
    ensure_runtime_dirs,
    get_git_sync_projects,
    resolve_pass_key,
)
from discord_notify import (
    COLOR_AMBER,
    build_daily_rollup_embed,
    build_pass_embed,
    send_discord_embed,
)
from reports import (
    render_daily_digest_md,
    render_pass_report_md,
    write_report,
)
from e2e_probes import (
    run_all_e2e_probes,
    run_quick_repo_tests,
    run_script_anything_ab,
    run_script_anything_measure,
    run_static_scanner,
)
from git_safety import (
    GitSyncStatus,
    RepoChanges,
    RepoSnapshot,
    collect_run_changes,
    inspect_all_git_sync,
    should_skip_repo_delta,
    snapshot_all,
)
from personas import (
    format_persona_brief,
    get_recent_persona_history,
    load_persona_history,
    record_persona_findings,
    select_daily_persona,
)

JSON_FENCE_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def acquire_lock(lock_path: Path, wait_seconds: int = 600) -> Any | None:
    """Acquire an exclusive advisory lock file, polling up to wait_seconds."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("a+", encoding="utf-8")
    deadline = time.monotonic() + max(0, wait_seconds)
    while True:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fh.seek(0)
            fh.truncate()
            fh.write(f"pid={os.getpid()} ts={dt.datetime.now(dt.timezone.utc).isoformat()}\n")
            fh.flush()
            return fh
        except BlockingIOError:
            if time.monotonic() >= deadline:
                fh.close()
                return None
            time.sleep(2.0)


def release_lock(fh: Any | None) -> None:
    if fh is None:
        return
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        fh.close()
    except OSError:
        pass


def parse_projects_arg(raw: str | None, *, include_git_sync_extras: bool = False) -> dict[str, ProjectSpec]:
    """Filter project inventory by comma-separated CLI project names."""
    pool = get_git_sync_projects() if include_git_sync_extras else PRIORITY_PROJECTS
    if not raw or not raw.strip():
        return dict(pool)
    selected: dict[str, ProjectSpec] = {}
    for token in raw.split(","):
        name = token.strip()
        if not name:
            continue
        if name not in pool:
            valid = ", ".join(pool.keys())
            raise ValueError(f"Unknown project '{name}'. Valid projects: {valid}")
        selected[name] = pool[name]
    if not selected:
        return dict(pool)
    return selected


def extract_summary_json(response_text: str) -> dict[str, Any]:
    """Extract the final fenced JSON summary block from an agy response, with safe fallback."""
    matches = JSON_FENCE_RE.findall(response_text or "")
    for candidate in reversed(matches):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue

    # Fallback: try parsing the last {...} object if response is raw JSON
    stripped = (response_text or "").strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    first_lines = [line.strip() for line in (response_text or "").splitlines() if line.strip()][:3]
    return {
        "summary": " ".join(first_lines)[:300] if first_lines else "Completed pass.",
        "findings": [],
        "fixes": [],
        "feature_and_logic_proposals": [],
        "persona_notes": [],
        "followups": [],
    }


def _apply_parsed_summary(run_record: dict[str, Any], parsed: dict[str, Any]) -> None:
    """Merge structured Phase 2 JSON fields into run_record without duplicate findings."""
    if parsed.get("summary"):
        run_record["summary"] = str(parsed["summary"])
    for f_item in parsed.get("findings") or []:
        if f_item not in run_record["findings"]:
            run_record["findings"].append(f_item)
    run_record["fixes"] = list(parsed.get("fixes") or [])
    proposals = run_record.setdefault("feature_and_logic_proposals", [])
    for p_item in parsed.get("feature_and_logic_proposals") or []:
        if p_item not in proposals:
            proposals.append(p_item)
    run_record["followups"] = list(parsed.get("followups") or [])


def _write_and_attach_report(
    run_record: dict[str, Any],
    date_str: str,
    *,
    write_md: bool = True,
) -> Path | None:
    """Render and persist reports/<date>/pass-<key>.md, recording report_path on run_record."""
    if not write_md:
        return None
    report_path = REPORTS_DIR / date_str / f"pass-{run_record['pass_key']}.md"
    write_report(report_path, render_pass_report_md(run_record))
    run_record["report_path"] = str(report_path)
    return report_path


def _format_project_promises(active_names: list[str]) -> list[str]:
    """Render core product promises, critical journeys, and business-logic checks per repo."""
    out: list[str] = [
        "### Product Promises, Critical Journeys & Business Logic to Audit",
    ]
    for name in active_names:
        spec = PRIORITY_PROJECTS[name]
        promises = " | ".join(spec.core_promises) or "Clean behavior"
        journeys = " | ".join(spec.critical_journeys) or "Primary entrypoint"
        logic = " | ".join(spec.business_logic_checks) or "Edge-case inputs"
        out.append(f"- **`{name}`**:")
        out.append(f"  - Core promises: {promises}")
        out.append(f"  - Critical journeys: {journeys}")
        out.append(f"  - Business-logic checks: {logic}")
    return out


def _format_dirty_guardrail(before: dict[str, RepoSnapshot], active_names: list[str]) -> str:
    lines = [
        "### STRICT GIT DIRTY-WORKTREE SAFETY RULE",
        "- NEVER run `git add -A`, `git add .`, or `git checkout .`.",
        "- Before committing in any repo, run its tests/E2E checks. Only stage the EXACT files YOU edited (`git add path/to/file`).",
        "- Leave all pre-existing user dirty/untracked files untouched and unstaged:",
    ]
    for name in active_names:
        snap = before[name]
        wip = list(snap.dirty_files) + list(snap.untracked_files)
        if wip:
            sample = ", ".join(wip[:12]) + (f" (+{len(wip) - 12} more)" if len(wip) > 12 else "")
            lines.append(f"  - `{name}` pre-existing WIP (DO NOT TOUCH/STAGE): {sample}")
        else:
            lines.append(f"  - `{name}`: clean worktree")
    return "\n".join(lines)


def build_agy_prompt(
    *,
    pass_key: str,
    date_str: str,
    active_names: list[str],
    skipped_repos: dict[str, str],
    before_snapshots: dict[str, RepoSnapshot],
    scans: dict[str, Any],
    quick_tests: dict[str, Any],
    probes: dict[str, Any],
    persona: dict[str, Any] | None,
    recent_personas: list[dict[str, Any]],
) -> str:
    """Build a compact, structured Phase 2 prompt for a fresh agy -p session."""
    spec = PASS_SPECS[pass_key]
    power_mode, max_subagents = detect_power_governor()

    lines: list[str] = [
        f"You are running Daily Pass {spec.number}/{len(PASS_SPECS)}: **{spec.title}** on `{date_str}`.",
        f"Active target repositories (all equal priority; special focus on `getmynews` and `cephalo`): {', '.join(active_names)}.",
        f"Hardware Power Governor: `{power_mode}` — max `{max_subagents}` subagent(s) at once if needed.",
    ]
    if skipped_repos:
        lines.append(
            "Skipped unchanged clean repos (<7d baseline): "
            + ", ".join(f"`{k}` ({v})" for k, v in skipped_repos.items())
        )
    lines.append("")
    lines.extend(_format_project_promises(active_names))
    lines.append("")

    if pass_key in ("audit", "perf", "legal"):
        pass_lens = {
            "audit": (
                "- Apply an **Adam-grade Builder Review** security lens beyond static scanners: check first-visit/unauthenticated state and `/channels`/settings defaults for leaked webhooks, IDs, or hardcoded secrets, broken core user flows/tests, and product-promise failures."
            ),
            "perf": (
                "- Apply an **Adam-grade Builder Review** latency lens: measure real cold TTFC latency, stuck spinners (>5s without skeleton/curated content), synchronous request waterfalls, and algorithmic hotspots BEFORE and AFTER editing."
            ),
            "legal": (
                "- Apply an **Adam-grade Builder Review** compliance & truth-in-copy lens: verify privacy-by-default (no pre-enabled third-party webhooks/chat IDs on cold visit), accurate cadence/feature wording vs actual options (e.g. instant alert vs fixed digest), licenses, and secret/PII hygiene."
            ),
        }[pass_key]
        lines.extend(
            [
                "### Phase 2 Mission (Builder Review Depth)",
                "- Triage ONLY the active repositories above using Phase 1 deterministic scan, test data, and the Core Promises above.",
                pass_lens,
                "- Avoid reading entire files; read only specific lines around flagged leads, business logic, or failing tests.",
                "- Fix the highest-impact verified bugs or promise gaps cleanly (skip cosmetic/noisy edits). Put non-trivial product/logic ideas into `feature_and_logic_proposals`.",
                "- Re-run the affected repo's tests after editing; revert YOUR own broken edits immediately if checks fail.",
                "",
                "### Phase 1 Deterministic Results",
            ]
        )
        for name in active_names:
            sc = scans.get(name, {})
            qt = quick_tests.get(name, {})
            lines.append(f"#### `{name}` (`{PRIORITY_PROJECTS[name].path}`)")
            lines.append(f"- Quick unit tests: ok=`{qt.get('ok')}` ({qt.get('detail', '')})")
            compact_scan = {k: v for k, v in sc.items() if k != "leads_preview"}
            lines.append(f"- Scan summary: `{json.dumps(compact_scan, ensure_ascii=False)}`")
            if sc.get("leads_preview"):
                lines.append("```text\n" + sc["leads_preview"] + "\n```")
    else:
        lines.extend(
            [
                "### Phase 2 Mission — Cold-Stranger Builder Review & Adversarial Persona Attack",
                "- Embody the assigned **Attack Persona** AND perform an **Adam-grade Builder Review** across UI, UX, DX, cold-stranger onboarding, core promises, and business logic.",
                "- Phase 1 ran BOTH unmocked **Cold-Stranger** incognito checks (default secret/webhook leaks, cold TTFC latency, stuck spinners, real feed/summary quality) AND authenticated multi-viewport E2E probes + CLI/unit tests.",
                "- Visually inspect key Playwright screenshots (especially `*_cold_start_*`, `*_cold_channels_*`, desktop & mobile) with `read_file` when checking layout, empty states, or contrast.",
                "- Test real core journeys from scratch (API edge cases, real data deduplication/summarization, landing claims vs UI options) and record concrete product/logic ideas in `feature_and_logic_proposals`.",
                "- Fix the **1 to 3 highest-impact real bugs, default leaks, promise gaps, UI/UX flaws, or DX rough edges** you confirm (prioritizing `getmynews` and `cephalo`). Re-run affected unit tests AND real E2E probes after editing before committing!",
                "",
            ]
        )
        if persona:
            lines.append(format_persona_brief(persona, recent_personas))
            lines.append("")
        lines.append("### Phase 1 Real-World E2E Probe Results")
        for name in active_names:
            pr = probes.get(name, {})
            lines.append(f"#### `{name}` (`{PRIORITY_PROJECTS[name].path}` | ok=`{pr.get('ok')}` {pr.get('passed')}/{pr.get('total')})")
            cs = pr.get("cold_stranger")
            if isinstance(cs, dict) and cs:
                lines.append(
                    "- Cold-Stranger Unmocked Audit: "
                    f"ttfcMs=`{cs.get('ttfcMs')}`, stuckSpinner=`{cs.get('stuckSpinner')}`, "
                    f"defaultLeaks=`{len(cs.get('defaultLeaks') or [])}`, "
                    f"contentQualityIssues=`{len(cs.get('contentQualityIssues') or [])}`"
                )
            for chk in pr.get("checks", []):
                mark = "PASS" if chk.get("passed") else "FAIL"
                detail = f" — {chk['detail']}" if chk.get("detail") else ""
                lines.append(f"- [{mark}] `{chk.get('name')}`{detail}")
            if pr.get("notes"):
                lines.append("- Observed UI/UX/DX/Builder Notes: " + " | ".join(pr["notes"]))
            if pr.get("screenshots"):
                lines.append("- Screenshots: " + ", ".join(pr["screenshots"]))

    lines.append("")
    lines.append(_format_dirty_guardrail(before_snapshots, active_names))
    lines.extend(
        [
            "",
            "### Required Final Output Format",
            "Finish with a concise explanation AND end your response with a fenced ```json block matching this schema:",
            "```json",
            "{",
            '  "summary": "1-2 sentence overview of what was tested, found, and fixed",',
            '  "findings": [',
            '    {',
            '      "project": "repo-name",',
            '      "area": "security|ux|perf|business_logic|legal|dx|ui",',
            '      "severity": "critical|high|medium|low",',
            '      "journey": "route, CLI subcommand, or workflow tested",',
            '      "evidence": "concrete observation, measurement, or symbol/line reference",',
            '      "impact": "why a real first-time user or operator cares",',
            '      "fix": "action taken or proposed",',
            '      "status": "fixed|open"',
            '    }',
            '  ],',
            '  "fixes": ["concrete verified fix implemented (max 5)"],',
            '  "feature_and_logic_proposals": ["concrete feature or business-logic improvement proposal (max 4)"],',
            '  "persona_notes": ["1-line summary of angles attacked today (Pass 4 only)"],',
            '  "followups": ["remaining deferred item if any (max 4)"]',
            "}",
            "```",
        ]
    )
    return "\n".join(lines)


def invoke_agy(
    *,
    prompt: str,
    active_paths: list[Path],
    timeout_s: int,
    log_path: Path,
) -> dict[str, Any]:
    """Execute a fresh isolated `agy -p` session with --output-format json and no --sandbox."""
    cmd: list[str] = [
        AGY_BIN,
        "--model",
        AGY_MODEL,
        "-p",
        prompt,
        "--mode",
        "accept-edits",
        "--output-format",
        "json",
        "--print-timeout",
        f"{timeout_s}s",
    ]
    for p in active_paths:
        cmd.extend(["--add-dir", str(p)])

    start = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(Path("/home/strider/projects")),
            capture_output=True,
            text=True,
            timeout=timeout_s + 120,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": f"agy subprocess exceeded hard wall timeout ({timeout_s + 120}s)",
            "duration_s": round(time.monotonic() - start, 2),
            "usage": {},
            "parsed_summary": {},
        }
    except OSError as exc:
        return {
            "ok": False,
            "error": f"Failed to invoke agy: {exc}",
            "duration_s": round(time.monotonic() - start, 2),
            "usage": {},
            "parsed_summary": {},
        }

    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(
        f"EXIT={proc.returncode}\n--- STDOUT ---\n{proc.stdout}\n--- STDERR ---\n{proc.stderr}\n",
        encoding="utf-8",
    )

    elapsed = round(time.monotonic() - start, 2)
    if proc.returncode != 0 and not proc.stdout.strip():
        return {
            "ok": False,
            "error": (proc.stderr or f"agy exited with {proc.returncode}")[-400:],
            "duration_s": elapsed,
            "usage": {},
            "parsed_summary": {},
        }

    envelope: dict[str, Any] = {}
    for line in reversed(proc.stdout.splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                envelope = json.loads(s)
                break
            except json.JSONDecodeError:
                continue

    if not envelope:
        return {
            "ok": proc.returncode == 0,
            "error": "" if proc.returncode == 0 else "Unparseable agy JSON output",
            "duration_s": elapsed,
            "usage": {},
            "parsed_summary": extract_summary_json(proc.stdout),
        }

    resp_text = str(envelope.get("response") or "")
    status_str = str(envelope.get("status") or "")
    ok = proc.returncode == 0 and status_str in ("", "SUCCESS")
    return {
        "ok": ok,
        "error": "" if ok else f"agy status={status_str or proc.returncode}",
        "conversation_id": envelope.get("conversation_id", ""),
        "duration_s": float(envelope.get("duration_seconds") or elapsed),
        "num_turns": envelope.get("num_turns", 0),
        "usage": envelope.get("usage") or {},
        "parsed_summary": extract_summary_json(resp_text),
    }


def _record_to_cephalo(content: str, category: str) -> None:
    cephalo_bin = shutil.which("cephalo") or "/home/strider/.local/bin/cephalo"
    if not Path(cephalo_bin).exists():
        return
    try:
        subprocess.run(
            [cephalo_bin, "record", content[:1200], "--category", category, "--source", "routine-runner"],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except Exception:
        pass


def _serialize_repo_changes(changes: dict[str, RepoChanges]) -> dict[str, Any]:
    return {name: asdict(ch) for name, ch in changes.items()}


def _load_sa_history_tail(limit: int = 5) -> list[dict[str, Any]]:
    if not SA_HISTORY_PATH.is_file():
        return []
    rows: list[dict[str, Any]] = []
    try:
        for line in SA_HISTORY_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                rows.append(json.loads(s))
            except json.JSONDecodeError:
                continue
    except OSError:
        return []
    return rows[-limit:]


def _append_sa_history(entry: dict[str, Any]) -> None:
    SA_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with SA_HISTORY_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _build_script_anything_prompt(
    *,
    date_str: str,
    before_det: dict[str, Any],
    ab_before: dict[str, Any] | None,
    history_tail: list[dict[str, Any]],
    before_snapshot: RepoSnapshot,
) -> str:
    sa_root = PRIORITY_PROJECTS["script-anything"].path
    tok = before_det.get("tokens") or {}
    tm = before_det.get("time") or {}
    pr = before_det.get("precision") or {}

    lines = [
        f"You are running Daily Pass 5/{len(PASS_SPECS)}: **ScriptAnything Measure -> Improve -> Re-measure** on `{date_str}`.",
        f"Target repository: `{sa_root}`",
        "",
        "### Baseline Measurements (Before)",
        f"- Context Token Savings: `{tok.get('context_token_savings_pct')}%` (`{tok.get('sa_est_tokens')}` vs `{tok.get('baseline_est_tokens')}` baseline est. tokens)",
        f"- Batch Speedup (4-step): `{tm.get('batch_speedup_x')}x` (`{tm.get('sa_batch_ms')} ms` vs `{tm.get('naive_chain_ms')} ms`)",
        f"- Precision / Recall / F1: `{pr.get('precision_pct')}%` / `{pr.get('recall_pct')}%` / `{pr.get('f1_pct')}%`",
        f"- Weakest deterministic checks: `{json.dumps(pr.get('weakest_checks') or [], ensure_ascii=False)}`",
    ]
    if ab_before and ab_before.get("aggregate"):
        agg = ab_before["aggregate"]
        lines.append(
            f"- Live Paired `agy` A/B ({ab_before.get('task_ids')}): "
            f"Tokens `{agg.get('token_delta_pct'):+.1f}%`, Time `{agg.get('time_delta_pct'):+.1f}%`, "
            f"Turns `{agg.get('turns_delta'):+d}`, Grade `{agg.get('baseline_precision_pct')}%` -> `{agg.get('sa_precision_pct')}%`"
        )
    if history_tail:
        lines.append("- Recent daily trend:")
        for item in history_tail[-3:]:
            lines.append(
                f"  - `{item.get('date')}` tok={item.get('token_savings_pct')}% "
                f"speed={item.get('batch_speedup_x')}x f1={item.get('f1_pct')}%"
            )

    lines.extend([
        "",
        *_format_project_promises(["script-anything"]),
        "",
        "### Mission & Hard Constraints (Builder Review)",
        "- Implement the **single highest-impact concrete improvement** to `script-anything` that pushes real-world usefulness, token efficiency, speed, or extraction/operation precision upward (e.g., fixing weakest checks, compact output modes, `batch` step chaining, CLI UX/error precision, or real A/B task friction).",
        "- Challenge tool output quality and README/SKILL claims with real inputs (does a command save tokens AND give clean, complete, non-broken answers?). Put any bigger feature or algorithm ideas into `feature_and_logic_proposals`.",
        "- Python 3.10+ **stdlib only**, cross-platform (Windows, Linux, macOS: `pathlib.Path`, `.as_posix()`, `newline=''` for CRLF, `stdin=DEVNULL`, explicit `timeout`).",
        "- **Doc Guardrail (enforced by tests):** NEVER use em-dashes (`\u2014`) or banned words (`harness`, `leverage`, `streamline`, `utilize`, `seamless`, `paradigm`, etc.) in `SKILL.md`, `README.md`, or `references/cross-platform-patterns.md`.",
        "- Verify ALL changes before committing by running:",
        "  1. `/home/strider/projects/cephalo/.venv/bin/pytest -q tests/`",
        "  2. `python3 benchmarks/measure.py --write-scoreboard benchmarks/SCOREBOARD.md --json`",
        "- Revert YOUR edits immediately if tests fail or precision F1 regresses.",
        "",
        _format_dirty_guardrail({"script-anything": before_snapshot}, ["script-anything"]),
        "",
        "### Required Final Output Format",
        "End your reply with a fenced ```json block:",
        "```json",
        "{",
        '  "summary": "1-2 sentence summary of what was measured and improved",',
        '  "findings": [',
        '    {',
        '      "project": "script-anything",',
        '      "area": "precision|perf|dx|business_logic",',
        '      "severity": "critical|high|medium|low",',
        '      "journey": "subcommand or benchmark check",',
        '      "evidence": "exact metric delta or edge case observed",',
        '      "impact": "why agent token/time/accuracy suffers",',
        '      "fix": "fix implemented or proposed",',
        '      "status": "fixed|open"',
        '    }',
        '  ],',
        '  "fixes": ["concrete verified improvement implemented (max 4)"],',
        '  "feature_and_logic_proposals": ["concrete next feature or precision/efficiency upgrade idea (max 3)"],',
        '  "followups": ["next bottleneck to target tomorrow (max 3)"]',
        "}",
        "```",
    ])
    return "\n".join(lines)


def _run_script_anything_pass(
    *,
    args: argparse.Namespace,
    spec: Any,
    before_snapshots: dict[str, RepoSnapshot],
    run_record: dict[str, Any],
    date_str: str,
    run_start: float,
) -> int:
    sa_proj = {"script-anything": PRIORITY_PROJECTS["script-anything"]}
    qt_before = run_quick_repo_tests("script-anything")
    meas_before = run_script_anything_measure(repeats=5)
    run_record["quick_tests"]["script-anything"] = qt_before

    if not meas_before.get("ok"):
        run_record["status"] = "failed"
        run_record["error"] = f"Before benchmark failed: {meas_before.get('error')}"
        run_record["duration_s"] = round(time.monotonic() - run_start, 2)
        report_path = _write_and_attach_report(run_record, date_str)
        _save_json_atomic(RUNS_DIR / date_str / f"pass-{spec.key}.json", run_record)
        if not args.no_discord:
            send_discord_embed(build_pass_embed(run_record), attachment_path=report_path, dry_run=args.dry_run)
        return 1

    before_det = meas_before["report"]
    ab_before_report: dict[str, Any] | None = None
    if not getattr(args, "no_ab", False) and not args.no_agy:
        ab_res = run_script_anything_ab(date_str=date_str, count=2, timeout_s=180)
        if ab_res.get("ok"):
            ab_before_report = ab_res["report"]
        else:
            run_record["findings"].append(f"Tier B before A/B failed: {ab_res.get('error', '')}")

    sa_metrics: dict[str, Any] = {
        "before": before_det,
        "after": before_det,
        "ab_before": ab_before_report,
        "ab_after": None,
    }
    run_record["sa_metrics"] = sa_metrics

    for w in (before_det.get("precision", {}).get("weakest_checks") or [])[:3]:
        if w.get("f1_pct", 100.0) < 100.0:
            run_record["findings"].append(
                f"Baseline `{w['name']}` F1={w['f1_pct']}% (missed={', '.join(w.get('missed', [])[:3]) or 'none'})"
            )

    if not args.no_agy:
        prompt = _build_script_anything_prompt(
            date_str=date_str,
            before_det=before_det,
            ab_before=ab_before_report,
            history_tail=_load_sa_history_tail(),
            before_snapshot=before_snapshots["script-anything"],
        )
        agy_log = LOGS_DIR / "runs" / date_str / f"pass-{spec.key}-agy.log"
        agy_res = invoke_agy(
            prompt=prompt,
            active_paths=[PRIORITY_PROJECTS["script-anything"].path],
            timeout_s=spec.timeout_s,
            log_path=agy_log,
        )
        run_record["agy_usage"] = agy_res.get("usage") or {}
        run_record["conversation_id"] = agy_res.get("conversation_id") or ""
        parsed = agy_res.get("parsed_summary") or {}
        _apply_parsed_summary(run_record, parsed)
        if not agy_res.get("ok"):
            run_record["error"] = agy_res.get("error") or "agy invocation failed"
            run_record["status"] = "failed"
    else:
        run_record["summary"] = (
            f"Baseline measured (--no-agy): {before_det['tokens']['context_token_savings_pct']}% context tokens saved, "
            f"{before_det['time']['batch_speedup_x']}x batch speedup, {before_det['precision']['f1_pct']}% F1."
        )

    repo_changes = collect_run_changes(sa_proj, before_snapshots)
    run_record["repo_changes"] = _serialize_repo_changes(repo_changes)
    commits_made = len(repo_changes["script-anything"].commits)

    # After Re-measure & Regression Ratchet
    qt_after = run_quick_repo_tests("script-anything")
    meas_after = run_script_anything_measure(repeats=5)
    run_record["quick_tests"]["script-anything"] = qt_after
    if meas_after.get("ok"):
        after_det = meas_after["report"]
        sa_metrics["after"] = after_det
        before_f1 = float((before_det.get("precision") or {}).get("f1_pct", 0.0))
        after_f1 = float((after_det.get("precision") or {}).get("f1_pct", 0.0))
        if not qt_after.get("ok"):
            run_record["status"] = "failed"
            run_record["error"] = f"Post-edit pytest failed: {qt_after.get('detail', '')}"
        elif after_f1 < before_f1 - 1.0:
            run_record["status"] = "failed"
            run_record["error"] = f"Precision F1 regressed: {before_f1}% -> {after_f1}%"
    else:
        run_record["status"] = "failed"
        run_record["error"] = f"After benchmark failed: {meas_after.get('error')}"

    if (
        commits_made > 0
        and run_record["status"] != "failed"
        and ab_before_report
        and ab_before_report.get("task_ids")
        and not getattr(args, "no_ab", False)
        and not args.no_agy
    ):
        ab_after_res = run_script_anything_ab(task_ids=ab_before_report["task_ids"], timeout_s=180)
        if ab_after_res.get("ok"):
            sa_metrics["ab_after"] = ab_after_res["report"]

    if run_record["status"] == "running":
        run_record["status"] = "completed" if qt_after.get("ok") else "partial"

    run_record["duration_s"] = round(time.monotonic() - run_start, 2)
    report_path = _write_and_attach_report(run_record, date_str)
    _save_json_atomic(RUNS_DIR / date_str / f"pass-{spec.key}.json", run_record)

    if not args.dry_run:
        after_det = sa_metrics["after"]
        _append_sa_history({
            "date": date_str,
            "status": run_record["status"],
            "commits": commits_made,
            "token_savings_pct": (after_det.get("tokens") or {}).get("context_token_savings_pct"),
            "batch_speedup_x": (after_det.get("time") or {}).get("batch_speedup_x"),
            "precision_pct": (after_det.get("precision") or {}).get("precision_pct"),
            "recall_pct": (after_det.get("precision") or {}).get("recall_pct"),
            "f1_pct": (after_det.get("precision") or {}).get("f1_pct"),
            "ab_before": (ab_before_report or {}).get("aggregate"),
            "ab_after": (sa_metrics.get("ab_after") or {}).get("aggregate"),
        })
        if commits_made > 0 or run_record["findings"] or run_record["fixes"]:
            _record_to_cephalo(
                f"Daily Pass {spec.number}/{len(PASS_SPECS)} ({spec.title}) [{date_str}]: "
                f"status={run_record['status']}, commits={commits_made}. " + (run_record.get("summary") or ""),
                "script_anything",
            )

    embed = build_pass_embed(run_record)
    discord_res = {"ok": True, "skipped": True}
    if not args.no_discord:
        discord_res = send_discord_embed(embed, attachment_path=report_path, dry_run=args.dry_run)

    print(json.dumps({"run": run_record, "discord": discord_res, "embed": embed}, indent=2, ensure_ascii=False))
    return 1 if run_record["status"] == "failed" else 0


def _build_git_sync_prompt(
    *,
    date_str: str,
    active_names: list[str],
    clean_repos: dict[str, str],
    sync_before: dict[str, GitSyncStatus],
    selected_projects: dict[str, ProjectSpec],
) -> str:
    """Build a structured Phase 2 prompt for Pass 6 (git-sync) triage, commit, and push."""
    spec = PASS_SPECS["git-sync"]
    power_mode, max_subagents = detect_power_governor()
    lines: list[str] = [
        f"You are running Daily Pass {spec.number}/{len(PASS_SPECS)}: **{spec.title}** on `{date_str}`.",
        f"Active repositories with uncommitted or unpublished changes: {', '.join(active_names)}.",
        f"Hardware Power Governor: `{power_mode}` — max `{max_subagents}` subagent(s) at once if needed.",
    ]
    if clean_repos:
        lines.append("Already clean & synced repos (skipped): " + ", ".join(f"`{k}`" for k in clean_repos))

    lines.extend([
        "",
        "### Git Sync Triage & Safety Rules",
        "- Review `git status` and `git diff` (and inspect untracked files) in each active repository before staging anything.",
        "- **NEVER** commit secrets/credentials (`.env`, `*.pem`, `*.key`, tokens), build/runtime/cache artifacts (`node_modules/`, `.venv/`, `__pycache__/`, `target/`, `state/`, `logs/`, untracked `reports/`), or broken/half-finished WIP. Leave those unstaged and log them in `findings` (`status: \"open\"`) and `followups`.",
        "- Stage ONLY verified clean files explicitly by path (`git add path/to/file`; **NEVER** `git add -A` or `git add .`).",
        "- Run the repository's unit tests before committing:",
        "  - `cephalo`: `/home/strider/projects/cephalo/.venv/bin/pytest -q tests/test_mcp_server.py tests/test_token_efficiency.py tests/test_memory_cleaner.py`",
        "  - `getmynews`: `bun run test` (with `NODE_ENV=test`)",
        "  - `quadrel`: `/home/strider/projects/quadrel/.venv/bin/python -m unittest discover -s tests -p 'test_*.py'`",
        "  - `code-audit` / `code-performance` / `code-legal`: `python3 -m unittest discover -s scripts -p 'test_*.py'`",
        "  - `script-anything`: `/home/strider/projects/cephalo/.venv/bin/pytest -q tests/`",
        "  - `routine-runner`: `python3 -m unittest discover -s tests -p 'test_*.py'`",
        "- If tests fail, do NOT commit broken work; report it as an open finding.",
        "- Commit clean, complete changes with concise conventional commit messages.",
        "- **NEVER** force-push (`--force` or `--force-with-lease` are strictly forbidden) and **NEVER** commit or push on a detached HEAD.",
        "- Push cleanly when `behind == 0` and `ahead > 0` (`git push`, or `git push -u origin <branch>` if no upstream).",
        "- If `behind > 0` (diverged), do NOT force-push; only attempt `git pull --rebase` when the worktree is clean and abort immediately (`git rebase --abort`) on any conflict, logging the divergence as an open finding and followup.",
        "- Do NOT make unrelated code edits.",
        "",
        "### Phase 1 Git Sync Inventory",
    ])

    for name in active_names:
        st = sync_before[name]
        lines.append(f"#### `{name}` (`{selected_projects[name].path}`)")
        lines.append(
            f"- Branch: `{st.branch or 'DETACHED'}` (detached=`{st.detached}`) | "
            f"Upstream: `{st.upstream or 'NONE'}` | Ahead=`{st.ahead}` Behind=`{st.behind}` Diverged=`{st.diverged}`"
        )
        if st.fetch_error:
            lines.append(f"- Fetch note: `{st.fetch_error}`")
        if st.unpushed_commits:
            sample = "; ".join(f"`{c['sha']}` {c['subject']}" for c in st.unpushed_commits[:8])
            lines.append(f"- Unpushed commits: {sample}")
        if st.dirty_files:
            lines.append(f"- Dirty tracked files ({len(st.dirty_files)}): {', '.join(st.dirty_files[:20])}")
        if st.untracked_files:
            lines.append(f"- Untracked files ({len(st.untracked_files)}): {', '.join(st.untracked_files[:20])}")
        if st.diff_stat:
            lines.append("```text\n" + st.diff_stat + "\n```")

    lines.extend([
        "",
        "### Required Final Output Format",
        "Finish with a concise explanation AND end your response with a fenced ```json block matching this schema:",
        "```json",
        "{",
        '  "summary": "1-2 sentence overview of what was committed, pushed, or left open",',
        '  "findings": [',
        "    {",
        '      "project": "repo-name",',
        '      "area": "git_sync",',
        '      "severity": "high|medium|low",',
        '      "journey": "branch / working tree",',
        '      "evidence": "concrete observation (e.g. diverged branch, skipped secret/WIP, test failure)",',
        '      "impact": "why it matters",',
        '      "fix": "action taken or proposed",',
        '      "status": "fixed|open"',
        "    }",
        "  ],",
        '  "fixes": ["concrete commit or push completed (max 8)"],',
        '  "feature_and_logic_proposals": [],',
        '  "followups": ["remaining unpushed/diverged/WIP item if any (max 6)"]',
        "}",
        "```",
    ])
    return "\n".join(lines)


def _run_git_sync_pass(
    *,
    args: argparse.Namespace,
    spec: Any,
    selected_projects: dict[str, ProjectSpec],
    before_snapshots: dict[str, RepoSnapshot],
    run_record: dict[str, Any],
    date_str: str,
    run_start: float,
) -> int:
    before_sync = inspect_all_git_sync(selected_projects, fetch=True)
    active_names: list[str] = []
    clean_repos: dict[str, str] = {}
    for name, st in before_sync.items():
        if st.needs_action:
            active_names.append(name)
        else:
            clean_repos[name] = "clean & synced"

    run_record["skipped_repos"] = clean_repos
    run_record["git_sync"] = {
        "before": {k: asdict(v) for k, v in before_sync.items()},
        "after": {},
    }

    if not active_names and not args.force:
        run_record["status"] = "skipped_delta"
        run_record["summary"] = (
            f"All {len(selected_projects)} repositories are clean and synced with origin; "
            "Phase 2 LLM triage skipped (0 tokens)."
        )
        run_record["git_sync"]["after"] = run_record["git_sync"]["before"]
        run_record["duration_s"] = round(time.monotonic() - run_start, 2)
        report_path = _write_and_attach_report(run_record, date_str)
        _save_json_atomic(RUNS_DIR / date_str / f"pass-{spec.key}.json", run_record)
        embed = build_pass_embed(run_record)
        discord_res = {"ok": True, "skipped": True}
        if not args.no_discord:
            discord_res = send_discord_embed(embed, attachment_path=report_path, dry_run=args.dry_run)
        print(json.dumps({"run": run_record, "discord": discord_res, "embed": embed}, indent=2, ensure_ascii=False))
        return 0

    if not args.no_agy and active_names:
        prompt = _build_git_sync_prompt(
            date_str=date_str,
            active_names=active_names,
            clean_repos=clean_repos,
            sync_before=before_sync,
            selected_projects=selected_projects,
        )
        agy_log = LOGS_DIR / "runs" / date_str / f"pass-{spec.key}-agy.log"
        agy_res = invoke_agy(
            prompt=prompt,
            active_paths=[selected_projects[n].path for n in active_names],
            timeout_s=spec.timeout_s,
            log_path=agy_log,
        )
        run_record["agy_usage"] = agy_res.get("usage") or {}
        run_record["conversation_id"] = agy_res.get("conversation_id") or ""
        parsed = agy_res.get("parsed_summary") or {}
        _apply_parsed_summary(run_record, parsed)
        if not agy_res.get("ok"):
            run_record["error"] = agy_res.get("error") or "agy invocation failed"
            run_record["status"] = "failed"
    else:
        dirty_cnt = sum(1 for n in active_names if before_sync[n].dirty_files or before_sync[n].untracked_files)
        ahead_cnt = sum(1 for n in active_names if before_sync[n].ahead > 0)
        run_record["summary"] = (
            f"Dry/Phase-1-only git-sync inspection (--no-agy): {len(active_names)}/{len(selected_projects)} "
            f"repos need attention (dirty={dirty_cnt}, unpushed={ahead_cnt})."
        )

    after_sync = inspect_all_git_sync(selected_projects, fetch=False)
    run_record["git_sync"]["after"] = {k: asdict(v) for k, v in after_sync.items()}

    repo_changes = collect_run_changes(selected_projects, before_snapshots)
    for rc in repo_changes.values():
        rc.dirty_overlap_warning = []
    run_record["repo_changes"] = _serialize_repo_changes(repo_changes)

    if run_record["status"] == "running":
        if not args.no_agy and any(after_sync[n].ahead > 0 or after_sync[n].diverged for n in active_names):
            run_record["status"] = "partial"
        else:
            run_record["status"] = "completed"

    run_record["duration_s"] = round(time.monotonic() - run_start, 2)
    report_path = _write_and_attach_report(run_record, date_str)
    _save_json_atomic(RUNS_DIR / date_str / f"pass-{spec.key}.json", run_record)

    commits_count = sum(len(rc.commits) for rc in repo_changes.values())
    pushed_any = any(
        before_sync[n].ahead > after_sync[n].ahead or (len(repo_changes[n].commits) > 0 and after_sync[n].ahead == 0)
        for n in active_names
    )
    if not args.dry_run and (commits_count > 0 or pushed_any or run_record["findings"] or run_record["fixes"]):
        _record_to_cephalo(
            f"Daily Pass {spec.number}/{len(PASS_SPECS)} ({spec.title}) [{date_str}]: "
            f"status={run_record['status']}, commits={commits_count}. " + (run_record.get("summary") or ""),
            "git_sync",
        )

    embed = build_pass_embed(run_record)
    discord_res = {"ok": True, "skipped": True}
    if not args.no_discord:
        discord_res = send_discord_embed(embed, attachment_path=report_path, dry_run=args.dry_run)

    print(json.dumps({"run": run_record, "discord": discord_res, "embed": embed}, indent=2, ensure_ascii=False))
    return 1 if run_record["status"] == "failed" else 0


def run_pass(args: argparse.Namespace) -> int:
    ensure_runtime_dirs()
    pass_key = resolve_pass_key(args.pass_name)
    spec = PASS_SPECS[pass_key]
    selected_projects = parse_projects_arg(args.projects, include_git_sync_extras=(pass_key == "git-sync"))

    now_local = dt.datetime.now()
    date_str = now_local.date().isoformat()
    run_start = time.monotonic()

    lock_fh = acquire_lock(LOCK_PATH, wait_seconds=600)
    if lock_fh is None:
        msg = f"Aborted Pass {spec.number}/{len(PASS_SPECS)} ({spec.title}): lock busy for >600s."
        if not args.no_discord:
            send_discord_embed(
                {
                    "title": f"🟡 LOCK TIMEOUT • Pass {spec.number}/{len(PASS_SPECS)}: {spec.title}",
                    "description": msg,
                    "color": COLOR_AMBER,
                    "footer": {"text": f"Model: Orchestrator (Neon) • {date_str}"},
                },
                dry_run=args.dry_run,
            )
        print(msg, file=sys.stderr)
        return 1

    run_record: dict[str, Any] = {
        "date": date_str,
        "started_at": now_local.isoformat(timespec="seconds"),
        "pass_key": pass_key,
        "pass_number": spec.number,
        "pass_title": spec.title,
        "model": AGY_MODEL,
        "status": "running",
        "skipped_repos": {},
        "scans": {},
        "quick_tests": {},
        "probes": {},
        "persona": None,
        "findings": [],
        "fixes": [],
        "feature_and_logic_proposals": [],
        "followups": [],
        "report_path": "",
        "repo_changes": {},
        "agy_usage": {},
        "conversation_id": "",
        "duration_s": 0.0,
        "error": "",
    }

    try:
        before_snapshots = snapshot_all(selected_projects)
        fingerprints_db = _load_json_dict(FINGERPRINTS_PATH)
        active_names: list[str] = []
        persona: dict[str, Any] | None = None
        recent_personas: list[dict[str, Any]] = []

        if pass_key == "script-anything":
            return _run_script_anything_pass(
                args=args,
                spec=spec,
                before_snapshots=before_snapshots,
                run_record=run_record,
                date_str=date_str,
                run_start=run_start,
            )

        if pass_key == "git-sync":
            return _run_git_sync_pass(
                args=args,
                spec=spec,
                selected_projects=selected_projects,
                before_snapshots=before_snapshots,
                run_record=run_record,
                date_str=date_str,
                run_start=run_start,
            )

        if pass_key in ("audit", "perf", "legal"):
            for name, pspec in selected_projects.items():
                sc = run_static_scanner(pass_key, name, pspec.path)
                qt = run_quick_repo_tests(name)
                run_record["scans"][name] = sc
                run_record["quick_tests"][name] = qt

                phase1_ok = bool(sc.get("ok")) and bool(qt.get("ok"))
                if spec.delta_skip and not args.force:
                    skip, reason = should_skip_repo_delta(
                        name,
                        pass_key,
                        before_snapshots[name].fingerprint,
                        fingerprints_db,
                        phase1_ok=phase1_ok,
                        max_skip_days=spec.max_skip_days,
                    )
                    if skip:
                        run_record["skipped_repos"][name] = reason
                        continue
                active_names.append(name)

            if not active_names:
                run_record["status"] = "skipped_delta"
                run_record["summary"] = "All target repositories match their recent clean baseline (<7d); Phase 2 LLM call skipped (0 tokens)."
                run_record["duration_s"] = round(time.monotonic() - run_start, 2)
                _save_json_atomic(RUNS_DIR / date_str / f"pass-{pass_key}.json", run_record)
                embed = build_pass_embed(run_record)
                if not args.no_discord:
                    send_discord_embed(embed, dry_run=args.dry_run)
                print(json.dumps({"run": run_record, "embed": embed}, indent=2, ensure_ascii=False))
                return 0
        else:
            persona = select_daily_persona(PERSONA_HISTORY_PATH, date_str=date_str)
            recent_personas = get_recent_persona_history(PERSONA_HISTORY_PATH, limit=5, exclude_date=date_str)
            run_record["persona"] = {
                "id": persona["id"],
                "name": persona["name"],
                "archetype": persona["archetype"],
                "probe_mode": persona["probe_mode"],
                "tagline": persona["tagline"],
            }
            active_names = list(selected_projects.keys())
            shots_dir = LOGS_DIR / "runs" / date_str / "pass4-screenshots"
            probes = run_all_e2e_probes(active_names, shots_dir, persona_mode=str(persona.get("probe_mode") or "default"))
            run_record["probes"] = probes
            for pname, pdata in probes.items():
                for note in pdata.get("notes") or []:
                    run_record["findings"].append(note)
                for chk in pdata.get("checks") or []:
                    if not chk.get("passed"):
                        run_record["findings"].append(f"[{pname}] Failed E2E check `{chk['name']}`: {chk.get('detail', '')}")

        # Phase 2: Fresh isolated agy -p invocation
        if not args.no_agy:
            prompt = build_agy_prompt(
                pass_key=pass_key,
                date_str=date_str,
                active_names=active_names,
                skipped_repos=run_record["skipped_repos"],
                before_snapshots=before_snapshots,
                scans=run_record["scans"],
                quick_tests=run_record["quick_tests"],
                probes=run_record["probes"],
                persona=persona if pass_key == "persona-e2e" else None,
                recent_personas=recent_personas if pass_key == "persona-e2e" else [],
            )
            agy_log = LOGS_DIR / "runs" / date_str / f"pass-{pass_key}-agy.log"
            agy_res = invoke_agy(
                prompt=prompt,
                active_paths=[selected_projects[n].path for n in active_names],
                timeout_s=spec.timeout_s,
                log_path=agy_log,
            )
            run_record["agy_usage"] = agy_res.get("usage") or {}
            run_record["conversation_id"] = agy_res.get("conversation_id") or ""
            parsed = agy_res.get("parsed_summary") or {}
            _apply_parsed_summary(run_record, parsed)

            if not agy_res.get("ok"):
                run_record["error"] = agy_res.get("error") or "agy invocation failed"
                run_record["status"] = "failed"

            if pass_key == "persona-e2e" and run_record["persona"]:
                pnotes = list(parsed.get("persona_notes") or []) or run_record["findings"][:3]
                record_persona_findings(PERSONA_HISTORY_PATH, date_str, run_record["persona"]["id"], pnotes)
        else:
            run_record["summary"] = "Dry/Phase-1-only run (--no-agy); deterministic checks and probes completed without LLM edits."

        # Post-run git verification
        repo_changes = collect_run_changes(selected_projects, before_snapshots)
        run_record["repo_changes"] = _serialize_repo_changes(repo_changes)

        # Update fingerprint baseline for clean passing repos in passes 1-3 (skipped on dry-run)
        if pass_key in ("audit", "perf", "legal") and not args.dry_run and run_record["status"] != "failed":
            after_snapshots = snapshot_all(selected_projects)
            pass_fp = fingerprints_db.setdefault(pass_key, {})
            now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
            for name in active_names:
                qt_ok = bool((run_record["quick_tests"].get(name) or {}).get("ok"))
                sc_ok = bool((run_record["scans"].get(name) or {}).get("ok"))
                overlap = bool((repo_changes.get(name) or RepoChanges(name)).dirty_overlap_warning)
                if qt_ok and sc_ok and not overlap:
                    pass_fp[name] = {
                        "fingerprint": after_snapshots[name].fingerprint,
                        "clean": True,
                        "checked_at": now_iso,
                    }
            _save_json_atomic(FINGERPRINTS_PATH, fingerprints_db)

        if run_record["status"] == "running":
            any_probe_fail = any(not p.get("ok", True) for p in run_record["probes"].values())
            any_qt_fail = any(not q.get("ok", True) for q in run_record["quick_tests"].values())
            run_record["status"] = "partial" if (any_probe_fail or any_qt_fail) else "completed"

        run_record["duration_s"] = round(time.monotonic() - run_start, 2)
        report_path = _write_and_attach_report(run_record, date_str)
        _save_json_atomic(RUNS_DIR / date_str / f"pass-{pass_key}.json", run_record)

        # Record to Cephalo only when meaningful findings or verified commits exist
        commits_count = sum(len(rc.commits) for rc in repo_changes.values())
        if not args.dry_run and (commits_count > 0 or run_record["findings"] or run_record["fixes"]):
            cat = {
                "audit": "security",
                "perf": "performance",
                "legal": "compliance",
                "persona-e2e": "ux_e2e",
                "script-anything": "script_anything",
            }.get(pass_key, "maintenance")
            ceph_msg = (
                f"Daily Pass {spec.number}/{len(PASS_SPECS)} ({spec.title}) [{date_str}]: "
                f"status={run_record['status']}, commits={commits_count}. "
                + (run_record.get("summary") or "")
            )
            _record_to_cephalo(ceph_msg, cat)

        embed = build_pass_embed(run_record)
        discord_res = {"ok": True, "skipped": True}
        if not args.no_discord:
            discord_res = send_discord_embed(embed, attachment_path=report_path, dry_run=args.dry_run)

        print(json.dumps({"run": run_record, "discord": discord_res, "embed": embed}, indent=2, ensure_ascii=False))
        return 1 if run_record["status"] == "failed" else 0
    except Exception as exc:
        run_record["status"] = "failed"
        run_record["error"] = f"Unhandled orchestrator error: {exc}"
        run_record["duration_s"] = round(time.monotonic() - run_start, 2)
        report_path: Path | None = None
        try:
            report_path = _write_and_attach_report(run_record, date_str)
        except Exception:
            report_path = None
        _save_json_atomic(RUNS_DIR / date_str / f"pass-{pass_key}.json", run_record)
        if not args.no_discord:
            send_discord_embed(build_pass_embed(run_record), attachment_path=report_path, dry_run=args.dry_run)
        print(f"Pass failed: {exc}", file=sys.stderr)
        return 1
    finally:
        release_lock(lock_fh)


def cmd_digest(args: argparse.Namespace) -> int:
    ensure_runtime_dirs()
    date_str = args.date or dt.date.today().isoformat()
    day_dir = RUNS_DIR / date_str
    records: list[dict[str, Any]] = []
    if day_dir.is_dir():
        for path in sorted(day_dir.glob("pass-*.json")):
            rec = _load_json_dict(path)
            if rec:
                records.append(rec)

    digest_path = REPORTS_DIR / date_str / "daily-builder-digest.md"
    write_report(digest_path, render_daily_digest_md(date_str, records))

    embed = build_daily_rollup_embed(date_str, records)
    footer = dict(embed.get("footer") or {})
    footer_text = str(footer.get("text") or "").strip()
    footer["text"] = f"{footer_text} | Report: {digest_path.name}" if footer_text else f"Report: {digest_path.name}"
    embed["footer"] = footer

    discord_res = {"ok": True, "skipped": True}
    if not args.no_discord:
        discord_res = send_discord_embed(embed, attachment_path=digest_path, dry_run=args.dry_run)
    print(
        json.dumps(
            {
                "date": date_str,
                "passes_found": len(records),
                "report_path": str(digest_path),
                "discord": discord_res,
                "embed": embed,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0 if discord_res.get("ok", True) else 1


def cmd_persona(args: argparse.Namespace) -> int:
    ensure_runtime_dirs()
    today = dt.date.today().isoformat()
    if args.history:
        hist = load_persona_history(PERSONA_HISTORY_PATH)
        print(json.dumps(hist, indent=2, ensure_ascii=False))
        return 0
    chosen = select_daily_persona(PERSONA_HISTORY_PATH, date_str=today, force_new=bool(args.rotate))
    recent = get_recent_persona_history(PERSONA_HISTORY_PATH, limit=5, exclude_date=today)
    print(format_persona_brief(chosen, recent))
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    ensure_runtime_dirs()
    selected = parse_projects_arg(args.projects)
    date_str = dt.date.today().isoformat()
    shots_dir = LOGS_DIR / "runs" / date_str / "manual-probe-screenshots"
    results = run_all_e2e_probes(list(selected.keys()), shots_dir, persona_mode=args.persona_mode)
    print(json.dumps(results, indent=2, ensure_ascii=False))
    all_ok = all(r.get("ok", False) for r in results.values())
    return 0 if all_ok else 1


def cmd_test_discord(args: argparse.Namespace) -> int:
    attach_path: Path | None = None
    if getattr(args, "attach", ""):
        attach_path = Path(args.attach).expanduser()
        if not attach_path.is_file():
            res = {"ok": False, "error": f"Attachment not found: {attach_path}"}
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 1
    embed = {
        "title": "🟢 Routine Runner • Discord Integration Online",
        "description": args.message,
        "color": 0x2ECC71,
        "footer": {
            "text": (
                f"Model: Orchestrator (Neon) • {dt.date.today().isoformat()}"
                + (f" | Report: {attach_path.name}" if attach_path else "")
            )
        },
    }
    res = send_discord_embed(embed, attachment_path=attach_path, dry_run=args.dry_run)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Routine Runner — Scheduled multi-pass & Persona E2E orchestrator")
    sub = ap.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run a scheduled pass (audit|perf|legal|persona-e2e|script-anything|git-sync or 1..6)")
    run_p.add_argument("--pass", dest="pass_name", required=True, help="Pass name or number (audit|perf|legal|persona-e2e|script-anything|git-sync|1..6)")
    run_p.add_argument("--force", action="store_true", help="Ignore delta-skip baseline and force Phase 2 execution")
    run_p.add_argument("--dry-run", action="store_true", help="Do not post live to Discord or record to Cephalo")
    run_p.add_argument("--no-discord", action="store_true", help="Skip Discord notification")
    run_p.add_argument("--no-agy", action="store_true", help="Run Phase 1 deterministic scans/E2E probes only (no LLM)")
    run_p.add_argument("--no-ab", action="store_true", help="Skip Tier B live agy A/B benchmark in Pass 5")
    run_p.add_argument("--projects", default="", help="Comma-separated subset of projects")

    dig_p = sub.add_parser("digest", help="Send consolidated 0-token daily summary embed to Discord")
    dig_p.add_argument("--date", default="", help="ISO date YYYY-MM-DD (default: today)")
    dig_p.add_argument("--dry-run", action="store_true", help="Print payload without sending to Discord")
    dig_p.add_argument("--no-discord", action="store_true", help="Skip Discord notification")

    per_p = sub.add_parser("persona", help="Inspect or rotate today's adversarial Persona")
    per_p.add_argument("--peek", action="store_true", help="Show today's persona (selecting one if none chosen yet)")
    per_p.add_argument("--rotate", action="store_true", help="Force-pick a fresh persona for today")
    per_p.add_argument("--history", action="store_true", help="Print persona rotation history JSON")

    prb_p = sub.add_parser("probe", help="Run real-world E2E probes directly without calling agy")
    prb_p.add_argument("--projects", default="", help="Comma-separated subset of projects")
    prb_p.add_argument("--persona-mode", default="default", help="Browser probe perturbation mode")

    td_p = sub.add_parser("test-discord", help="Verify Discord #work-log delivery")
    td_p.add_argument("--message", default="Routine Runner test notification.", help="Message body")
    td_p.add_argument("--attach", default="", help="Optional .md/.txt file to attach to the Discord message")
    td_p.add_argument("--dry-run", action="store_true", help="Validate config & embed without sending")
    return ap


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        return run_pass(args)
    if args.command == "digest":
        return cmd_digest(args)
    if args.command == "persona":
        return cmd_persona(args)
    if args.command == "probe":
        return cmd_probe(args)
    if args.command == "test-discord":
        return cmd_test_discord(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
